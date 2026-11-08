"""TOML configuration loading and validation."""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from .errors import ConfigError
from .modes import deep_merge, get_mode


@dataclass(frozen=True, slots=True)
class ValidationConfig:
    compile: bool = True
    command: str | None = None
    timeout: float = 120.0


@dataclass(frozen=True, slots=True)
class Config:
    input: Path
    output: Path
    language: str
    mode: str | None = None
    passes: tuple[str, ...] = ("rename", "strings", "opaque")
    seed: str | None = None
    mapping: Path | None = None
    dry_run: bool = False
    overwrite: bool = True
    fail_fast: bool = True
    collect_previews: bool = False
    excludes: tuple[str, ...] = ()
    plugin_options: Mapping[str, Any] = field(default_factory=dict)
    validation: ValidationConfig = field(default_factory=ValidationConfig)
    config_path: Path | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "Config":
        config_path = Path(path).expanduser().resolve()
        try:
            data = config_path.read_bytes()
        except FileNotFoundError as exc:
            raise ConfigError(f"config file not found: {config_path}") from exc
        except OSError as exc:
            raise ConfigError(f"cannot read {config_path}: {exc}") from exc
        # Windows editors (Notepad, PowerShell's Set-Content) often prepend a
        # UTF-8 BOM; tomllib rejects it as part of the first key.
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        try:
            raw = tomllib.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot parse {config_path}: {exc}") from exc

        if not isinstance(raw, dict):
            raise ConfigError("the configuration root must be a table")

        # Accept both [project] and flat top-level keys for small configs.
        project = raw.get("project")
        if project is None:
            project = {
                key: value
                for key, value in raw.items()
                if not isinstance(value, Mapping)
            }
        if not isinstance(project, Mapping):
            raise ConfigError("[project] must be a table")

        language = _required_str(project, "language", "project.language")
        input_raw = _required_str(project, "input", "project.input")
        output_raw = _required_str(project, "output", "project.output")
        base = config_path.parent

        input_path = _resolve(base, input_raw)
        output_path = _resolve(base, output_raw)
        if not input_path.exists():
            raise ConfigError(f"input path does not exist: {input_path}")
        if input_path.is_file() and not input_path.suffix:
            raise ConfigError(f"input file has no extension: {input_path}")

        mapping_raw = project.get("mapping")
        mapping_path = (
            _resolve(base, _as_str(mapping_raw, "project.mapping"))
            if mapping_raw is not None
            else None
        )

        passes_raw = project.get("passes", ["rename", "strings", "opaque"])
        passes = _as_str_list(passes_raw, "project.passes")
        if not passes:
            raise ConfigError("project.passes must contain at least one pass")
        if len(set(passes)) != len(passes):
            raise ConfigError("project.passes contains duplicates")

        # A mode is a baseline.  Explicit passes and plugin options still win.
        mode_raw = project.get("mode", "balanced")
        mode = _as_str(mode_raw, "project.mode") if mode_raw is not None else None
        preset = get_mode(mode) if mode else None
        if "passes" not in project and preset is not None:
            passes = list(preset.passes)

        excludes = _as_str_list(project.get("excludes", []), "project.excludes")

        seed = project.get("seed")
        if seed is not None:
            seed = _as_str(seed, "project.seed").strip() or None

        plugin_options_raw = raw.get(language, {})
        if not isinstance(plugin_options_raw, Mapping):
            raise ConfigError(f"[{language}] must be a table")
        plugin_options: dict[str, Any] = dict(plugin_options_raw)
        if preset is not None:
            plugin_options = deep_merge(preset.options_for(language), plugin_options)

        validation_raw = project.get("validation", raw.get("validation", {}))
        if not isinstance(validation_raw, Mapping):
            raise ConfigError("[validation] must be a table")
        validation = ValidationConfig(
            compile=_as_bool(validation_raw.get("compile", True), "validation.compile"),
            command=(
                _as_str(validation_raw["command"], "validation.command")
                if validation_raw.get("command") is not None
                else None
            ),
            timeout=float(validation_raw.get("timeout", 120.0)),
        )
        if validation.timeout <= 0:
            raise ConfigError("validation.timeout must be positive")

        return cls(
            input=input_path,
            output=output_path,
            language=language,
            mode=mode,
            passes=tuple(passes),
            seed=seed,
            mapping=mapping_path,
            dry_run=_as_bool(project.get("dry_run", False), "project.dry_run"),
            overwrite=_as_bool(project.get("overwrite", True), "project.overwrite"),
            fail_fast=_as_bool(project.get("fail_fast", True), "project.fail_fast"),
            collect_previews=_as_bool(
                project.get("collect_previews", False), "project.collect_previews"
            ),
            excludes=tuple(excludes),
            plugin_options=plugin_options,
            validation=validation,
            config_path=config_path,
        )

    def with_overrides(self, **overrides: Any) -> "Config":
        return replace(self, **overrides)

    # --------------------------------------------------------------- persistence

    def to_toml(self) -> str:
        """Serialize this config to TOML (used by the GUI's Save action).

        Paths are written as absolute paths so that a config created in the GUI
        can be moved or loaded from any working directory.  String values are
        escaped with JSON string rules, which are a compatible subset of TOML
        basic strings.
        """

        project: dict[str, Any] = {
            "input": _toml_path(self.input),
            "output": _toml_path(self.output),
            "language": self.language,
        }
        if self.mode:
            project["mode"] = self.mode
        project["passes"] = list(self.passes)
        if self.seed is not None:
            project["seed"] = self.seed
        if self.mapping is not None:
            project["mapping"] = _toml_path(self.mapping)
        project["overwrite"] = self.overwrite
        project["fail_fast"] = self.fail_fast
        project["dry_run"] = self.dry_run
        project["collect_previews"] = self.collect_previews
        if self.excludes:
            project["excludes"] = list(self.excludes)

        lines: list[str] = ["[project]"]
        _emit_table(lines, project)

        lines.append("")
        lines.append("[project.validation]")
        _emit_table(
            lines,
            {
                "compile": self.validation.compile,
                "command": self.validation.command,
                "timeout": self.validation.timeout,
            },
        )

        for section, options in self.plugin_options.items():
            if not isinstance(options, Mapping):
                continue
            lines.append("")
            prefix = f"{self.language}.{section}"
            lines.append(f"[{prefix}]")
            _emit_table(lines, options, prefix=prefix)

        return "\n".join(lines).rstrip() + "\n"

    def save(self, path: str | os.PathLike[str] | None = None) -> Path:
        """Atomically write this config as TOML and return the target path."""

        raw_target = path if path is not None else self.config_path
        if raw_target is None:
            raise ConfigError("no config path supplied for save()")
        target = Path(raw_target).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        data = self.to_toml().encode("utf-8")

        fd, tmp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_name, target)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
        return target


def _resolve(base: Path, value: str) -> Path:
    expanded = Path(os.path.expandvars(value)).expanduser()
    if not expanded.is_absolute():
        expanded = base / expanded
    return expanded.resolve()


def _required_str(table: Mapping[str, Any], key: str, label: str) -> str:
    if key not in table:
        raise ConfigError(f"missing required key {label}")
    return _as_str(table[key], label)


def _as_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{label} must be a non-empty string")
    return value


def _as_str_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{label} must be a list of strings")
    return list(value)


def _as_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{label} must be a boolean")
    return value


# --------------------------------------------------------------- TOML writing


def _toml_path(path: Path) -> str:
    return path.as_posix()


def _toml_key(key: str) -> str:
    if key and all(char.isascii() and (char.isalnum() or char in "_-") for char in key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Path):
        return json.dumps(_toml_path(value), ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise ConfigError(f"cannot serialize value of type {type(value).__name__} to TOML")


def _emit_table(
    lines: list[str], table: Mapping[str, Any], *, prefix: str = ""
) -> None:
    scalars: dict[str, Any] = {}
    nested: dict[str, Mapping[str, Any]] = {}
    for key, value in table.items():
        if value is None:
            continue
        if isinstance(value, Mapping):
            nested[key] = value
        else:
            scalars[key] = value

    for key, value in scalars.items():
        lines.append(f"{_toml_key(key)} = {_toml_value(value)}")

    for key, sub in nested.items():
        child = f"{prefix}.{_toml_key(key)}" if prefix else _toml_key(key)
        lines.append("")
        lines.append(f"[{child}]")
        _emit_table(lines, sub, prefix=child)
