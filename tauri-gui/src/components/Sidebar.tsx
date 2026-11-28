import type { ChangeEvent, CSSProperties, ReactNode } from "react";

import type { Language, PassName, RunStatus } from "../types";
import {
  AGGRESSIVENESS_MODES,
  LANGUAGES,
  PASS_ORDER,
  languageDefinition,
  modeForAggressiveness,
} from "../types";
import { useI18n } from "../lib/i18n";
import {
  ChevronDownIcon,
  FileIcon,
  FolderIcon,
  PlayIcon,
  SettingsIcon,
  StopIcon,
} from "./Icons";

interface SidebarProps {
  inputPath: string;
  outputPath: string;
  language: Language;
  passes: Record<PassName, boolean>;
  aggressiveness: number;
  status: RunStatus;
  error: string | null;
  onInputPathChange: (value: string) => void;
  onOutputPathChange: (value: string) => void;
  onLanguageChange: (value: Language) => void;
  onTogglePass: (pass: PassName, checked: boolean) => void;
  onAggressivenessChange: (value: number) => void;
  onBrowseInputFile: () => void;
  onBrowseInputFolder: () => void;
  onBrowseOutput: () => void;
  onOpenSettings: () => void;
  onStart: () => void;
  onStop: () => void;
}

function Section({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="label">{title}</span>
        {hint && <span className="text-[10px] text-muted">{hint}</span>}
      </div>
      {children}
    </section>
  );
}

export function Sidebar({
  inputPath,
  outputPath,
  language,
  passes,
  aggressiveness,
  status,
  error,
  onInputPathChange,
  onOutputPathChange,
  onLanguageChange,
  onTogglePass,
  onAggressivenessChange,
  onBrowseInputFile,
  onBrowseInputFolder,
  onBrowseOutput,
  onOpenSettings,
  onStart,
  onStop,
}: SidebarProps) {
  const { t } = useI18n();
  const busy = status === "running" || status === "stopping";
  const definition = languageDefinition(language);
  const mode = modeForAggressiveness(aggressiveness);
  const modeLabel = t(`mode.${mode}`);
  const languageLabel = t(`language.${definition.id}`);

  return (
    <aside className="card flex min-h-0 w-[360px] shrink-0 flex-col">
      <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold text-ink">
            {t("sidebar.title")}
          </h2>
          <p className="mt-0.5 text-[11px] text-muted">
            {t("sidebar.subtitle")}
          </p>
        </div>
        <button
          type="button"
          className="btn btn-ghost h-8 w-8 shrink-0 p-0"
          onClick={onOpenSettings}
          disabled={busy}
          title={t("sidebar.settings")}
          aria-label={t("sidebar.openSettings")}
        >
          <SettingsIcon className="h-4 w-4" />
        </button>
      </div>

      <div className="scroll-thin min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-3">
        <Section title={t("input.title")}>
          <input
            className="input font-mono text-[11px]"
            value={inputPath}
            onChange={(event: ChangeEvent<HTMLInputElement>) =>
              onInputPathChange(event.target.value)
            }
            placeholder={t("input.placeholder")}
            disabled={busy}
            spellCheck={false}
            aria-label={t("input.aria")}
          />
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              className="btn btn-ghost"
              onClick={onBrowseInputFile}
              disabled={busy}
            >
              <FileIcon className="h-3.5 w-3.5" />
              {t("input.file")}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={onBrowseInputFolder}
              disabled={busy}
            >
              <FolderIcon className="h-3.5 w-3.5" />
              {t("input.folder")}
            </button>
          </div>
        </Section>

        <Section title={t("output.title")}>
          <div className="flex gap-2">
            <input
              className="input min-w-0 flex-1 font-mono text-[11px]"
              value={outputPath}
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                onOutputPathChange(event.target.value)
              }
              placeholder={t("output.placeholder")}
              disabled={busy}
              spellCheck={false}
              aria-label={t("output.aria")}
            />
            <button
              type="button"
              className="btn btn-ghost shrink-0"
              onClick={onBrowseOutput}
              disabled={busy}
              title={t("output.choose")}
              aria-label={t("output.choose")}
            >
              <FolderIcon className="h-4 w-4" />
            </button>
          </div>
        </Section>

        <Section title={t("target.title")}>
          <div className="relative">
            <select
              className="input appearance-none pr-8"
              value={language}
              onChange={(event: ChangeEvent<HTMLSelectElement>) =>
                onLanguageChange(event.target.value as Language)
              }
              disabled={busy}
              aria-label={t("target.aria")}
            >
              {LANGUAGES.map((item) => (
                <option key={item.id} value={item.id}>
                  {t(`language.${item.id}`)}
                </option>
              ))}
            </select>
            <ChevronDownIcon className="pointer-events-none absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          </div>
        </Section>

        <Section
          title={t("plugins.title")}
          hint={definition.extensions
            .map((extension) => `.${extension}`)
            .join(" ")}
        >
          <div className="grid grid-cols-2 gap-2">
            {PASS_ORDER.map((pass) => {
              const supported = definition.passes.includes(pass);
              const label = t(`pass.${pass}.label`);
              const detail = t(`pass.${pass}.detail`);
              return (
                <label
                  key={pass}
                  className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 transition-colors ${
                    supported
                      ? passes[pass]
                        ? "border-blue-200 bg-blue-50/60"
                        : "border-line bg-white hover:bg-slate-50"
                      : "border-line/70 bg-slate-50 opacity-55"
                  } ${busy ? "cursor-not-allowed" : "cursor-pointer"}`}
                  title={
                    supported
                      ? detail
                      : t("plugins.unavailableFor", {
                          plugin: label,
                          language: languageLabel,
                        })
                  }
                >
                  <input
                    type="checkbox"
                    className="mt-0.5 h-3.5 w-3.5 shrink-0 accent-accent"
                    checked={passes[pass] && supported}
                    disabled={busy || !supported}
                    onChange={(event) =>
                      onTogglePass(pass, event.target.checked)
                    }
                  />
                  <span className="min-w-0">
                    <span className="block text-[11px] font-semibold leading-4 text-ink">
                      {label}
                    </span>
                    <span className="mt-0.5 block text-[9px] leading-3 text-muted">
                      {supported ? detail : t("plugins.unavailable")}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        </Section>

        <Section title={t("aggressiveness.title")} hint={modeLabel}>
          <input
            type="range"
            className="range"
            min={0}
            max={100}
            step={1}
            value={aggressiveness}
            disabled={busy}
            onChange={(event: ChangeEvent<HTMLInputElement>) =>
              onAggressivenessChange(Number(event.target.value))
            }
            style={
              {
                "--range-progress": `${aggressiveness}%`,
              } as CSSProperties
            }
            aria-label={t("aggressiveness.aria")}
            aria-valuetext={`${modeLabel} (${aggressiveness}%)`}
          />
          <div className="flex justify-between text-[10px] font-medium text-muted">
            {AGGRESSIVENESS_MODES.map((item) => (
              <span key={item}>{t(`modeLegend.${item}`)}</span>
            ))}
          </div>
          <p className="text-[10px] leading-4 text-muted">
            {t("aggressiveness.presetPrefix")}{" "}
            <span className="font-semibold text-ink">{modeLabel}</span>
            {t("aggressiveness.presetSuffix")}
          </p>
        </Section>
      </div>

      <div className="space-y-2 border-t border-line px-5 py-4">
        {error && (
          <div
            className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] leading-4 text-rose-700"
            role="alert"
          >
            {error}
          </div>
        )}
        <div className="grid grid-cols-2 gap-2">
          <button
            type="button"
            className="btn btn-primary py-2.5"
            onClick={onStart}
            disabled={busy}
          >
            <PlayIcon className="h-3.5 w-3.5" />
            {t("actions.start")}
          </button>
          <button
            type="button"
            className="btn btn-danger py-2.5"
            onClick={onStop}
            disabled={status !== "running"}
          >
            <StopIcon className="h-3.5 w-3.5" />
            {t("actions.stop")}
          </button>
        </div>
      </div>
    </aside>
  );
}
