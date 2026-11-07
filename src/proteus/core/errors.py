"""Typed exceptions shared by the core and every language plugin."""

from __future__ import annotations


class ProteusError(Exception):
    """Base class for every error raised by the framework."""


class ConfigError(ProteusError):
    """The configuration file or a CLI override is invalid."""


class UnsupportedLanguageError(ProteusError):
    """A plugin exists but the language is not currently supported."""


class UnsupportedPassError(ProteusError):
    """A pass is not implemented by the selected plugin."""


class ParseError(ProteusError):
    """The input could not be parsed by the language plugin."""


class TransformError(ProteusError):
    """A transformation failed and the file must not be emitted."""


class ValidationError(ProteusError):
    """Generated output failed validation (syntax, compile, or runtime tests)."""


class MappingError(ProteusError):
    """A persisted name mapping is corrupt or collides with source code."""
