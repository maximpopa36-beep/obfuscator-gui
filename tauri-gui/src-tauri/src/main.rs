//! Tauri backend for the Efrix desktop GUI.
//!
//! The backend deliberately contains no obfuscation logic.  It accepts a
//! program, arguments and working directory from the frontend, starts the
//! process, and forwards stdout/stderr to the webview as Tauri events.  The
//! frontend owns the form -> TOML adapter and the lifecycle of the generated
//! config file.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const MAX_LISTED_FILES: usize = 10_000;

#[derive(Default)]
struct ProcessState {
    children: Arc<Mutex<HashMap<String, Arc<Mutex<Child>>>>>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct StartRequest {
    run_id: String,
    program: String,
    #[serde(default)]
    args: Vec<String>,
    cwd: Option<String>,
    #[serde(default)]
    env: HashMap<String, String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct LogPayload {
    run_id: String,
    stream: String,
    line: String,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ExitPayload {
    run_id: String,
    code: Option<i32>,
    success: bool,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ProgressPayload {
    run_id: String,
    current: u64,
    total: u64,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct FileEntry {
    name: String,
    path: String,
    relative_path: String,
    size: u64,
    extension: Option<String>,
}

fn command_for(program: &str) -> Command {
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

/// Starts an external CLI process and streams both output pipes to the
/// frontend.  A process that exits before the command returns is still handled
/// correctly: the watcher thread emits the exit event as usual.
#[tauri::command]
fn start_obfuscation(
    app: AppHandle,
    state: State<'_, ProcessState>,
    request: StartRequest,
) -> Result<(), String> {
    if request.run_id.trim().is_empty() {
        return Err("run id must not be empty".into());
    }
    if request.program.trim().is_empty() {
        return Err("CLI executable must not be empty".into());
    }

    let run_id = request.run_id;
    {
        let children = state
            .children
            .lock()
            .map_err(|_| "the process table is poisoned".to_string())?;
        if children.contains_key(&run_id) {
            return Err(format!("run id {run_id:?} is already active"));
        }
    }

    let mut command = command_for(&request.program);
    command.args(&request.args);
    command.stdin(Stdio::null());
    command.stdout(Stdio::piped());
    command.stderr(Stdio::piped());

    if let Some(cwd) = request
        .cwd
        .as_deref()
        .filter(|value| !value.trim().is_empty())
    {
        command.current_dir(cwd);
    }
    for (key, value) in &request.env {
        command.env(key, value);
    }

    let mut child = command
        .spawn()
        .map_err(|error| format!("cannot start {}: {error}", request.program))?;

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let child = Arc::new(Mutex::new(child));

    {
        let mut children = state
            .children
            .lock()
            .map_err(|_| "the process table is poisoned".to_string())?;
        children.insert(run_id.clone(), Arc::clone(&child));
    }

    let stdout_thread = stdout.map(|pipe| {
        let app = app.clone();
        let run_id = run_id.clone();
        thread::spawn(move || {
            for line in BufReader::new(pipe).lines() {
                match line {
                    Ok(line) => emit_line(&app, &run_id, "stdout", line),
                    Err(error) => {
                        emit_line(
                            &app,
                            &run_id,
                            "stderr",
                            format!("cannot read stdout: {error}"),
                        );
                        break;
                    }
                }
            }
        })
    });

    let stderr_thread = stderr.map(|pipe| {
        let app = app.clone();
        let run_id = run_id.clone();
        thread::spawn(move || {
            for line in BufReader::new(pipe).lines() {
                match line {
                    Ok(line) => emit_line(&app, &run_id, "stderr", line),
                    Err(error) => {
                        emit_line(
                            &app,
                            &run_id,
                            "stderr",
                            format!("cannot read stderr: {error}"),
                        );
                        break;
                    }
                }
            }
        })
    });

    let children = Arc::clone(&state.children);
    thread::spawn(move || {
        let status = loop {
            let mut guard = match child.lock() {
                Ok(guard) => guard,
                Err(_) => break None,
            };
            match guard.try_wait() {
                Ok(Some(status)) => break Some(status),
                Ok(None) => {}
                Err(_) => break None,
            }
            drop(guard);
            thread::sleep(Duration::from_millis(120));
        };

        // Join the readers so every buffered line is emitted before `exit`.
        if let Some(handle) = stdout_thread {
            let _ = handle.join();
        }
        if let Some(handle) = stderr_thread {
            let _ = handle.join();
        }

        if let Ok(mut map) = children.lock() {
            map.remove(&run_id);
        }

        let (code, success) = match status {
            Some(status) => (status.code(), status.success()),
            None => (None, false),
        };
        let _ = app.emit(
            "obfuscator-exit",
            ExitPayload {
                run_id,
                code,
                success,
            },
        );
    });

    Ok(())
}

/// Stops a running build.  Windows uses `taskkill /T` so a CLI that spawned a
/// Node.js or .NET bridge does not leave orphaned children behind.
#[tauri::command]
fn stop_obfuscation(state: State<'_, ProcessState>, run_id: String) -> Result<bool, String> {
    let child = {
        let children = state
            .children
            .lock()
            .map_err(|_| "the process table is poisoned".to_string())?;
        children.get(&run_id).cloned()
    };
    let Some(child) = child else {
        return Ok(false);
    };

    let mut guard = child
        .lock()
        .map_err(|_| "the child process handle is poisoned".to_string())?;

    #[cfg(windows)]
    {
        let pid = guard.id().to_string();
        let killed = command_for("taskkill")
            .args(["/PID", pid.as_str(), "/T", "/F"])
            .status()
            .map(|status| status.success())
            .unwrap_or(false);
        if !killed {
            let _ = guard.kill();
        }
    }

    #[cfg(not(windows))]
    {
        let _ = guard.kill();
    }

    Ok(true)
}

/// Lists a file or the files below a directory.  Hidden build caches are
/// skipped so selecting a repository root does not enumerate `node_modules`.
#[tauri::command]
fn list_files(path: String, recursive: Option<bool>) -> Result<Vec<FileEntry>, String> {
    let root = PathBuf::from(&path);
    if !root.exists() {
        return Ok(Vec::new());
    }

    let mut files = Vec::new();
    if root.is_file() {
        let parent = root.parent().unwrap_or_else(|| Path::new("."));
        let size = std::fs::metadata(&root).map(|meta| meta.len()).unwrap_or(0);
        push_entry(&root, parent, size, &mut files);
    } else {
        let max_depth = if recursive.unwrap_or(true) { 16 } else { 1 };
        walk_files(&root, &root, max_depth, 0, &mut files)?;
    }

    files.sort_by(|left, right| {
        left.relative_path
            .to_lowercase()
            .cmp(&right.relative_path.to_lowercase())
    });
    Ok(files)
}

/// Persists the TOML generated by the frontend in the app cache.  The backend
/// does not parse it; the external CLI does.
#[tauri::command]
fn save_build_config(app: AppHandle, run_id: String, contents: String) -> Result<String, String> {
    let safe_id: String = run_id
        .chars()
        .map(|character| {
            if character.is_ascii_alphanumeric() || character == '-' || character == '_' {
                character
            } else {
                '_'
            }
        })
        .collect();

    let directory = app
        .path()
        .app_cache_dir()
        .map_err(|error| format!("cannot resolve the app cache directory: {error}"))?
        .join("builds");
    std::fs::create_dir_all(&directory)
        .map_err(|error| format!("cannot create {}: {error}", directory.display()))?;

    let config_path = directory.join(format!("{safe_id}.toml"));
    std::fs::write(&config_path, contents)
        .map_err(|error| format!("cannot write {}: {error}", config_path.display()))?;
    Ok(config_path.to_string_lossy().into_owned())
}

/// Finds the packaged CLI without requiring the user to browse for it.
/// Precedence: `EFRIX_CLI` / `PROTEUS_CLI`, an `EfrixCLI` / `ProteusCLI` next
/// to the app or in a nearby `dist/` directory, then a `proteus` executable on
/// PATH.
#[tauri::command]
fn default_cli_path() -> Option<String> {
    for variable in ["EFRIX_CLI", "PROTEUS_CLI"] {
        if let Ok(explicit) = std::env::var(variable) {
            let explicit = explicit.trim();
            if !explicit.is_empty() {
                return Some(explicit.to_string());
            }
        }
    }

    let executable_names = if cfg!(windows) {
        ["EfrixCLI.exe", "ProteusCLI.exe"]
    } else {
        ["EfrixCLI", "ProteusCLI"]
    };

    let mut bases: Vec<PathBuf> = Vec::new();
    if let Ok(current) = std::env::current_dir() {
        for ancestor in current.ancestors().take(5) {
            bases.push(ancestor.to_path_buf());
        }
    }
    if let Ok(current_exe) = std::env::current_exe() {
        for ancestor in current_exe.ancestors().skip(1).take(5) {
            bases.push(ancestor.to_path_buf());
        }
    }

    for base in bases {
        for name in executable_names {
            for candidate in [base.join("dist").join(name), base.join(name)] {
                if candidate.is_file() {
                    return Some(candidate.to_string_lossy().into_owned());
                }
            }
        }
    }

    let path_program = if cfg!(windows) {
        "proteus.exe"
    } else {
        "proteus"
    };
    if command_for(path_program)
        .arg("--version")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|status| status.success())
        .unwrap_or(false)
    {
        return Some("proteus".to_string());
    }

    None
}

fn emit_line(app: &AppHandle, run_id: &str, stream: &str, line: String) {
    if let Some((current, total)) = parse_progress(&line) {
        let _ = app.emit(
            "obfuscator-progress",
            ProgressPayload {
                run_id: run_id.to_string(),
                current,
                total,
            },
        );
        return;
    }

    let _ = app.emit(
        "obfuscator-log",
        LogPayload {
            run_id: run_id.to_string(),
            stream: stream.to_string(),
            line,
        },
    );
}

/// Optional progress protocol: a CLI may print a line such as
/// `PROTEUS_PROGRESS 3 12` on stdout.  The backend forwards it as an event and
/// keeps it out of the log.  Without these markers the UI shows an
/// indeterminate progress bar while the process is running.
fn parse_progress(line: &str) -> Option<(u64, u64)> {
    let rest = line.strip_prefix("PROTEUS_PROGRESS")?;
    let mut parts = rest.split_whitespace();
    let current = parts.next()?.parse::<u64>().ok()?;
    let total = parts.next()?.parse::<u64>().ok()?;
    if total == 0 {
        return None;
    }
    Some((current.min(total), total))
}

fn walk_files(
    root: &Path,
    directory: &Path,
    max_depth: usize,
    depth: usize,
    files: &mut Vec<FileEntry>,
) -> Result<(), String> {
    if files.len() >= MAX_LISTED_FILES || depth > max_depth {
        return Ok(());
    }

    let entries = std::fs::read_dir(directory)
        .map_err(|error| format!("cannot read {}: {error}", directory.display()))?;

    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => continue,
        };
        let file_type = match entry.file_type() {
            Ok(file_type) => file_type,
            Err(_) => continue,
        };
        if file_type.is_symlink() {
            continue;
        }

        let path = entry.path();
        if file_type.is_dir() {
            if should_skip_directory(&path) {
                continue;
            }
            walk_files(root, &path, max_depth, depth + 1, files)?;
        } else if file_type.is_file() {
            let size = entry.metadata().map(|meta| meta.len()).unwrap_or(0);
            push_entry(&path, root, size, files);
        }
    }

    Ok(())
}

fn should_skip_directory(path: &Path) -> bool {
    matches!(
        path.file_name().and_then(|name| name.to_str()),
        Some(".git")
            | Some("node_modules")
            | Some("__pycache__")
            | Some(".venv")
            | Some("venv")
            | Some("target")
            | Some(".idea")
            | Some(".vs")
    )
}

fn push_entry(path: &Path, root: &Path, size: u64, files: &mut Vec<FileEntry>) {
    let name = path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or_default()
        .to_string();
    let relative = path.strip_prefix(root).unwrap_or(path);
    let relative_path = relative
        .components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/");
    let extension = path
        .extension()
        .and_then(|extension| extension.to_str())
        .map(|extension| extension.to_ascii_lowercase());

    files.push(FileEntry {
        name,
        path: path.to_string_lossy().into_owned(),
        relative_path,
        size,
        extension,
    });
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(ProcessState::default())
        .invoke_handler(tauri::generate_handler![
            start_obfuscation,
            stop_obfuscation,
            list_files,
            save_build_config,
            default_cli_path
        ])
        .run(tauri::generate_context!())
        .expect("error while running the Efrix desktop GUI");
}
