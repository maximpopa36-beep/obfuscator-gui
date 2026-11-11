"""JVM bytecode plugin.

The plugin consumes compiled ``.class`` files (or ``.jar`` archives) and renames
private fields and methods.  It does not rename public/protected members,
constructors, classes, or members of serializable/record/nestmate classes,
because those are observable by external code, reflection, serialization, or
other class files.

Compiled bytecode is the right layer for Java: a constant-pool reference and a
descriptor are unambiguous, whereas source-level regex rewriting cannot safely
follow overloads, generics, or lambdas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import ConfigError, ParseError, ValidationError
from ...core.types import EmittedUnit, SourceUnit
from ..base import Obfuscator
from .classfile import (
    ClassFile,
    ClassPlan,
    JarEntry,
    plan_class,
    plan_class_names,
    read_jar,
    write_jar,
)

_ALLOWED_OPTIONS = {"rename"}
_ALLOWED_RENAME_OPTIONS = {"members", "locals", "preserve", "classes"}
_DEFAULT_PRESERVE = ("main",)


@dataclass(slots=True)
class _ClassUnit:
    relative_path: str
    class_file: ClassFile
    preview: str = ""
    renamed: int = 0
    original_name: str = ""


@dataclass(slots=True)
class _JarUnit:
    relative_path: str
    entries: list[JarEntry]
    preview: str = ""
    renamed: int = 0


class JavaObfuscator(Obfuscator):
    language = "java"
    extensions = (".class", ".jar")
    capabilities = frozenset({"rename"})
    display_name = "Java bytecode (class-file renamer)"

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(options)
        unknown = set(self.options) - _ALLOWED_OPTIONS
        if unknown:
            raise ConfigError(
                "[java] unknown option table(s): " + ", ".join(sorted(unknown))
            )
        rename = self.options.get("rename", {})
        if not isinstance(rename, Mapping):
            raise ConfigError("[java.rename] must be a table")
        unknown = set(rename) - _ALLOWED_RENAME_OPTIONS
        if unknown:
            raise ConfigError(
                "[java.rename] unknown key(s): " + ", ".join(sorted(unknown))
            )
        members = str(rename.get("members", "private")).strip().lower()
        if members not in ("private", "none"):
            raise ConfigError(
                "[java.rename].members must be 'private' or 'none'; package-wide "
                "renaming needs whole-program hierarchy analysis"
            )
        self._members = members
        self._locals = bool(rename.get("locals", False))
        classes = str(rename.get("classes", "none")).strip().lower()
        if classes not in ("none", "package", "all"):
            raise ConfigError(
                "[java.rename].classes must be 'none', 'package', or 'all'"
            )
        self._classes = classes
        preserve = rename.get("preserve", _DEFAULT_PRESERVE)
        if isinstance(preserve, str):
            preserve = [preserve]
        if not isinstance(preserve, (list, tuple)) or not all(
            isinstance(item, str) for item in preserve
        ):
            raise ConfigError("[java.rename].preserve must be a list of strings")
        self._preserve = tuple(preserve)

        self._plans: dict[str, ClassPlan] = {}
        self._class_renames: dict[str, str] = {}
        self._cache: dict[str, _ClassUnit | _JarUnit] = {}

    # ---------------------------------------------------------------- pipeline

    def prepare(self, units: tuple[SourceUnit, ...], ctx: TransformContext) -> None:
        self._plans.clear()
        self._class_renames.clear()
        self._cache.clear()
        for unit in units:
            parsed = self._parse_unit(unit)
            self._cache[unit.relative_path] = parsed
        if self._classes != "none":
            class_files = tuple(
                class_file
                for parsed in self._cache.values()
                for class_file in self._class_files(parsed)
            )
            self._class_renames = plan_class_names(
                class_files,
                mapping=ctx.mapping,
                language=self.language,
                preserve=self._preserve,
                mode=self._classes,
            )
        for parsed in self._cache.values():
            for class_file in self._class_files(parsed):
                if self._members == "none":
                    continue
                plan = plan_class(
                    class_file,
                    mapping=ctx.mapping,
                    language=self.language,
                    preserve=self._preserve,
                )
                existing = self._plans.setdefault(class_file.name, ClassPlan())
                existing.field_renames.update(plan.field_renames)
                existing.method_renames.update(plan.method_renames)

    def parse(self, unit: SourceUnit, ctx: TransformContext) -> _ClassUnit | _JarUnit:
        cached = self._cache.get(unit.relative_path)
        if cached is not None:
            return cached
        parsed = self._parse_unit(unit)
        if self._members != "none":
            for class_file in self._class_files(parsed):
                if class_file.name not in self._plans:
                    self._plans[class_file.name] = plan_class(
                        class_file,
                        mapping=ctx.mapping,
                        language=self.language,
                        preserve=self._preserve,
                    )
        self._cache[unit.relative_path] = parsed
        return parsed

    def transform(
        self, tree: _ClassUnit | _JarUnit, unit: SourceUnit, ctx: TransformContext
    ) -> _ClassUnit | _JarUnit:
        if isinstance(tree, _JarUnit):
            for entry in tree.entries:
                if entry.class_file is not None:
                    original_name = entry.class_file.name
                    tree.renamed += self._apply(entry.class_file, ctx.mapping)
                    new_name = self._class_renames.get(original_name)
                    if new_name is not None:
                        entry.info.filename = new_name + ".class"
        else:
            tree.original_name = tree.class_file.name
            tree.renamed = self._apply(tree.class_file, ctx.mapping)
        if isinstance(tree, _JarUnit):
            classes = sum(1 for entry in tree.entries if entry.class_file is not None)
            tree.preview = (
                f"Java jar: {classes} class(es), {tree.renamed} name(s) renamed"
            )
        else:
            tree.preview = (
                f"Java class {tree.class_file.name}: "
                f"{tree.renamed} name(s) renamed"
            )
        return tree

    def emit(
        self, tree: _ClassUnit | _JarUnit, unit: SourceUnit, ctx: TransformContext
    ) -> EmittedUnit:
        if isinstance(tree, _JarUnit):
            data = write_jar(tree.entries)
            relative_path = None
        else:
            data = tree.class_file.to_bytes()
            relative_path = None
            new_name = self._class_renames.get(
                tree.original_name or tree.class_file.name
            )
            if new_name is not None:
                relative_path = new_name + ".class"
        return EmittedUnit(
            data=data,
            preview=tree.preview,
            encoding="binary",
            relative_path=relative_path,
        )

    def validate(
        self, emitted: EmittedUnit, unit: SourceUnit, ctx: TransformContext
    ) -> None:
        if emitted.data is None:
            raise ValidationError("the Java plugin produced no bytes")
        try:
            if unit.path.suffix.lower() == ".jar":
                entries = read_jar(emitted.data)
                if not any(entry.class_file is not None for entry in entries):
                    raise ValidationError("the generated jar contains no classes")
            else:
                ClassFile.parse(emitted.data)
        except ParseError as exc:
            raise ValidationError(f"generated class file is invalid: {exc}") from exc

    # ---------------------------------------------------------------- helpers

    def _parse_unit(self, unit: SourceUnit) -> _ClassUnit | _JarUnit:
        suffix = unit.path.suffix.lower()
        if suffix == ".jar":
            return _JarUnit(relative_path=unit.relative_path, entries=read_jar(unit.raw))
        if suffix != ".class":
            raise ParseError(f"Java plugin cannot read {unit.relative_path!r}")
        try:
            class_file = ClassFile.parse(unit.raw)
        except ParseError as exc:
            raise ParseError(f"{unit.relative_path}: {exc}") from exc
        return _ClassUnit(relative_path=unit.relative_path, class_file=class_file)

    @staticmethod
    def _class_files(tree: _ClassUnit | _JarUnit) -> tuple[ClassFile, ...]:
        if isinstance(tree, _JarUnit):
            return tuple(
                entry.class_file
                for entry in tree.entries
                if entry.class_file is not None
            )
        return (tree.class_file,)

    def _apply(self, class_file: ClassFile, mapping) -> int:
        original_name = class_file.name
        plan = self._plans.get(original_name, ClassPlan())
        renamed = 0
        if self._locals:
            reserved = class_file.member_names()
            reserved.update(self._preserve)
            renamed += class_file.rename_debug_names(
                language=self.language,
                mapping=mapping,
                reserved=reserved,
            )
        renamed += class_file.rename_declarations(plan)
        renamed += class_file.rename_references(self._plans)
        renamed += class_file.rename_enclosing_method(self._plans)
        if self._class_renames:
            renamed += class_file.rename_class_names(self._class_renames)
            renamed += class_file.rewrite_descriptors(self._class_renames)
            renamed += class_file.rewrite_inner_class_names(self._class_renames)
        return renamed
