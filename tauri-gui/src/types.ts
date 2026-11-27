export type Language = "python" | "javascript" | "java" | "csharp";

export type PassName = "rename" | "strings" | "opaque" | "flatten";

export type RunStatus =
  | "idle"
  | "running"
  | "stopping"
  | "completed"
  | "failed"
  | "stopped";

export type StreamName = "stdout" | "stderr" | "system";

export type LogLevel = "info" | "warn" | "error";

export interface FileEntry {
  name: string;
  path: string;
  relativePath: string;
  size: number;
  extension: string | null;
}

export interface LogPayload {
  runId: string;
  stream: "stdout" | "stderr";
  line: string;
}

export interface ExitPayload {
  runId: string;
  code: number | null;
  success: boolean;
}

export interface ProgressPayload {
  runId: string;
  current: number;
  total: number;
}

export interface StartRequest {
  runId: string;
  program: string;
  args: string[];
  cwd?: string | null;
  env?: Record<string, string>;
}

export interface Settings {
  program: string;
  workingDirectory: string;
  extraArguments: string;
}

export interface LogLine {
  id: number;
  time: string;
  stream: StreamName;
  text: string;
  level: LogLevel;
}

export interface LanguageDefinition {
  id: Language;
  label: string;
  extensions: string[];
  passes: PassName[];
}

export const PASS_ORDER: PassName[] = [
  "rename",
  "strings",
  "opaque",
  "flatten",
];

export const PASS_LABELS: Record<PassName, { label: string; detail: string }> = {
  rename: {
    label: "Rename identifiers",
    detail: "Locals and parameters",
  },
  strings: {
    label: "Encrypt strings",
    detail: "Chunked payloads",
  },
  opaque: {
    label: "Opaque predicates",
    detail: "Always-true branches",
  },
  flatten: {
    label: "Flatten control flow",
    detail: "Dispatcher blocks",
  },
};

export const LANGUAGES: LanguageDefinition[] = [
  {
    id: "python",
    label: "Python",
    extensions: ["py"],
    passes: ["rename", "strings", "opaque", "flatten"],
  },
  {
    id: "javascript",
    label: "JavaScript / TypeScript",
    extensions: ["js", "mjs", "cjs", "jsx", "ts", "tsx"],
    passes: ["rename", "strings", "opaque", "flatten"],
  },
  {
    id: "java",
    label: "Java bytecode",
    extensions: ["class", "jar"],
    passes: ["rename"],
  },
  {
    id: "csharp",
    label: "C#",
    extensions: ["cs", "dll", "exe"],
    passes: ["rename"],
  },
];

export function languageDefinition(language: Language): LanguageDefinition {
  return LANGUAGES.find((item) => item.id === language) ?? LANGUAGES[0];
}

export type AggressivenessMode = "safe" | "balanced" | "aggressive" | "maximum";

export interface ModeDefinition {
  id: AggressivenessMode;
  label: string;
}

export const MODES: ModeDefinition[] = [
  { id: "safe", label: "Safe" },
  { id: "balanced", label: "Balanced" },
  { id: "aggressive", label: "Aggressive" },
  { id: "maximum", label: "Maximum" },
];

export function modeForAggressiveness(value: number): AggressivenessMode {
  if (value <= 25) return "safe";
  if (value <= 50) return "balanced";
  if (value <= 75) return "aggressive";
  return "maximum";
}

export function modeLabel(value: number): string {
  const mode = modeForAggressiveness(value);
  return MODES.find((item) => item.id === mode)?.label ?? "Balanced";
}
