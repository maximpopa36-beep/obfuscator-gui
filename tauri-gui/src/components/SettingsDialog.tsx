import { useEffect, useRef, useState } from "react";
import { open as openDialog } from "@tauri-apps/plugin-dialog";

import type { Settings } from "../types";
import { errorMessage } from "../lib/config";
import { CloseIcon, FolderIcon } from "./Icons";

interface SettingsDialogProps {
  open: boolean;
  settings: Settings;
  onClose: () => void;
  onSave: (settings: Settings) => void;
}

export function SettingsDialog({
  open,
  settings,
  onClose,
  onSave,
}: SettingsDialogProps) {
  const [draft, setDraft] = useState<Settings>(settings);
  const [error, setError] = useState<string | null>(null);
  const programRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setDraft(settings);
    setError(null);
    const timer = window.setTimeout(() => {
      programRef.current?.focus();
      programRef.current?.select();
    }, 60);
    return () => window.clearTimeout(timer);
  }, [open, settings]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const chooseProgram = async () => {
    try {
      const selected = await openDialog({
        multiple: false,
        directory: false,
        title: "Select the Proteus CLI executable",
      });
      if (typeof selected === "string") {
        setDraft((current) => ({ ...current, program: selected }));
      }
    } catch (reason) {
      setError(errorMessage(reason));
    }
  };

  const chooseWorkingDirectory = async () => {
    try {
      const selected = await openDialog({
        multiple: false,
        directory: true,
        title: "Select the working directory",
      });
      if (typeof selected === "string") {
        setDraft((current) => ({ ...current, workingDirectory: selected }));
      }
    } catch (reason) {
      setError(errorMessage(reason));
    }
  };

  const submit = () => {
    if (!draft.program.trim()) {
      setError("Set the CLI executable before starting a build.");
      programRef.current?.focus();
      return;
    }
    onSave({
      program: draft.program.trim(),
      workingDirectory: draft.workingDirectory.trim(),
      extraArguments: draft.extraArguments.trim(),
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 p-6 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="modal-in w-full max-w-[560px] overflow-hidden rounded-2xl border border-line bg-card shadow-2xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
      >
        <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div>
            <h2 id="settings-title" className="text-sm font-semibold text-ink">
              Settings
            </h2>
            <p className="mt-0.5 text-[11px] text-muted">
              Connection between the GUI and the external Proteus CLI.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost h-8 w-8 shrink-0 p-0"
            onClick={onClose}
            aria-label="Close settings"
          >
            <CloseIcon className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 px-5 py-4">
          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-program">
              CLI executable
            </label>
            <div className="flex gap-2">
              <input
                id="settings-program"
                ref={programRef}
                className="input min-w-0 flex-1 font-mono text-[11px]"
                value={draft.program}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    program: event.target.value,
                  }))
                }
                placeholder="C:\path\to\ProteusCLI.exe"
                spellCheck={false}
              />
              <button
                type="button"
                className="btn btn-ghost shrink-0"
                onClick={chooseProgram}
              >
                Browse…
              </button>
            </div>
            <p className="text-[10px] leading-4 text-muted">
              Defaults to the bundled <span className="font-mono">ProteusCLI</span>{" "}
              when one is found next to the app or in{" "}
              <span className="font-mono">../dist</span>.
            </p>
          </div>

          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-cwd">
              Working directory
            </label>
            <div className="flex gap-2">
              <input
                id="settings-cwd"
                className="input min-w-0 flex-1 font-mono text-[11px]"
                value={draft.workingDirectory}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    workingDirectory: event.target.value,
                  }))
                }
                placeholder="Optional — the CLI inherits the app directory"
                spellCheck={false}
              />
              <button
                type="button"
                className="btn btn-ghost shrink-0"
                onClick={chooseWorkingDirectory}
                title="Choose working directory"
                aria-label="Choose working directory"
              >
                <FolderIcon className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-args">
              Extra CLI arguments
            </label>
            <input
              id="settings-args"
              className="input font-mono text-[11px]"
              value={draft.extraArguments}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  extraArguments: event.target.value,
                }))
              }
              placeholder='Optional — e.g. --keep-going --seed "my seed"'
              spellCheck={false}
            />
            <p className="text-[10px] leading-4 text-muted">
              Appended after{" "}
              <span className="font-mono">obfuscate -c &lt;config.toml&gt;</span>.
              Quotes group one argument.
            </p>
          </div>

          <div className="rounded-lg border border-line bg-slate-50 px-3 py-2 text-[10px] leading-4 text-muted">
            The GUI writes a TOML config to the app cache and runs the selected
            executable. Rust only spawns the process and streams its output; it
            never implements obfuscation itself.
          </div>

          {error && (
            <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700">
              {error}
            </p>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-line bg-[#f8fafc] px-5 py-3">
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={submit}>
            Save settings
          </button>
        </div>
      </div>
    </div>
  );
}
