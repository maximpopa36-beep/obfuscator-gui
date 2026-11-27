import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

import type {
  ExitPayload,
  FileEntry,
  LogPayload,
  ProgressPayload,
  StartRequest,
} from "../types";

/**
 * Tauri injects `__TAURI_INTERNALS__` into the webview before the page loads.
 * The Vite dev server can also be opened in a normal browser, where all IPC
 * calls are unavailable; callers use this flag to explain that instead of
 * throwing an opaque `window.__TAURI_INTERNALS__ is undefined` error.
 */
export function isTauri(): boolean {
  return (
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in (window as unknown as Record<string, unknown>)
  );
}

export async function startObfuscation(request: StartRequest): Promise<void> {
  await invoke("start_obfuscation", { request });
}

export async function stopObfuscation(runId: string): Promise<boolean> {
  return invoke<boolean>("stop_obfuscation", { runId });
}

export async function listFiles(
  path: string,
  recursive = true,
): Promise<FileEntry[]> {
  return invoke<FileEntry[]>("list_files", { path, recursive });
}

/**
 * Writes the generated TOML to the app cache directory and returns its absolute
 * path.  The Rust side never parses this file; only the external CLI does.
 */
export async function saveBuildConfig(
  runId: string,
  contents: string,
): Promise<string> {
  return invoke<string>("save_build_config", { runId, contents });
}

/**
 * Returns the bundled `ProteusCLI` next to the app (or in `../dist` during
 * development), falling back to a `proteus` executable on PATH.  `null` means
 * the user has to pick the executable in Settings.
 */
export async function defaultCliPath(): Promise<string | null> {
  return invoke<string | null>("default_cli_path");
}

export function listenToLogs(
  handler: (payload: LogPayload) => void,
): Promise<UnlistenFn> {
  return listen<LogPayload>("obfuscator-log", (event) => handler(event.payload));
}

export function listenToExit(
  handler: (payload: ExitPayload) => void,
): Promise<UnlistenFn> {
  return listen<ExitPayload>("obfuscator-exit", (event) =>
    handler(event.payload),
  );
}

export function listenToProgress(
  handler: (payload: ProgressPayload) => void,
): Promise<UnlistenFn> {
  return listen<ProgressPayload>("obfuscator-progress", (event) =>
    handler(event.payload),
  );
}
