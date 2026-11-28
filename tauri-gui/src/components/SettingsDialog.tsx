import { useEffect, useRef, useState } from "react";
import { open as openDialog } from "@tauri-apps/plugin-dialog";

import type { Settings } from "../types";
import { errorMessage } from "../lib/config";
import { useI18n } from "../lib/i18n";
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
  const { t } = useI18n();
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
        title: t("dialog.selectProgram"),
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
        title: t("dialog.selectCwd"),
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
      setError(t("settings.requiredProgram"));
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
              {t("settings.title")}
            </h2>
            <p className="mt-0.5 text-[11px] text-muted">
              {t("settings.subtitle")}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost h-8 w-8 shrink-0 p-0"
            onClick={onClose}
            aria-label={t("settings.close")}
          >
            <CloseIcon className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 px-5 py-4">
          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-program">
              {t("settings.program")}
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
                placeholder={t("settings.programPlaceholder")}
                spellCheck={false}
              />
              <button
                type="button"
                className="btn btn-ghost shrink-0"
                onClick={chooseProgram}
              >
                {t("settings.browse")}
              </button>
            </div>
            <p className="text-[10px] leading-4 text-muted">
              {t("settings.programHintA")}{" "}
              <span className="font-mono">../dist</span>{" "}
              {t("settings.programHintB")}
            </p>
          </div>

          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-cwd">
              {t("settings.cwd")}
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
                placeholder={t("settings.cwdPlaceholder")}
                spellCheck={false}
              />
              <button
                type="button"
                className="btn btn-ghost shrink-0"
                onClick={chooseWorkingDirectory}
                title={t("settings.chooseCwd")}
                aria-label={t("settings.chooseCwd")}
              >
                <FolderIcon className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="label" htmlFor="settings-args">
              {t("settings.args")}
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
              placeholder={t("settings.argsPlaceholder")}
              spellCheck={false}
            />
            <p className="text-[10px] leading-4 text-muted">
              {t("settings.argsHintA")}{" "}
              <span className="font-mono">obfuscate -c &lt;config.toml&gt;</span>
              . {t("settings.argsHintB")}
            </p>
          </div>

          <div className="rounded-lg border border-line bg-slate-50 px-3 py-2 text-[10px] leading-4 text-muted">
            {t("settings.info")}
          </div>

          {error && (
            <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700">
              {error}
            </p>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-line bg-[#f8fafc] px-5 py-3">
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            {t("settings.cancel")}
          </button>
          <button type="button" className="btn btn-primary" onClick={submit}>
            {t("settings.save")}
          </button>
        </div>
      </div>
    </div>
  );
}
