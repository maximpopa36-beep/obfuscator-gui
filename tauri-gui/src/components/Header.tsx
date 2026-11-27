import type { RunStatus } from "../types";

const STATUS_LABEL: Record<RunStatus, string> = {
  idle: "Idle",
  running: "Running",
  stopping: "Stopping…",
  completed: "Completed",
  failed: "Failed",
  stopped: "Stopped",
};

const STATUS_STYLE: Record<RunStatus, { dot: string; pill: string }> = {
  idle: {
    dot: "bg-slate-400",
    pill: "border-line bg-white text-muted",
  },
  running: {
    dot: "bg-accent soft-pulse",
    pill: "border-blue-200 bg-blue-50 text-accent-strong",
  },
  stopping: {
    dot: "bg-amber-500 soft-pulse",
    pill: "border-amber-200 bg-amber-50 text-amber-700",
  },
  completed: {
    dot: "bg-emerald-500",
    pill: "border-emerald-200 bg-emerald-50 text-emerald-700",
  },
  failed: {
    dot: "bg-rose-500",
    pill: "border-rose-200 bg-rose-50 text-rose-700",
  },
  stopped: {
    dot: "bg-slate-500",
    pill: "border-slate-200 bg-slate-100 text-slate-600",
  },
};

interface HeaderProps {
  status: RunStatus;
}

export function Header({ status }: HeaderProps) {
  const style = STATUS_STYLE[status];
  return (
    <header className="flex shrink-0 items-center justify-between border-b border-line bg-card px-5 py-3.5">
      <div className="flex items-baseline gap-3">
        <h1 className="text-[26px] font-semibold leading-none tracking-tight text-ink">
          Proteus
        </h1>
        <span className="text-xs font-medium text-muted">
          source obfuscation pipeline
        </span>
      </div>

      <div
        className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-[11px] font-semibold ${style.pill}`}
        role="status"
        aria-live="polite"
      >
        <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} />
        {STATUS_LABEL[status]}
      </div>
    </header>
  );
}
