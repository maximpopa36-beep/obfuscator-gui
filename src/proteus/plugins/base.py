"""The plugin contract.

The core deliberately knows nothing about Python's ``ast``, Babel, or JVM
bytecode.  Each language owns its parser, IR, transforms, printer, and
validator.  The core only orchestrates parse -> transform -> emit.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Mapping

from ..core.errors import UnsupportedLanguageError

if TYPE_CHECKING:
    from ..core.context import TransformContext
    from ..core.types import EmittedUnit, SourceUnit


class Obfuscator(ABC):
    """Interface implemented by every language plugin."""

    language: ClassVar[str]
    extensions: ClassVar[tuple[str, ...]]
    capabilities: ClassVar[frozenset[str]]
    display_name: ClassVar[str] = ""

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        self.options: Mapping[str, Any] = MappingProxyType(dict(options or {}))

    def prepare(
        self, units: tuple["SourceUnit", ...], ctx: "TransformContext"
    ) -> None:
        """Optional package-level analysis before any file is transformed.

        A plugin can use this hook to build a cross-file index, pre-allocate
        names in the shared mapping, or reject an unsound build before output is
        written.  The default implementation does nothing.
        """

    def check_supported(self) -> None:
        """Raise ``UnsupportedLanguageError`` when the plugin cannot run.

        This is the graceful-degradation hook.  A plugin may be registered
        while its backend is not installed, its minimum native toolchain is
        missing, or its implementation is still a stub.
        """

    @abstractmethod
    def parse(self, unit: "SourceUnit", ctx: "TransformContext") -> Any:
        """Parse one file into a plugin-private intermediate representation."""

    @abstractmethod
    def transform(self, tree: Any, unit: "SourceUnit", ctx: "TransformContext") -> Any:
        """Apply the configured passes to the parsed representation."""

    @abstractmethod
    def emit(self, tree: Any, unit: "SourceUnit", ctx: "TransformContext") -> "EmittedUnit":
        """Pretty-print / serialize the transformed representation."""

    def validate(
        self, emitted: "EmittedUnit", unit: "SourceUnit", ctx: "TransformContext"
    ) -> None:
        """Validate generated output.  The default is a no-op.

        Plugins should at least re-parse or compile their own output.  Runtime
        tests belong in the pipeline's optional external validation command.
        """

    def finalize(self, ctx: "TransformContext") -> Mapping[str, str]:
        """Return extra generated files (runtime stubs, maps, ...).

        Keys are paths relative to the output directory.  This is useful for
        languages whose decoder must be emitted as a companion module.
        """

        return {}

    def close(self) -> None:
        """Release backend resources (subprocesses, temporary files, ...).

        The pipeline calls this once per build, on success or failure.  The
        default implementation does nothing.
        """


class UnsupportedPlugin(Obfuscator):
    """A registered placeholder for a language whose backend is not ready."""

    reason: ClassVar[str] = "backend is not implemented"

    def check_supported(self) -> None:
        raise UnsupportedLanguageError(
            f"language {self.language!r} is not supported: {self.reason}"
        )

    def parse(self, unit: "SourceUnit", ctx: "TransformContext") -> Any:
        self.check_supported()

    def transform(self, tree: Any, unit: "SourceUnit", ctx: "TransformContext") -> Any:
        self.check_supported()

    def emit(self, tree: Any, unit: "SourceUnit", ctx: "TransformContext") -> "EmittedUnit":
        self.check_supported()
