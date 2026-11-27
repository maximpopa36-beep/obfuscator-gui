import type { AggressivenessMode, Language, PassName } from "../types";
import { PASS_ORDER } from "../types";

export interface BuildConfigInput {
  inputPath: string;
  outputPath: string;
  language: Language;
  mode: AggressivenessMode;
  passes: PassName[];
}

/**
 * JSON string literals are a compatible subset of TOML basic strings, so this
 * keeps paths with backslashes, quotes or non-ASCII characters valid without a
 * hand-written escaper.
 */
function tomlString(value: string): string {
  return JSON.stringify(value);
}

/**
 * The Rust backend intentionally knows nothing about the Proteus configuration
 * schema.  The frontend turns the form into TOML, the backend writes it to the
 * app cache, and the external CLI consumes it with `obfuscate -c <path>`.
 */
export function buildConfig(input: BuildConfigInput): string {
  const passes = PASS_ORDER.filter((pass) => input.passes.includes(pass));
  return [
    "[project]",
    `input = ${tomlString(input.inputPath)}`,
    `output = ${tomlString(input.outputPath)}`,
    `language = ${tomlString(input.language)}`,
    `mode = ${tomlString(input.mode)}`,
    `passes = [${passes.map(tomlString).join(", ")}]`,
    "overwrite = true",
    "fail_fast = true",
    "",
    "[project.validation]",
    "compile = true",
    "timeout = 120",
    "",
  ].join("\n");
}

/**
 * Splits the optional extra-arguments field.  Double and single quotes group a
 * token, which is enough for paths and values such as `--seed "my seed"`.
 */
export function splitArguments(value: string): string[] {
  const args: string[] = [];
  const pattern = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(value)) !== null) {
    args.push(match[1] ?? match[2] ?? match[3]);
  }
  return args;
}

export function buildCliArguments(
  configPath: string,
  extraArguments: string,
): string[] {
  return [
    "obfuscate",
    "-c",
    configPath,
    ...splitArguments(extraArguments),
  ];
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`;
}

export function errorMessage(error: unknown): string {
  if (typeof error === "string") return error;
  if (error instanceof Error) return error.message;
  return String(error);
}

export function makeRunId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `run-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
