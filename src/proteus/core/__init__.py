"""Language-neutral orchestration for Proteus."""

from __future__ import annotations

from .config import Config, ValidationConfig
from .context import TransformContext
from .errors import (
    ConfigError,
    MappingError,
    ParseError,
    ProteusError,
    TransformError,
    UnsupportedLanguageError,
    UnsupportedPassError,
    ValidationError,
)
from .mapping import NameMapping
from .modes import (
    MODES,
    ModePreset,
    apply_mode,
    deep_merge,
    get_mode,
    mode_names,
)
from .registry import PluginRegistry, default_registry
from .rng import SeedMaterial, new_master_seed
from .types import EmittedUnit, FileResult, PipelineResult, SourceUnit

__all__ = [
    "Config",
    "ValidationConfig",
    "TransformContext",
    "ProteusError",
    "ConfigError",
    "MappingError",
    "ParseError",
    "TransformError",
    "UnsupportedLanguageError",
    "UnsupportedPassError",
    "ValidationError",
    "NameMapping",
    "PluginRegistry",
    "default_registry",
    "MODES",
    "ModePreset",
    "apply_mode",
    "deep_merge",
    "get_mode",
    "mode_names",
    "SeedMaterial",
    "new_master_seed",
    "EmittedUnit",
    "FileResult",
    "PipelineResult",
    "SourceUnit",
]
