"""Dead-code injection guarded by an always-true opaque predicate."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import ConfigError
from .util import collect_identifiers, has_dynamic_name_access, is_docstring_statement

_KNOWN_KEYS = {"probability"}


@dataclass(frozen=True, slots=True)
class OpaqueOptions:
    probability: float = 0.35

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "OpaqueOptions":
        unknown = set(raw) - _KNOWN_KEYS
        if unknown:
            raise ConfigError(
                f"[python.opaque] unknown option(s): {', '.join(sorted(unknown))}"
            )
        value = raw.get("probability", 0.35)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ConfigError("python.opaque.probability must be a number")
        probability = float(value)
        if not 0.0 <= probability <= 1.0:
            raise ConfigError("python.opaque.probability must be between 0 and 1")
        return cls(probability=probability)


def inject_opaque(
    tree: ast.Module, ctx: TransformContext, options: OpaqueOptions
) -> ast.Module:
    if options.probability <= 0:
        return tree
    if has_dynamic_name_access(tree):
        ctx.warn("opaque predicates skipped: module uses dynamic name access")
        return tree

    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    if not functions:
        return tree

    rng = ctx.rng("opaque")
    selected = [node for node in functions if rng.random() < options.probability]
    if not selected:
        return tree

    reserved = collect_identifiers(tree)
    seed_name = ctx.unique_name("opaque_seed", reserved=reserved)
    dead_name = ctx.unique_name("dead_value", reserved=reserved | {seed_name})
    seed_value = rng.getrandbits(63)

    for function in selected:
        dead = ast.Assign(
            targets=[ast.Name(id=dead_name, ctx=ast.Store())],
            value=ast.BinOp(
                left=ast.BinOp(
                    left=ast.Constant(value=seed_value),
                    op=ast.Mult(),
                    right=ast.Constant(value=0x9E3779B1),
                ),
                op=ast.Add(),
                right=ast.Constant(value=rng.getrandbits(31)),
            ),
        )
        predicate = ast.Compare(
            left=ast.BinOp(
                left=ast.BinOp(
                    left=ast.Name(id=seed_name, ctx=ast.Load()),
                    op=ast.Mult(),
                    right=ast.BinOp(
                        left=ast.Name(id=seed_name, ctx=ast.Load()),
                        op=ast.Add(),
                        right=ast.Constant(value=1),
                    ),
                ),
                op=ast.Mod(),
                right=ast.Constant(value=2),
            ),
            ops=[ast.Eq()],
            comparators=[ast.Constant(value=0)],
        )
        guard = ast.If(test=predicate, body=[ast.Pass()], orelse=[dead])
        index = 1 if function.body and is_docstring_statement(function.body[0]) else 0
        function.body.insert(index, guard)

    global_seed = ast.Assign(
        targets=[ast.Name(id=seed_name, ctx=ast.Store())],
        value=ast.Constant(value=seed_value),
    )
    index = 0
    if tree.body and is_docstring_statement(tree.body[0]):
        index = 1
    while index < len(tree.body):
        statement = tree.body[index]
        if isinstance(statement, ast.ImportFrom) and statement.module == "__future__":
            index += 1
        else:
            break
    tree.body.insert(index, global_seed)
    ast.fix_missing_locations(tree)
    return tree
