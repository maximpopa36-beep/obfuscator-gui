"""Small AST helpers shared by the Python passes."""

from __future__ import annotations

import ast
import io
import tokenize
from pathlib import Path

_TYPE_PARAM_NODES = tuple(
    node_type
    for node_type in (
        getattr(ast, "TypeVar", None),
        getattr(ast, "ParamSpec", None),
        getattr(ast, "TypeVarTuple", None),
    )
    if isinstance(node_type, type)
)


def decode_source(raw: bytes, path: Path) -> tuple[str, str]:
    """Honour PEP 263 encoding cookies and a UTF-8 BOM."""

    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        return raw.decode(encoding), encoding
    except (SyntaxError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot decode {path}: {exc}") from exc


def collect_identifiers(tree: ast.AST) -> set[str]:
    """Collect every identifier that occurs in a compilation unit.

    Generated names must not collide with any of these, even in a different
    lexical scope, because Python's ``global``/``nonlocal`` and debugging
    tools can make same-named bindings observable.
    """

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.alias):
            names.add(alias.asname or alias.name)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif _TYPE_PARAM_NODES and isinstance(node, _TYPE_PARAM_NODES):
            name = getattr(node, "name", None)
            if name:
                names.add(name)
    return names


def read_dunder_all(tree: ast.Module) -> set[str]:
    exported: set[str] = set()

    class Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Lambda(self, node: ast.Lambda) -> None:
            return

        def visit_Assign(self, node: ast.Assign) -> None:
            self._record(node.targets, node.value)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if node.value is not None:
                self._record([node.target], node.value)

        def _record(self, targets: list[ast.expr], value: ast.expr) -> None:
            if not any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in targets
            ):
                return
            if isinstance(value, (ast.List, ast.Tuple)):
                for element in value.elts:
                    if isinstance(element, ast.Constant) and isinstance(
                        element.value, str
                    ):
                        exported.add(element.value)

    Visitor().visit(tree)
    return exported


def is_docstring_statement(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def has_dynamic_name_access(tree: ast.AST) -> bool:
    """Detect code whose semantics depend on runtime name lookup."""

    dynamic_calls = {"eval", "exec", "globals", "locals", "vars"}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in dynamic_calls
        ):
            return True
    return False
