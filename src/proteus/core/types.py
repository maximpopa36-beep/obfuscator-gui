"""Small, language-neutral value objects used by the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class SourceUnit:
    """One input file.

    Raw bytes are kept so a plugin can honour language-specific encoding
    declarations (for example a Python ``# -*- coding: cp1251 -*-`` cookie).
    """

    path: Path
    relative_path: str
    raw: bytes

    @property
    def name(self) -> str:
        return self.path.name

    def text(self, encoding: str = "utf-8") -> str:
        return self.raw.decode(encoding)


@dataclass(frozen=True, slots=True)
class EmittedUnit:
    """The result of ``Obfuscator.emit``.

    Source plugins return text; bytecode plugins (Java class files, .NET
    assemblies) return raw ``data`` so the pipeline never round-trips binary
    output through a text encoding.  ``preview`` lets a binary plugin provide a
    human-readable summary for the GUI.
    """

    text: str = ""
    # Plugins normally emit UTF-8.  Kept explicit so the pipeline can grow
    # support for languages that require a different output encoding.
    encoding: str = "utf-8"
    data: bytes | None = None
    preview: str | None = None
    # Optional output path (relative to the output root).  Binary plugins use
    # this when a rename changes the on-disk file name, for example a renamed
    # Java class or a class entry inside a jar.
    relative_path: str | None = None


@dataclass(frozen=True, slots=True)
class FileResult:
    source: Path
    output: Path | None
    output_bytes: int
    passes: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    preview: str | None = None


@dataclass(frozen=True, slots=True)
class PipelineResult:
    files: tuple[FileResult, ...]
    seed: str
    mapping_path: Path | None
    dry_run: bool
    errors: tuple[tuple[str, str], ...] = ()
