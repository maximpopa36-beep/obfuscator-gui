import type { RunStatus } from "../types";
import { fileCountText, useI18n } from "../lib/i18n";

interface ProgressBarProps {
  status: RunStatus;
  progress: { current: number; total: number } | null;
}

export function ProgressBar({ status, progress }: ProgressBarProps) {
  const { lang, t } = useI18n();
  const running = status === "running" || status === "stopping";
  const indeterminate = running && !progress;
  const percent =
    status === "completed"
      ? 100
      : progress && progress.total > 0
        ? Math.min(100, Math.round((progress.current / progress.total) * 100))
        : 0;

  const detail =
    progress && progress.total > 0
      ? fileCountText(lang, progress.current, progress.total)
      : running
        ? t("progress.waiting")
        : status === "completed"
          ? t("progress.written")
          : t("progress.none");

  return (
    <section className="card shrink-0 px-4 py-3" aria-label={t("progress.aria")}>
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          {running && (
            <span className="h-1.5 w-1.5 rounded-full bg-accent soft-pulse" />
          )}
          <span className="text-xs font-semibold text-ink">
            {t(`progress.${status}`)}
          </span>
        </div>
        <span className="text-[11px] tabular-nums text-muted">{detail}</span>
      </div>

      <div
        className="relative mt-2 h-2 overflow-hidden rounded-full bg-[#e2e8f0]"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={indeterminate ? undefined : percent}
        aria-label={
          indeterminate
            ? t("progress.indeterminate")
            : t("progress.percent", { percent })
        }
      >
        <div
          className={`h-full rounded-full bg-accent transition-[width] duration-300 ease-out ${
            indeterminate ? "progress-indeterminate w-1/3" : ""
          }`}
          style={indeterminate ? undefined : { width: `${percent}%` }}
        />
      </div>
    </section>
  );
}
