"""Scope-aware identifier renaming for Python."""

from __future__ import annotations

import ast
import fnmatch
from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import ConfigError
from .analysis import Binding, Scope, ScopeBuilder, iter_scopes
from .util import collect_identifiers, has_dynamic_name_access, read_dunder_all

_KNOWN_KEYS = {
    "locals",
    "module_symbols",
    "module_variables",
    "preserve",
    "preserve_patterns",
    "skip_dynamic_modules",
}


@dataclass(frozen=True, slots=True)
class RenameOptions:
    locals: bool = True
    module_symbols: bool = False
    module_variables: bool = False
    preserve: tuple[str, ...] = ("self", "cls", "main")
    preserve_patterns: tuple[str, ...] = ("__*__",)
    skip_dynamic_modules: bool = True

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "RenameOptions":
        unknown = set(raw) - _KNOWN_KEYS
        if unknown:
            raise ConfigError(
                f"[python.rename] unknown option(s): {', '.join(sorted(unknown))}"
            )
        return cls(
            locals=_bool(raw.get("locals", True), "python.rename.locals"),
            module_symbols=_bool(
                raw.get("module_symbols", False), "python.rename.module_symbols"
            ),
            module_variables=_bool(
                raw.get("module_variables", False),
                "python.rename.module_variables",
            ),
            preserve=_str_tuple(
                raw.get("preserve", ("self", "cls", "main")),
                "python.rename.preserve",
            ),
            preserve_patterns=_str_tuple(
                raw.get("preserve_patterns", ("__*__",)),
                "python.rename.preserve_patterns",
            ),
            skip_dynamic_modules=_bool(
                raw.get("skip_dynamic_modules", True),
                "python.rename.skip_dynamic_modules",
            ),
        )


def rename(
    tree: ast.Module,
    ctx: TransformContext,
    options: RenameOptions,
    *,
    module_names: Mapping[str, str] | None = None,
) -> ast.Module:
    if options.skip_dynamic_modules and has_dynamic_name_access(tree):
        ctx.warn(
            "identifier renaming skipped: module uses eval/exec/globals/locals/vars"
        )
        return tree

    builder = ScopeBuilder(tree)
    root = builder.root
    scopes = builder.scopes
    exported = read_dunder_all(tree)
    reserved = collect_identifiers(tree) | exported

    for scope in iter_scopes(root, scopes):
        for binding in scope.bindings.values():
            if scope.kind == "module" and module_names is not None:
                if binding.original in module_names:
                    binding.new_name = module_names[binding.original]
                continue
            if may_rename(binding, options, exported):
                binding.new_name = ctx.mangle(
                    namespace=scope.id,
                    original=binding.original,
                    kind=binding.kind,
                    reserved=reserved,
                )

    transformer = _Renamer(scopes=scopes, root=root)
    transformed = transformer.visit(tree)
    ast.fix_missing_locations(transformed)
    return transformed


def may_rename(binding: Binding, options: RenameOptions, exported: set[str]) -> bool:
    name = binding.original
    scope = binding.scope

    if name in exported:
        return False
    if name in scope.globals or name in scope.nonlocals:
        return False
    if name in options.preserve:
        return False
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in options.preserve_patterns):
        return False
    if name in {"self", "cls"}:
        return False

    if scope.kind == "module":
        if binding.kind in {"function", "class"}:
            return options.module_symbols
        if binding.kind == "module_variable":
            return options.module_variables
        return False
    if scope.kind in {"function", "lambda"}:
        return options.locals and binding.kind in {
            "param",
            "local",
            "nested_definition",
        }
    # Class attributes, comprehension targets, imports and type parameters are
    # intentionally stable: renaming them without whole-program attribute
    # analysis would break public APIs and reflection.
    return False


class _Renamer(ast.NodeTransformer):
    def __init__(self, scopes: dict[int, Scope], root: Scope) -> None:
        self.scopes = scopes
        self.root = root
        self.scope = root
        self._protected_names: list[set[str]] = []

    # ------------------------------------------------------------------ module

    def visit_Module(self, node: ast.Module) -> ast.Module:
        self.scope = self.root
        node.body = [self.visit(stmt) for stmt in node.body]
        return node

    # ------------------------------------------------------------- definitions

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        self._rename_definition_name(node)
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._visit_signature(node.args, node.returns, getattr(node, "type_params", ()))

        scope = self.scopes[id(node)]
        old = self.scope
        self.scope = scope
        try:
            self._rename_arguments(node.args)
            node.body = [self.visit(stmt) for stmt in node.body]
        finally:
            self.scope = old
        return node
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        return self.visit_FunctionDef(node)  # type: ignore[return-value]

    def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)

        scope = self.scopes[id(node)]
        old = self.scope
        self.scope = scope
        try:
            self._rename_arguments(node.args)
            node.body = self.visit(node.body)
        finally:
            self.scope = old
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        self._rename_definition_name(node)
        for decorator in node.decorator_list:
            self.visit(decorator)
        type_params = getattr(node, "type_params", ())
        type_names = _type_param_names(type_params)
        self._protect(
            type_names, lambda: [self.visit(base) for base in node.bases]
        )
        self._protect(
            type_names,
            lambda: [self.visit(keyword.value) for keyword in node.keywords],
        )
        self._protect(type_names, lambda: self._visit_type_params(type_params))

        scope = self.scopes[id(node)]
        old = self.scope
        self.scope = scope
        try:
            node.body = [self.visit(stmt) for stmt in node.body]
        finally:
            self.scope = old
        return node

    def visit_TypeAlias(self, node) -> ast.AST:
        # PEP 695 aliases have their own type-parameter scope.  The alias name
        # is a normal binding; the type expression is only visited with its
        # type parameters protected.
        node.name = self.visit(node.name)
        type_params = getattr(node, "type_params", ())
        names = _type_param_names(type_params)
        self._protect(names, lambda: self.visit(node.value))
        self._protect(names, lambda: self._visit_type_params(type_params))
        return node

    def _rename_definition_name(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        binding = self.scope.resolve(node.name)
        if binding is not None and binding.new_name:
            node.name = binding.new_name

    def _visit_signature(
        self, args: ast.arguments, returns: ast.expr | None, type_params
    ) -> None:
        for default in args.defaults:
            self.visit(default)
        for default in args.kw_defaults:
            if default is not None:
                self.visit(default)

        names = _type_param_names(type_params)

        def visit_annotations() -> None:
            for arg in _all_args(args):
                if arg.annotation is not None:
                    self.visit(arg.annotation)
            if returns is not None:
                self.visit(returns)

        self._protect(names, visit_annotations)
        self._protect(names, lambda: self._visit_type_params(type_params))

    def _visit_type_params(self, type_params) -> None:
        for param in type_params:
            bound = getattr(param, "bound", None)
            if bound is not None:
                self.visit(bound)
            default = getattr(param, "default_value", None)
            if default is not None:
                self.visit(default)

    def _protect(self, names: set[str], callback) -> None:
        if not names:
            callback()
            return
        self._protected_names.append(names)
        try:
            callback()
        finally:
            self._protected_names.pop()

    def _rename_arguments(self, args: ast.arguments) -> None:
        for arg in _all_args(args):
            binding = self.scope.bindings.get(arg.arg)
            if binding is not None and binding.new_name:
                arg.arg = binding.new_name

    # ------------------------------------------------------------- expressions

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if any(node.id in names for names in self._protected_names):
            return node
        binding = self.scope.resolve(node.id)
        if binding is not None and binding.new_name:
            node.id = binding.new_name
        return node

    # -------------------------------------------------------------- statements

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.ExceptHandler:
        if node.type is not None:
            node.type = self.visit(node.type)
        if node.name:
            binding = self.scope.resolve(node.name)
            if binding is not None and binding.new_name:
                node.name = binding.new_name
        node.body = [self.visit(stmt) for stmt in node.body]
        return node

    def visit_Global(self, node: ast.Global) -> ast.Global:
        node.names = [self._rename_global(name) for name in node.names]
        return node

    def visit_Nonlocal(self, node: ast.Nonlocal) -> ast.Nonlocal:
        node.names = [self._rename_nonlocal(name) for name in node.names]
        return node

    def _rename_global(self, name: str) -> str:
        binding = self.root.bindings.get(name)
        return binding.new_name if binding and binding.new_name else name

    def _rename_nonlocal(self, name: str) -> str:
        binding = self.scope.resolve(name)
        return binding.new_name if binding and binding.new_name else name

    def visit_Import(self, node: ast.Import) -> ast.Import:
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.ImportFrom:
        return node

    # ------------------------------------------------------------- comprehensions

    def visit_ListComp(self, node: ast.ListComp) -> ast.ListComp:
        return self._visit_comprehension(node, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> ast.SetComp:
        return self._visit_comprehension(node, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.GeneratorExp:
        return self._visit_comprehension(node, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> ast.DictComp:
        return self._visit_comprehension(node, [node.key, node.value])

    def _visit_comprehension(self, node, values: list[ast.expr]):
        generators = node.generators
        # The first iterable belongs to the enclosing scope.
        generators[0].iter = self.visit(generators[0].iter)

        scope = self.scopes[id(node)]
        old = self.scope
        self.scope = scope
        try:
            for index, generator in enumerate(generators):
                if index:
                    generator.iter = self.visit(generator.iter)
                generator.target = self.visit(generator.target)
                generator.ifs = [self.visit(condition) for condition in generator.ifs]
            if isinstance(node, ast.DictComp):
                node.key = self.visit(values[0])
                node.value = self.visit(values[1])
            else:
                node.elt = self.visit(values[0])
        finally:
            self.scope = old
        return node

    # ------------------------------------------------------------ match patterns

    def visit_MatchAs(self, node: ast.MatchAs) -> ast.MatchAs:
        if node.pattern is not None:
            node.pattern = self.visit(node.pattern)
        if node.name:
            binding = self.scope.resolve(node.name)
            if binding is not None and binding.new_name:
                node.name = binding.new_name
        return node

    def visit_MatchStar(self, node: ast.MatchStar) -> ast.MatchStar:
        if node.name:
            binding = self.scope.resolve(node.name)
            if binding is not None and binding.new_name:
                node.name = binding.new_name
        return node

    def visit_MatchMapping(self, node: ast.MatchMapping) -> ast.MatchMapping:
        node.keys = [self.visit(key) for key in node.keys]
        node.patterns = [self.visit(pattern) for pattern in node.patterns]
        if node.rest:
            binding = self.scope.resolve(node.rest)
            if binding is not None and binding.new_name:
                node.rest = binding.new_name
        return node


def _all_args(args: ast.arguments):
    values = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if args.vararg is not None:
        values.append(args.vararg)
    if args.kwarg is not None:
        values.append(args.kwarg)
    return values


def _type_param_names(type_params) -> set[str]:
    return {
        name
        for param in type_params
        if (name := getattr(param, "name", None))
    }


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{label} must be a boolean")
    return value


def _str_tuple(value: Any, label: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(item, str) for item in value
    ):
        raise ConfigError(f"{label} must be a list of strings")
    return tuple(value)
