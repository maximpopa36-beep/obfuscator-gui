"""A conservative lexical-scope analysis for Python's AST.

This is not meant to re-implement CPython's compiler.  It builds just enough
scope information to answer two questions safely:

* which binding does a ``Name`` refer to?
* may that binding be renamed without changing the public surface?

The implementation deliberately skips constructs it cannot prove safe:
class attributes, imported names, comprehension targets, ``global`` names and
``nonlocal`` declarations are preserved.  A module that uses dynamic namespace
access (``globals()``, ``locals()``, ``eval``...) is left untouched by default.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field


@dataclass(slots=True)
class Binding:
    original: str
    scope: "Scope"
    kind: str
    renameable: bool = False
    new_name: str | None = None


@dataclass(slots=True)
class Scope:
    id: str
    kind: str
    parent: "Scope | None"
    node: ast.AST | None = None
    bindings: dict[str, Binding] = field(default_factory=dict)
    globals: set[str] = field(default_factory=set)
    nonlocals: set[str] = field(default_factory=set)
    module: "Scope | None" = None

    def declare(self, name: str | None, kind: str) -> Binding | None:
        if not name or name == "*":
            return None
        existing = self.bindings.get(name)
        if existing is not None:
            return existing
        binding = Binding(original=name, scope=self, kind=kind)
        self.bindings[name] = binding
        return binding

    def resolve(self, name: str) -> Binding | None:
        """Resolve a name using Python's lexical rules (with class skipping)."""

        scope: Scope | None = self
        while scope is not None:
            if name in scope.globals:
                module = scope.module
                return module.bindings.get(name) if module is not None else None
            if name in scope.nonlocals:
                return _find_nonlocal(scope, name)
            binding = scope.bindings.get(name)
            if binding is not None:
                return binding

            parent = scope.parent
            if scope.kind in {"function", "lambda", "comprehension"}:
                # Class namespaces are not visible from functions/methods or
                # from comprehensions defined in the class body.
                while parent is not None and parent.kind == "class":
                    parent = parent.parent
            scope = parent
        return None


def _find_nonlocal(scope: Scope, name: str) -> Binding | None:
    parent = scope.parent
    while parent is not None:
        if parent.kind in {"function", "lambda"}:
            binding = parent.bindings.get(name)
            if binding is not None:
                return binding
        parent = parent.parent
    return None


class ScopeBuilder(ast.NodeVisitor):
    def __init__(self, module: ast.Module) -> None:
        root = Scope(id="module", kind="module", parent=None, node=module)
        root.module = root
        self.root = root
        self.scope = root
        self.scopes: dict[int, Scope] = {id(module): root}
        self._counters: dict[int, dict[str, int]] = {}
        self.visit(module)

    # ----------------------------------------------------------- scope helpers

    def _new_scope(self, kind: str, name: str, node: ast.AST) -> Scope:
        parent = self.scope
        counters = self._counters.setdefault(id(parent), {})
        key = f"{kind}:{name}"
        index = counters.get(key, 0)
        counters[key] = index + 1
        scope = Scope(
            id=f"{parent.id}/{key}[{index}]",
            kind=kind,
            parent=parent,
            node=node,
            module=self.root,
        )
        self.scopes[id(node)] = scope
        return scope

    def _with_scope(self, scope: Scope, visit) -> None:
        old = self.scope
        self.scope = scope
        try:
            visit()
        finally:
            self.scope = old

    # ------------------------------------------------------------- definitions

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._declare_definition(node.name, "function")
        self._visit_signature(node.args, node.returns, getattr(node, "type_params", ()))
        scope = self._new_scope("function", node.name, node)
        self._declare_arguments(scope, node.args)
        self._declare_type_params(scope, getattr(node, "type_params", ()))
        self._with_scope(scope, lambda: [self.visit(stmt) for stmt in node.body])

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)  # type: ignore[arg-type]

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._visit_lambda_signature(node.args)
        scope = self._new_scope("lambda", "lambda", node)
        self._declare_arguments(scope, node.args)
        self._with_scope(scope, lambda: self.visit(node.body))

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._declare_definition(node.name, "class")
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        self._visit_type_params(getattr(node, "type_params", ()))
        scope = self._new_scope("class", node.name, node)
        self._declare_type_params(scope, getattr(node, "type_params", ()))
        self._with_scope(scope, lambda: [self.visit(stmt) for stmt in node.body])

    def _declare_definition(self, name: str, kind: str) -> None:
        if self.scope.kind == "module":
            self.scope.declare(name, kind)
        elif self.scope.kind in {"function", "lambda"}:
            self.scope.declare(name, "nested_definition")
        elif self.scope.kind == "class":
            # Attributes form an API surface and are not renamed by this
            # conservative first implementation.
            self.scope.declare(name, "class_member")
        else:
            self.scope.declare(name, "local")

    def _visit_signature(
        self, args: ast.arguments, returns: ast.expr | None, type_params
    ) -> None:
        for default in args.defaults:
            self.visit(default)
        for default in args.kw_defaults:
            if default is not None:
                self.visit(default)
        for arg in _all_args(args):
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if returns is not None:
            self.visit(returns)
        self._visit_type_params(type_params)

    def _visit_lambda_signature(self, args: ast.arguments) -> None:
        for default in args.defaults:
            self.visit(default)
        for default in args.kw_defaults:
            if default is not None:
                self.visit(default)

    def _visit_type_params(self, type_params) -> None:
        for param in type_params:
            bound = getattr(param, "bound", None)
            if bound is not None:
                self.visit(bound)
            default = getattr(param, "default_value", None)
            if default is not None:
                self.visit(default)

    def _declare_arguments(self, scope: Scope, args: ast.arguments) -> None:
        for arg in _all_args(args):
            scope.declare(arg.arg, "param")

    def _declare_type_params(self, scope: Scope, type_params) -> None:
        for param in type_params:
            scope.declare(getattr(param, "name", None), "type_param")

    # --------------------------------------------------------------- statements

    def visit_Global(self, node: ast.Global) -> None:
        self.scope.globals.update(node.names)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.scope.nonlocals.update(node.names)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.asname:
                self.scope.declare(alias.asname, "import")
            else:
                self.scope.declare(alias.name.split(".", 1)[0], "import")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                continue
            self.scope.declare(alias.asname or alias.name, "import")

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is not None:
            self.visit(node.type)
        self.scope.declare(node.name, "local")
        for stmt in node.body:
            self.visit(stmt)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        # Assignment expressions inside a comprehension bind in the nearest
        # enclosing non-comprehension scope (PEP 572).
        target_scope = self.scope
        while target_scope.kind == "comprehension" and target_scope.parent:
            target_scope = target_scope.parent
        if isinstance(node.target, ast.Name):
            target_scope.declare(node.target.id, "local")
        self.visit(node.value)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            # ``del x`` makes x local in a function just like an assignment.
            self.scope.declare(node.id, _local_kind(self.scope))

    # ------------------------------------------------------------- comprehensions

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node, node.generators, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node, node.generators, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node, node.generators, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node, node.generators, [node.key, node.value])

    def _visit_comprehension(
        self, node: ast.AST, generators: list[ast.comprehension], values: list[ast.expr]
    ) -> None:
        # The first iterable is evaluated in the enclosing scope.
        self.visit(generators[0].iter)
        scope = self._new_scope("comprehension", type(node).__name__, node)
        self._with_scope(scope, lambda: self._visit_generators(generators, values))

    def _visit_generators(
        self, generators: list[ast.comprehension], values: list[ast.expr]
    ) -> None:
        for index, generator in enumerate(generators):
            if index:
                self.visit(generator.iter)
            self.visit(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        for value in values:
            self.visit(value)

    # ------------------------------------------------------------ match patterns

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.pattern is not None:
            self.visit(node.pattern)
        self.scope.declare(node.name, "local")

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        self.scope.declare(node.name, "local")

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        for key in node.keys:
            self.visit(key)
        for pattern in node.patterns:
            self.visit(pattern)
        self.scope.declare(node.rest, "local")


def _local_kind(scope: Scope) -> str:
    if scope.kind == "module":
        return "module_variable"
    if scope.kind == "class":
        return "class_member"
    if scope.kind == "comprehension":
        return "comprehension"
    return "local"


def _all_args(args: ast.arguments):
    values = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if args.vararg is not None:
        values.append(args.vararg)
    if args.kwarg is not None:
        values.append(args.kwarg)
    return values


def iter_scopes(root: Scope, scopes: dict[int, Scope]) -> list[Scope]:
    """Return every scope exactly once, in stable creation order."""

    unique = {id(scope): scope for scope in scopes.values()}
    unique[id(root)] = root
    return list(unique.values())
