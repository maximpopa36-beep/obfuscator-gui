"""Proteus: a modular, multi-language source obfuscation pipeline."""

from __future__ import annotations

__version__ = "0.1.0"

from .core import (
    Config,
    MappingError,
    NameMapping,
    ParseError,
    PipelineResult,
    PluginRegistry,
    ProteusError,
    TransformError,
    UnsupportedLanguageError,
    UnsupportedPassError,
    ValidationError,
    apply_mode,
    get_mode,
    mode_names,
)

__all__ = [
    "__version__",
    "Config",
    "MappingError",
    "NameMapping",
    "ParseError",
    "PipelineResult",
    "PluginRegistry",
    "ProteusError",
    "TransformError",
    "UnsupportedLanguageError",
    "UnsupportedPassError",
    "ValidationError",
    "apply_mode",
    "get_mode",
    "mode_names",
]
