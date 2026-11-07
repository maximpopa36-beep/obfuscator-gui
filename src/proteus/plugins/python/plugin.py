"""Python language plugin: AST in, AST out.

Backend: CPython's built-in ``ast`` module (no native toolchain required).
The plugin is intentionally self-contained; it shares only the language-neutral
configuration, seed, mapping, and pipeline contracts with the core.

Pass order is configuration-driven.  A safe default is:

    flatten -> rename -> opaque -> strings

``flatten`` is optional and deliberately conservative.  When it is disabled,
``rename -> strings -> opaque`` is the recommended order.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import (
    ConfigError,
    ParseError,
    UnsupportedLanguageError,
    UnsupportedPassError,
    ValidationError,
)
from ...core.types import EmittedUnit, SourceUnit
from ..base import Obfuscator
from .flatten import FlattenOptions, flatten
from .opaque import OpaqueOptions, inject_opaque
from .package import PackagePlan, build_package_plan
from .renamer import RenameOptions, rename
from .strings import StringOptions, encrypt_strings
from .util import decode_source

_TOP_LEVEL_KEYS = {"rename", "strings", "opaque", "flatten"}


@dataclass(frozen=True, slots=True)
class PythonOptions:
    rename: RenameOptions
    strings: StringOptions
    opaque: OpaqueOptions
    flatten: FlattenOptions

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "PythonOptions":
        unknown = set(raw) - _TOP_LEVEL_KEYS
        if unknown:
            raise ConfigError(
                f"[python] unknown option table(s): {', '.join(sorted(unknown))}"
            )

        def table(name: str) -> Mapping[str, Any]:
            value = raw.get(name, {})
            if not isinstance(value, Mapping):
                raise ConfigError(f"[python.{name}] must be a table")
            return value

        return cls(
            rename=RenameOptions.from_mapping(table("rename")),
            strings=StringOptions.from_mapping(table("strings")),
            opaque=OpaqueOptions.from_mapping(table("opaque")),
            flatten=FlattenOptions.from_mapping(table("flatten")),
        )


class PythonObfuscator(Obfuscator):
    language = "python"
    extensions = (".py",)
    capabilities = frozenset({"rename", "strings", "opaque", "flatten"})
    display_name = "Python (CPython AST)"

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(options)
        self.python_options = PythonOptions.from_mapping(self.options)
        self._meta: dict[str, tuple[str, str]] = {}
        self._package_plan: PackagePlan | None = None

    def check_supported(self) -> None:
        if sys.version_info < (3, 11):
            raise UnsupportedLanguageError(
                "python plugin requires CPython 3.11 or newer"
            )
        if not hasattr(ast, "unparse"):
            raise UnsupportedLanguageError("ast.unparse is unavailable in this CPython")

    def prepare(
        self, units: tuple[SourceUnit, ...], ctx: TransformContext
    ) -> None:
        self._package_plan = build_package_plan(
            units, ctx, self.python_options.rename
        )

    # ---------------------------------------------------------------- pipeline

    def parse(self, unit: SourceUnit, ctx: TransformContext) -> ast.Module:
        if (
            self._package_plan is not None
            and unit.relative_path in self._package_plan.trees
        ):
            self._meta[unit.relative_path] = (
                self._package_plan.sources[unit.relative_path],
                self._package_plan.encodings[unit.relative_path],
            )
            return self._package_plan.trees[unit.relative_path]
        try:
            source, encoding = decode_source(unit.raw, unit.path)
        except ValueError as exc:
            raise ParseError(str(exc)) from exc
        try:
            tree = ast.parse(source, filename=str(unit.path), mode="exec")
        except (SyntaxError, ValueError) as exc:
            detail = getattr(exc, "msg", str(exc))
            line = getattr(exc, "lineno", None)
            where = f"line {line}: " if line else ""
            raise ParseError(f"{where}{detail}") from exc
        self._meta[unit.relative_path] = (source, encoding)
        return tree

    def transform(
        self, tree: ast.Module, unit: SourceUnit, ctx: TransformContext
    ) -> ast.Module:
        options = self.python_options
        module_names = (
            self._package_plan.names_for(unit.relative_path)
            if self._package_plan is not None
            else None
        )
        for pass_name in ctx.config.passes:
            if pass_name == "flatten":
                tree = flatten(tree, ctx, options.flatten)
            elif pass_name == "rename":
                tree = rename(
                    tree, ctx, options.rename, module_names=module_names
                )
            elif pass_name == "strings":
                tree = encrypt_strings(tree, ctx, options.strings)
            elif pass_name == "opaque":
                tree = inject_opaque(tree, ctx, options.opaque)
            else:  # defensive: the core already checks capabilities
                raise UnsupportedPassError(
                    f"python plugin does not implement pass {pass_name!r}"
                )
        ast.fix_missing_locations(tree)
        return tree

    def emit(
        self, tree: ast.Module, unit: SourceUnit, ctx: TransformContext
    ) -> EmittedUnit:
        ast.fix_missing_locations(tree)
        text = ast.unparse(tree)
        meta = self._meta.get(unit.relative_path)
        if meta:
            source, _encoding = meta
            first_line = source.splitlines()[0] if source.splitlines() else ""
            if first_line.startswith("#!") and not text.startswith("#!"):
                text = first_line + "\n" + text
        if not text.endswith("\n"):
            text += "\n"
        return EmittedUnit(text=text, encoding="utf-8")

    def validate(
        self, emitted: EmittedUnit, unit: SourceUnit, ctx: TransformContext
    ) -> None:
        try:
            compile(emitted.text, str(unit.path), "exec")
        except (SyntaxError, ValueError) as exc:
            detail = getattr(exc, "msg", str(exc))
            line = getattr(exc, "lineno", None)
            where = f"line {line}: " if line else ""
            raise ValidationError(f"generated Python is invalid ({where}{detail})") from exc
