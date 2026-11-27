import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import type { UnlistenFn } from "@tauri-apps/api/event";

import { FilePanel } from "./components/FilePanel";
import { Header } from "./components/Header";
import { LogPanel } from "./components/LogPanel";
import { ProgressBar } from "./components/ProgressBar";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar } from "./components/Sidebar";
import {
  buildCliArguments,
  buildConfig,
  errorMessage,
  makeRunId,
} from "./lib/config";
import {
  defaultCliPath,
  isTauri,
  listFiles,
  listenToExit,
  listenToLogs,
  listenToProgress,
  saveBuildConfig,
  startObfuscation,
  stopObfuscation,
} from "./lib/ipc";
import type {
  FileEntry,
  Language,
  LogLevel,
  LogLine,
  PassName,
  RunStatus,
  Settings,
  StreamName,
} from "./types";
import {
  PASS_ORDER,
  languageDefinition,
  modeForAggressiveness,
} from "./types";

const MAX_LOG_LINES = 5000;
const SETTINGS_KEY = "proteus.tauri.settings.v1";

const DEFAULT_SETTINGS: Settings = {
  program: "",
  workingDirectory: "",
  extraArguments: "",
};

const DEFAULT_PASSES: Record<PassName, boolean> = {
  rename: true,
  strings: true,
  opaque: true,
  flatten: false,
};

function loadSettings(): Settings {
  try {
    const raw = window.localStorage.getItem(SETTINGS_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<Settings>;
    return {
      program: typeof parsed.program === "string" ? parsed.program : "",
      workingDirectory:
        typeof parsed.workingDirectory === "string"
          ? parsed.workingDirectory
          : "",
      extraArguments:
        typeof parsed.extraArguments === "string" ? parsed.extraArguments : "",
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

function saveSettings(settings: Settings): void {
  try {
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
  } catch {
    // Settings still work for the current session if storage is unavailable.
  }
}

function inferLevel(stream: StreamName, text: string): LogLevel {
  if (/\b(error|traceback|exception|fatal)\b/i.test(text)) return "error";
  if (stream === "stderr" && /\bfailed\b/i.test(text)) return "error";
  if (/\bwarn(ing)?\b/i.test(text)) return "warn";
  return "info";
}

function firstPath(value: string | string[] | null): string | null {
  if (Array.isArray(value)) return value[0] ?? null;
  return value;
}

export default function App() {
  const [inputPath, setInputPath] = useState("");
  const [outputPath, setOutputPath] = useState("");
  const [language, setLanguage] = useState<Language>("python");
  const [passes, setPasses] =
    useState<Record<PassName, boolean>>(DEFAULT_PASSES);
  const [aggressiveness, setAggressiveness] = useState(40);
  const [status, setStatus] = useState<RunStatus>("idle");
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [inputFiles, setInputFiles] = useState<FileEntry[]>([]);
  const [outputFiles, setOutputFiles] = useState<FileEntry[]>([]);
  const [inputLoading, setInputLoading] = useState(false);
  const [outputLoading, setOutputLoading] = useState(false);
  const [progress, setProgress] = useState<{
    current: number;
    total: number;
  } | null>(null);
  const [settings, setSettings] = useState<Settings>(loadSettings);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const runIdRef = useRef<string | null>(null);
  const stoppedRef = useRef(false);
  const lineIdRef = useRef(1);
  const warnedAboutBridge = useRef(false);

  const definition = useMemo(() => languageDefinition(language), [language]);
  const selectedPasses = useMemo(
    () =>
      PASS_ORDER.filter(
        (pass) => passes[pass] && definition.passes.includes(pass),
      ),
    [passes, definition],
  );
  const busy = status === "running" || status === "stopping";

  const appendLine = useCallback(
    (stream: StreamName, text: string, level?: LogLevel) => {
      const cleaned = text.replace(/\r$/, "");
      if (!cleaned) return;
      const line: LogLine = {
        id: lineIdRef.current++,
        time: new Date().toLocaleTimeString([], { hour12: false }),
        stream,
        text: cleaned,
        level: level ?? inferLevel(stream, cleaned),
      };
      setLogs((current) =>
        current.length >= MAX_LOG_LINES
          ? [...current.slice(current.length - MAX_LOG_LINES + 1), line]
          : [...current, line],
      );
    },
    [],
  );

  // ------------------------------------------------------------- bootstrap
  useEffect(() => {
    if (!isTauri()) {
      if (!warnedAboutBridge.current) {
        warnedAboutBridge.current = true;
        appendLine(
          "system",
          "Tauri bridge is unavailable. Open the window with `npm run tauri:dev` instead of a plain browser.",
          "warn",
        );
      }
      return;
    }

    let cancelled = false;
    void defaultCliPath()
      .then((found) => {
        if (cancelled || !found) return;
        setSettings((current) =>
          current.program ? current : { ...current, program: found },
        );
      })
      .catch(() => {
        // The user can still choose the executable in Settings.
      });
    return () => {
      cancelled = true;
    };
  }, [appendLine]);

  // --------------------------------------------------------------- events
  useEffect(() => {
    if (!isTauri()) return;

    let disposed = false;
    let unlisteners: UnlistenFn[] = [];

    void (async () => {
      try {
        const [logUnlisten, exitUnlisten, progressUnlisten] =
          await Promise.all([
            listenToLogs((payload) => {
              if (payload.runId === runIdRef.current) {
                appendLine(payload.stream, payload.line);
              }
            }),
            listenToExit((payload) => {
              if (payload.runId !== runIdRef.current) return;
              const wasStopped = stoppedRef.current;
              runIdRef.current = null;
              setStatus(
                wasStopped
                  ? "stopped"
                  : payload.success
                    ? "completed"
                    : "failed",
              );
              if (!payload.success && !wasStopped) {
                const code =
                  payload.code === null ? "unknown" : String(payload.code);
                appendLine(
                  "system",
                  `CLI process exited with code ${code}.`,
                  "error",
                );
                setError("The CLI process failed. See the log for details.");
              }
              setRefreshTick((value) => value + 1);
            }),
            listenToProgress((payload) => {
              if (payload.runId === runIdRef.current) {
                setProgress({
                  current: payload.current,
                  total: payload.total,
                });
              }
            }),
          ]);

        if (disposed) {
          logUnlisten();
          exitUnlisten();
          progressUnlisten();
          return;
        }
        unlisteners = [logUnlisten, exitUnlisten, progressUnlisten];
      } catch (reason) {
        appendLine(
          "system",
          `Cannot subscribe to backend events: ${errorMessage(reason)}`,
          "error",
        );
      }
    })();

    return () => {
      disposed = true;
      for (const unlisten of unlisteners) unlisten();
    };
  }, [appendLine]);

  // -------------------------------------------------------------- file lists
  useEffect(() => {
    const path = inputPath.trim();
    if (!path) {
      setInputFiles([]);
      setInputLoading(false);
      return;
    }
    let cancelled = false;
    setInputLoading(true);
    const timer = window.setTimeout(() => {
      void listFiles(path, true)
        .then((files) => {
          if (!cancelled) setInputFiles(files);
        })
        .catch(() => {
          if (!cancelled) setInputFiles([]);
        })
        .finally(() => {
          if (!cancelled) setInputLoading(false);
        });
    }, 220);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [inputPath, refreshTick]);

  useEffect(() => {
    const path = outputPath.trim();
    if (!path) {
      setOutputFiles([]);
      setOutputLoading(false);
      return;
    }
    let cancelled = false;
    setOutputLoading(true);
    const timer = window.setTimeout(() => {
      void listFiles(path, true)
        .then((files) => {
          if (!cancelled) setOutputFiles(files);
        })
        .catch(() => {
          if (!cancelled) setOutputFiles([]);
        })
        .finally(() => {
          if (!cancelled) setOutputLoading(false);
        });
    }, 220);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [outputPath, refreshTick]);

  // -------------------------------------------------------------- handlers
  const chooseInputFile = useCallback(async () => {
    try {
      const selected = await open({
        multiple: false,
        directory: false,
        title: "Select an input file",
        filters: [
          {
            name: definition.label,
            extensions: definition.extensions,
          },
          { name: "All files", extensions: ["*"] },
        ],
      });
      const path = firstPath(selected);
      if (path) setInputPath(path);
    } catch (reason) {
      appendLine("system", errorMessage(reason), "error");
    }
  }, [appendLine, definition]);

  const chooseInputFolder = useCallback(async () => {
    try {
      const selected = await open({
        multiple: false,
        directory: true,
        title: "Select an input directory",
      });
      const path = firstPath(selected);
      if (path) setInputPath(path);
    } catch (reason) {
      appendLine("system", errorMessage(reason), "error");
    }
  }, [appendLine]);

  const chooseOutputFolder = useCallback(async () => {
    try {
      const selected = await open({
        multiple: false,
        directory: true,
        title: "Select an output directory",
      });
      const path = firstPath(selected);
      if (path) setOutputPath(path);
    } catch (reason) {
      appendLine("system", errorMessage(reason), "error");
    }
  }, [appendLine]);

  const handleLanguageChange = useCallback((next: Language) => {
    const nextDefinition = languageDefinition(next);
    setLanguage(next);
    setPasses((current) => {
      const updated = { ...current };
      for (const pass of PASS_ORDER) {
        if (!nextDefinition.passes.includes(pass)) updated[pass] = false;
      }
      if (
        !PASS_ORDER.some(
          (pass) => updated[pass] && nextDefinition.passes.includes(pass),
        )
      ) {
        updated.rename = true;
      }
      return updated;
    });
  }, []);

  const togglePass = useCallback((pass: PassName, checked: boolean) => {
    setPasses((current) => ({ ...current, [pass]: checked }));
  }, []);

  const handleStart = useCallback(async () => {
    if (busy) return;

    const input = inputPath.trim();
    const output = outputPath.trim();
    setError(null);

    if (!input) {
      setError("Choose an input file or directory.");
      return;
    }
    if (!output) {
      setError("Choose an output directory.");
      return;
    }
    if (input === output) {
      setError("Input and output must differ.");
      return;
    }
    if (selectedPasses.length === 0) {
      setError("Enable at least one obfuscation plugin.");
      return;
    }
    if (!settings.program.trim()) {
      setError("Set the CLI executable in Settings.");
      setSettingsOpen(true);
      return;
    }

    const runId = makeRunId();
    runIdRef.current = runId;
    stoppedRef.current = false;
    setStatus("running");
    setProgress(null);
    setLogs([]);
    lineIdRef.current = 1;
    appendLine("system", "Preparing the build configuration…");

    try {
      const config = buildConfig({
        inputPath: input,
        outputPath: output,
        language,
        mode: modeForAggressiveness(aggressiveness),
        passes: selectedPasses,
      });
      const configPath = await saveBuildConfig(runId, config);
      appendLine("system", `Configuration written to ${configPath}`);

      const args = buildCliArguments(configPath, settings.extraArguments);
      appendLine(
        "system",
        `Starting ${settings.program.trim()} ${args.join(" ")}`,
      );

      await startObfuscation({
        runId,
        program: settings.program.trim(),
        args,
        cwd: settings.workingDirectory.trim() || null,
        env: {},
      });
    } catch (reason) {
      const message = errorMessage(reason);
      runIdRef.current = null;
      setStatus("failed");
      setError(message);
      appendLine("system", message, "error");
    }
  }, [
    aggressiveness,
    appendLine,
    busy,
    inputPath,
    language,
    outputPath,
    selectedPasses,
    settings,
  ]);

  const handleStop = useCallback(async () => {
    const runId = runIdRef.current;
    if (!runId) return;
    stoppedRef.current = true;
    setStatus("stopping");
    appendLine("system", "Stopping the CLI process…");
    try {
      const stopped = await stopObfuscation(runId);
      if (!stopped) {
        appendLine(
          "system",
          "The CLI process had already exited.",
          "warn",
        );
      }
    } catch (reason) {
      stoppedRef.current = false;
      setStatus("running");
      appendLine("system", errorMessage(reason), "error");
    }
  }, [appendLine]);

  const handleOpenSettings = useCallback(() => setSettingsOpen(true), []);
  const handleCloseSettings = useCallback(() => setSettingsOpen(false), []);
  const handleSaveSettings = useCallback(
    (next: Settings) => {
      setSettings(next);
      saveSettings(next);
      setSettingsOpen(false);
      setError(null);
      appendLine("system", "Settings saved.");
    },
    [appendLine],
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <Header status={status} />

      <main className="grid min-h-0 flex-1 grid-cols-[360px_minmax(0,1fr)] gap-3 p-3">
        <Sidebar
          inputPath={inputPath}
          outputPath={outputPath}
          language={language}
          passes={passes}
          aggressiveness={aggressiveness}
          status={status}
          error={error}
          onInputPathChange={setInputPath}
          onOutputPathChange={setOutputPath}
          onLanguageChange={handleLanguageChange}
          onTogglePass={togglePass}
          onAggressivenessChange={setAggressiveness}
          onBrowseInputFile={() => void chooseInputFile()}
          onBrowseInputFolder={() => void chooseInputFolder()}
          onBrowseOutput={() => void chooseOutputFolder()}
          onOpenSettings={handleOpenSettings}
          onStart={() => void handleStart()}
          onStop={() => void handleStop()}
        />

        <section className="flex min-h-0 min-w-0 flex-col gap-3">
          <ProgressBar status={status} progress={progress} />

          <div className="grid min-h-0 flex-1 grid-cols-2 gap-3">
            <FilePanel
              title="Input files"
              files={inputFiles}
              loading={inputLoading}
              emptyText={
                inputPath.trim()
                  ? "No files found in this location."
                  : "Choose an input file or directory to list the source files."
              }
            />
            <FilePanel
              title="Output files"
              files={outputFiles}
              loading={outputLoading}
              emptyText={
                outputPath.trim()
                  ? "No generated files yet."
                  : "Choose an output directory to list the generated files."
              }
            />
          </div>

          <div className="flex min-h-0 flex-1 flex-col">
            <LogPanel lines={logs} running={busy} />
          </div>
        </section>
      </main>

      <SettingsDialog
        open={settingsOpen}
        settings={settings}
        onClose={handleCloseSettings}
        onSave={handleSaveSettings}
      />
    </div>
  );
}
