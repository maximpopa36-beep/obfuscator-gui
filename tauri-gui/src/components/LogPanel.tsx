import { useEffect, useRef } from "react";

import type { LogLine } from "../types";
import { lineCountText, useI18n } from "../lib/i18n";

interface LogPanelProps {
  lines: LogLine[];
  running: boolean;
}

const LEVEL_STYLE: Record<LogLine["level"], string> = {
  info: "text-slate-200",
  warn: "text-amber-300",
  error: "text-rose-300",
};

const STREAM_LABEL: Record<LogLine["stream"], string> = {
  stdout: "out",
  stderr: "err",
  system: "sys",
};

export function LogPanel({ lines, running }: LogPanelProps) {
  const { lang, t } = useI18n();
  const containerRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);

  useEffect(() => {
    const container = containerRef.current;
    if (container && stickToBottom.current) {
      container.scrollTop = container.scrollHeight;
    }
  }, [lines]);

  return (
    <section className="card flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex shrink-0 items-center justify-between border-b border-line px-4 py-2.5">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-semibold text-ink">{t("log.title")}</h2>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wide ${
              running
                ? "border-blue-200 bg-blue-50 text-accent-strong"
                : "border-line bg-slate-50 text-muted"
            }`}
          >
            <span
              className={`h-1 w-1 rounded-full ${
                running ? "bg-accent soft-pulse" : "bg-slate-400"
              }`}
            />
            {running ? t("log.live") : t("log.idle")}
          </span>
        </div>
        <span className="text-[10px] tabular-nums text-muted">
          {lineCountText(lang, lines.length)}
        </span>
      </div>

      <div
        ref={containerRef}
        className="scroll-thin min-h-[140px] flex-1 overflow-auto bg-[#0f172a] p-3 font-mono text-[11px] leading-[1.65]"
        role="log"
        aria-label={t("log.aria")}
        onScroll={() => {
          const container = containerRef.current;
          if (!container) return;
          stickToBottom.current =
            container.scrollHeight -
              container.scrollTop -
              container.clientHeight <
            28;
        }}
      >
        {lines.length === 0 ? (
          <p className="text-slate-500">{t("log.empty")}</p>
        ) : (
          lines.map((line) => (
            <div
              key={line.id}
              className={`flex gap-2 whitespace-pre-wrap break-words ${LEVEL_STYLE[line.level]}`}
            >
              <span className="shrink-0 select-none text-slate-500">
                {line.time}
              </span>
              <span
                className={`w-7 shrink-0 select-none text-[9px] font-semibold uppercase leading-[1.9] ${
                  line.stream === "system"
                    ? "text-sky-400"
                    : line.stream === "stderr"
                      ? "text-rose-400"
                      : "text-slate-500"
                }`}
              >
                {STREAM_LABEL[line.stream]}
              </span>
              <span className="min-w-0 flex-1">{line.text}</span>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
