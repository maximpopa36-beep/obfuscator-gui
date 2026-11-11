"""Obfuscation modes (presets) shared by CLI, GUI, and config loading.

A mode is intentionally a *baseline*, not a lock.  Explicit options in
``[python.rename]`` (or the GUI fields) override the preset.  This gives users a
one-click starting point without making the configuration system opaque.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Mapping

from .errors import ConfigError

if TYPE_CHECKING:  # pragma: no cover
    from .config import Config


@dataclass(frozen=True, slots=True)
class ModePreset:
    name: str
    title: str
    description: str
    risk: str
    passes: tuple[str, ...]
    plugin_options: Mapping[str, Any]
    language_options: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    @property
    def options(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self.plugin_options))

    def options_for(self, language: str) -> dict[str, Any]:
        """Return the preset baseline for one language.

        ``plugin_options`` is the Python baseline (historically the only one).
        Other languages receive their own options, or an empty table when the
        preset has nothing language-specific to add.  This keeps Python-shaped
        keys such as ``module_symbols`` out of the Java and C# plugins, which
        reject unknown options instead of silently ignoring them.
        """

        if language == "python":
            return self.options
        return copy.deepcopy(dict(self.language_options.get(language, {})))


def _preset(
    name: str,
    title: str,
    description: str,
    risk: str,
    passes: tuple[str, ...],
    *,
    module_symbols: bool = False,
    module_variables: bool = False,
    strings_min_length: int = 1,
    strings_chunk_size: int = 16,
    decoder_variants: int = 3,
    opaque_probability: float = 0.25,
    flatten_min_statements: int = 3,
) -> ModePreset:
    strings = {
        "min_length": strings_min_length,
        "codec": "hmac",
        "chunk_size": strings_chunk_size,
        "decoder_variants": decoder_variants,
    }
    return ModePreset(
        name=name,
        title=title,
        description=description,
        risk=risk,
        passes=passes,
        plugin_options=MappingProxyType(
            {
                "rename": {
                    "locals": True,
                    "module_symbols": module_symbols,
                    "module_variables": module_variables,
                    "preserve": ["main", "self", "cls"],
                    "preserve_patterns": ["__*__"],
                    "skip_dynamic_modules": True,
                },
                "strings": strings,
                "opaque": {"probability": opaque_probability},
                "flatten": {"min_statements": flatten_min_statements},
            }
        ),
        language_options=MappingProxyType(
            {
                "javascript": MappingProxyType(
                    {
                        "rename": {
                            "preserve": ["main"],
                            "preserve_patterns": ["__*__"],
                        },
                        "strings": dict(strings),
                        "opaque": {"probability": opaque_probability},
                        "flatten": {"min_statements": flatten_min_statements},
                    }
                ),
                "java": MappingProxyType(
                    {
                        "rename": {
                            "members": "private",
                            "preserve": ["main"],
                        }
                    }
                ),
                "csharp": MappingProxyType(
                    {
                        "rename": {
                            "locals": True,
                            "parameters": True,
                            "members": name in ("aggressive", "maximum"),
                            "preserve": ["value"],
                        }
                    }
                ),
            }
        ),
    )


MODES: dict[str, ModePreset] = {
    "safe": _preset(
        "safe",
        "Library-safe",
        "Renames locals and encrypts strings. Keeps the public module surface, "
        "class members, and dynamic-name modules intact.",
        "Lowest compatibility risk. Not intended to resist a determined analyst.",
        ("rename", "strings"),
        strings_min_length=2,
        strings_chunk_size=32,
        decoder_variants=2,
        opaque_probability=0.0,
    ),
    "balanced": _preset(
        "balanced",
        "Balanced",
        "The default application mode: local renaming, string encryption, and a "
        "light layer of opaque predicates.",
        "Module-level functions/classes keep their names, so external imports "
        "remain valid.",
        ("rename", "opaque", "strings"),
        strings_chunk_size=16,
        decoder_variants=3,
        opaque_probability=0.25,
    ),
    "aggressive": _preset(
        "aggressive",
        "Aggressive",
        "Renames module symbols too, adds control-flow flattening, and increases "
        "opaque predicates.",
        "Best for a closed, fully bundled application.  Directory inputs rewrite "
        "exact in-tree imports; dynamic imports still require a manual review.",
        ("flatten", "rename", "opaque", "strings"),
        module_symbols=True,
        strings_chunk_size=8,
        decoder_variants=4,
        opaque_probability=0.75,
        flatten_min_statements=3,
    ),
    "maximum": _preset(
        "maximum",
        "Maximum (closed world)",
        "Everything enabled, including module variables. Use only when the whole "
        "program is obfuscated together.",
        "High risk: can break imports, reflection, pickling, globals(), and "
        "external integrations. Requires a closed-world build.",
        ("flatten", "rename", "opaque", "strings"),
        module_symbols=True,
        module_variables=True,
        strings_chunk_size=4,
        decoder_variants=5,
        opaque_probability=1.0,
        flatten_min_statements=2,
    ),
}


def mode_names() -> tuple[str, ...]:
    return tuple(MODES)


def get_mode(name: str) -> ModePreset:
    try:
        return MODES[name]
    except KeyError as exc:
        available = ", ".join(mode_names())
        raise ConfigError(
            f"unknown obfuscation mode {name!r}; available modes: {available}"
        ) from exc


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``."""

    result: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        current = result.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            result[key] = deep_merge(current, value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def apply_mode(
    config: "Config", mode: str, *, merge_config: bool = True
) -> "Config":
    """Return a config with the mode baseline applied.

    ``merge_config=True`` keeps explicit plugin options from the config and lets
    them override the preset.  ``merge_config=False`` is used by the CLI
    ``--mode`` switch to force a preset.
    """

    preset = get_mode(mode)
    if merge_config:
        options = deep_merge(
            preset.options_for(config.language), config.plugin_options
        )
    else:
        options = preset.options_for(config.language)
    return replace(
        config,
        mode=preset.name,
        passes=preset.passes,
        plugin_options=options,
    )
