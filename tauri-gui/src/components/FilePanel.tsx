import type { FileEntry } from "../types";
import { formatBytes } from "../lib/config";
import { useI18n } from "../lib/i18n";
import { FileIcon } from "./Icons";

interface FilePanelProps {
  title: string;
  files: FileEntry[];
  emptyText: string;
  loading?: boolean;
}

export function FilePanel({ title, files, emptyText, loading }: FilePanelProps) {
  const { t } = useI18n();
  return (
    <section className="card flex min-h-0 flex-col overflow-hidden">
      <div className="flex shrink-0 items-center justify-between border-b border-line px-4 py-2.5">
        <div className="flex items-center gap-2">
          <FileIcon className="h-3.5 w-3.5 text-muted" />
          <h2 className="text-xs font-semibold text-ink">{title}</h2>
        </div>
        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-muted">
          {files.length}
        </span>
      </div>

      <div className="scroll-thin min-h-[150px] flex-1 overflow-auto">
        {files.length === 0 ? (
          <div className="flex h-full min-h-[150px] items-center justify-center px-6 text-center">
            <p className="max-w-[260px] text-[11px] leading-5 text-muted">
              {loading ? t("files.reading") : emptyText}
            </p>
          </div>
        ) : (
          <table className="w-full table-fixed border-collapse text-left text-[11px]">
            <thead className="sticky top-0 z-10 bg-[#f8fafc] text-[10px] uppercase tracking-[0.06em] text-muted">
              <tr>
                <th className="w-[42%] border-b border-line px-3 py-1.5 font-semibold">
                  {t("files.name")}
                </th>
                <th className="border-b border-line px-3 py-1.5 font-semibold">
                  {t("files.relativePath")}
                </th>
                <th className="w-20 border-b border-line px-3 py-1.5 text-right font-semibold">
                  {t("files.size")}
                </th>
              </tr>
            </thead>
            <tbody>
              {files.map((file) => (
                <tr
                  key={file.path}
                  className="border-b border-line/60 last:border-0 hover:bg-[#f8fafc]"
                >
                  <td
                    className="truncate px-3 py-1.5 font-medium text-ink"
                    title={file.path}
                  >
                    {file.name}
                  </td>
                  <td
                    className="truncate px-3 py-1.5 text-muted"
                    title={file.path}
                  >
                    {file.relativePath || "."}
                  </td>
                  <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums text-muted">
                    {formatBytes(file.size)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
