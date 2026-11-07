"""Whole-package planning for Python module-level renaming.

The per-file renamer cannot see imports in other files.  This module builds a
small package index before the pipeline starts, pre-allocates names for every
renameable module symbol in the shared mapping, and rewrites every import that
refers to one of those symbols.

The strategy is deliberately conservative:

* only exact, resolvable module names are rewritten;
* ``from x import *`` disables renaming of ``x``'s module symbols;
* modules that use ``eval``/``exec``/``globals``/``locals``/``vars`` are left
  untouched;
* imports are rewritten as ``from mod import _new as old`` so the local binding
  keeps its original name and no downstream reference has to change;
* module attribute accesses such as ``mod.func`` are rewritten only when the
  receiver is a known module import.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from ...core.context import TransformContext
from ...core.errors import ParseError
from ...core.types import SourceUnit
from .analysis import ScopeBuilder
from .renamer import RenameOptions, may_rename
from .util import (
    collect_identifiers,
    decode_source,
    has_dynamic_name_access,
    read_dunder_all,
)


@dataclass(slots=True)
class PackagePlan:
    module_by_path: dict[str, str] = field(default_factory=dict)
    path_by_module: dict[str, str] = field(default_factory=dict)
    module_names: dict[str, dict[str, str]] = field(default_factory=dict)
    trees: dict[str, ast.Module] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    encodings: dict[str, str] = field(default_factory=dict)
    is_package: dict[str, bool] = field(default_factory=dict)
    skipped_modules: set[str] = field(default_factory=set)

    def names_for(self, relative_path: str) -> dict[str, str]:
        return self.module_names.get(relative_path, {})


def build_package_plan(
    units: tuple[SourceUnit, ...],
    ctx: TransformContext,
    options: RenameOptions,
) -> PackagePlan | None:
    """Return a package plan, or ``None`` when no cross-file work is possible."""

    if not options.module_symbols:
        return None
    root = ctx.config.input
    if not root.is_dir() or not units:
        return None

    root_package = root.name if (root / "__init__.py").is_file() else None
    plan = PackagePlan()

    for unit in units:
        module = _module_name(unit.relative_path, root_package)
        if module is None:
            continue
        plan.module_by_path[unit.relative_path] = module
        plan.path_by_module[module] = unit.relative_path
        plan.is_package[unit.relative_path] = PurePosixPath(
            unit.relative_path
        ).name == "__init__.py"

    if not plan.module_by_path:
        return None

    for unit in units:
        relative = unit.relative_path
        if relative not in plan.module_by_path:
            continue
        try:
            source, encoding = decode_source(unit.raw, unit.path)
            tree = ast.parse(source, filename=str(unit.path), mode="exec")
        except (SyntaxError, ValueError) as exc:
            detail = getattr(exc, "msg", str(exc))
            line = getattr(exc, "lineno", None)
            where = f"line {line}: " if line else ""
            raise ParseError(f"{relative}: {where}{detail}") from exc
        plan.trees[relative] = tree
        plan.sources[relative] = source
        plan.encodings[relative] = encoding

    # A star import exposes whatever names the target module defines; renaming
    # those names would silently break the importer.
    for relative, tree in plan.trees.items():
        module = plan.module_by_path[relative]
        package = plan.is_package[relative]
        for target in _star_import_targets(
            tree, module, package, plan.path_by_module
        ):
            plan.skipped_modules.add(target)

    for relative, tree in plan.trees.items():
        module = plan.module_by_path[relative]
        if has_dynamic_name_access(tree):
            plan.skipped_modules.add(module)
        if module in plan.skipped_modules:
            plan.module_names[relative] = {}
            continue

        builder = ScopeBuilder(tree)
        exported = read_dunder_all(tree)
        reserved = collect_identifiers(tree) | exported
        names: dict[str, str] = {}
        for binding in builder.root.bindings.values():
            if not may_rename(binding, options, exported):
                continue
            names[binding.original] = ctx.mapping.mangle(
                language=ctx.language,
                namespace=f"{relative}:module",
                original=binding.original,
                kind=binding.kind,
                reserved=reserved,
            )
        plan.module_names[relative] = names

    for relative, tree in plan.trees.items():
        module = plan.module_by_path[relative]
        package = plan.is_package[relative]
        _rewrite_imports(tree, module, package, plan)

    return plan


def _module_name(relative_path: str, root_package: str | None) -> str | None:
    pure = PurePosixPath(relative_path)
    if pure.suffix != ".py":
        return None
    parts = list(pure.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if root_package:
        parts.insert(0, root_package)
    return ".".join(parts)


def _package_parts(module: str, is_package: bool) -> list[str]:
    parts = module.split(".") if module else []
    return parts if is_package else parts[:-1]


def _resolve_import_from(
    module: str, is_package: bool, node: ast.ImportFrom
) -> str | None:
    if not node.level:
        return node.module or None

    package = _package_parts(module, is_package)
    drop = node.level - 1
    if drop > len(package):
        return None
    base = package[: len(package) - drop] if drop else package
    if node.module:
        base = [*base, *node.module.split(".")]
    return ".".join(base) if base else None


def _star_import_targets(
    tree: ast.Module,
    module: str,
    is_package: bool,
    path_by_module: dict[str, str],
) -> set[str]:
    targets: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if not any(alias.name == "*" for alias in node.names):
            continue
        target = _resolve_import_from(module, is_package, node)
        if target and target in path_by_module:
            targets.add(target)
    return targets


@dataclass(slots=True)
class _Aliases:
    module_alias: dict[str, str] = field(default_factory=dict)
    dotted_imports: set[str] = field(default_factory=set)


def _collect_aliases(
    tree: ast.Module,
    module: str,
    is_package: bool,
    plan: PackagePlan,
) -> _Aliases:
    aliases = _Aliases()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases.dotted_imports.add(alias.name)
                if alias.asname:
                    aliases.module_alias[alias.asname] = alias.name
                else:
                    root = alias.name.split(".", 1)[0]
                    if root in plan.path_by_module:
                        aliases.module_alias[root] = root
        elif isinstance(node, ast.ImportFrom):
            target = _resolve_import_from(module, is_package, node)
            if not target or target not in plan.path_by_module:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                candidate = f"{target}.{alias.name}" if target else alias.name
                if candidate in plan.path_by_module:
                    aliases.module_alias[alias.asname or alias.name] = candidate
                elif not node.module:
                    # ``from . import submodule``: target is the package and
                    # the imported name is a submodule if it exists.
                    continue
    return aliases


def _rewrite_imports(
    tree: ast.Module,
    module: str,
    is_package: bool,
    plan: PackagePlan,
) -> None:
    aliases = _collect_aliases(tree, module, is_package, plan)

    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        target = _resolve_import_from(module, is_package, node)
        if not target:
            continue
        target_path = plan.path_by_module.get(target)
        if target_path is None:
            continue
        names = plan.names_for(target_path)
        for alias in node.names:
            if alias.name == "*" or alias.name not in names:
                continue
            # ``from pkg import mod`` may mean the submodule, not a package
            # attribute.  Never touch that ambiguous form.
            if f"{target}.{alias.name}" in plan.path_by_module:
                continue
            local = alias.asname or alias.name
            alias.name = names[alias.name]
            alias.asname = local

    _AttributeRewriter(aliases, plan).visit(tree)


class _AttributeRewriter(ast.NodeTransformer):
    def __init__(self, aliases: _Aliases, plan: PackagePlan) -> None:
        self.aliases = aliases
        self.plan = plan

    def visit_Attribute(self, node: ast.Attribute) -> ast.Attribute:
        self.generic_visit(node)
        parts = _attribute_parts(node)
        if parts is None or len(parts) < 2:
            return node
        if ".".join(parts) in self.plan.path_by_module:
            # The whole chain is a module path (``pkg.mod``); its parent will
            # handle the symbol access in ``pkg.mod.func``.
            return node
        target = self._target_module(parts)
        if target is None:
            return node
        target_path = self.plan.path_by_module.get(target)
        if target_path is None:
            return node
        names = self.plan.names_for(target_path)
        symbol = parts[-1]
        if symbol in names:
            node.attr = names[symbol]
        return node

    def _target_module(self, parts: list[str]) -> str | None:
        if len(parts) == 2:
            alias = self.aliases.module_alias.get(parts[0])
            if alias is not None:
                return alias
        candidate = ".".join(parts[:-1])
        if candidate in self.aliases.dotted_imports:
            return candidate
        return None


def _attribute_parts(node: ast.Attribute) -> list[str] | None:
    parts: list[str] = [node.attr]
    value: ast.expr = node.value
    while isinstance(value, ast.Attribute):
        parts.append(value.attr)
        value = value.value
    if not isinstance(value, ast.Name):
        return None
    parts.append(value.id)
    parts.reverse()
    return parts
