"""Plugin discovery and lifecycle."""

from __future__ import annotations

import importlib
import importlib.metadata
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from ..plugins.base import Obfuscator
from .errors import UnsupportedLanguageError

_BUILTINS: tuple[tuple[str, str], ...] = (
    ("proteus.plugins.python.plugin", "PythonObfuscator"),
    ("proteus.plugins.javascript.plugin", "JavaScriptObfuscator"),
    ("proteus.plugins.java.plugin", "JavaObfuscator"),
    ("proteus.plugins.csharp.plugin", "CSharpObfuscator"),
)


@dataclass(frozen=True, slots=True)
class PluginDescription:
    language: str
    display_name: str
    extensions: tuple[str, ...]
    capabilities: tuple[str, ...]
    supported: bool
    reason: str | None = None


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, type[Obfuscator]] = {}

    def register(self, plugin: type[Obfuscator]) -> None:
        if not isinstance(plugin, type) or not issubclass(plugin, Obfuscator):
            raise TypeError("plugin must be an Obfuscator subclass")
        language = plugin.language.strip().lower()
        if not language:
            raise ValueError("plugin.language must not be empty")
        if language in self._plugins:
            raise ValueError(f"duplicate plugin for language {language!r}")
        self._plugins[language] = plugin

    def load_builtins(self) -> None:
        for module_name, class_name in _BUILTINS:
            module = importlib.import_module(module_name)
            self.register(getattr(module, class_name))

    def load_entry_points(self, group: str = "proteus.plugins") -> None:
        """Load third-party plugins declared with package entry points."""

        try:
            discovered = importlib.metadata.entry_points(group=group)
        except TypeError:  # pragma: no cover - old importlib.metadata
            discovered = importlib.metadata.entry_points().get(group, [])
        for entry in discovered:
            plugin = entry.load()
            if not isinstance(plugin, type) or not issubclass(plugin, Obfuscator):
                raise TypeError(f"entry point {entry.name!r} is not an Obfuscator")
            self.register(plugin)

    def languages(self) -> tuple[str, ...]:
        return tuple(sorted(self._plugins))

    def get_class(self, language: str) -> type[Obfuscator]:
        key = language.strip().lower()
        try:
            return self._plugins[key]
        except KeyError as exc:
            available = ", ".join(self.languages()) or "<none>"
            raise UnsupportedLanguageError(
                f"unknown language {language!r}; available plugins: {available}"
            ) from exc

    def create(
        self, language: str, options: Mapping[str, Any] | None = None
    ) -> Obfuscator:
        plugin = self.get_class(language)(options)
        plugin.check_supported()
        return plugin

    def describe(self) -> tuple[PluginDescription, ...]:
        descriptions: list[PluginDescription] = []
        for language in self.languages():
            plugin = self._plugins[language]
            supported = True
            reason: str | None = None
            try:
                plugin({}).check_supported()
            except UnsupportedLanguageError as exc:
                supported = False
                reason = str(exc)
            except Exception as exc:  # pragma: no cover - defensive
                supported = False
                reason = f"{type(exc).__name__}: {exc}"
            descriptions.append(
                PluginDescription(
                    language=language,
                    display_name=plugin.display_name or language,
                    extensions=tuple(plugin.extensions),
                    capabilities=tuple(sorted(plugin.capabilities)),
                    supported=supported,
                    reason=reason,
                )
            )
        return tuple(descriptions)


def default_registry() -> PluginRegistry:
    registry = PluginRegistry()
    registry.load_builtins()
    registry.load_entry_points()
    return registry
