"""Conservative control-flow flattening for straight-line Python functions.

Only functions whose bodies consist of simple statements are transformed.  A
state machine is emitted whose dispatch chain is executed exactly once in the
original order.  Functions containing loops, ``try``, ``with``, ``yield`` or
nested definitions are left untouched, because flattening them correctly
requires a real CFG and exception-region analysis.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import ConfigError
from .util import collect_identifiers, has_dynamic_name_access, is_docstring_statement

_KNOWN_KEYS = {"min_statements"}

_SIMPLE_STATEMENTS = (
    ast.Assign,
    ast.AugAssign,
    ast.AnnAssign,
    ast.Expr,
    ast.Return,
    ast.Pass,
    ast.Assert,
    ast.Delete,
    ast.Raise,
)


@dataclass(frozen=True, slots=True)
class FlattenOptions:
    min_statements: int = 3

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "FlattenOptions":
        unknown = set(raw) - _KNOWN_KEYS
        if unknown:
            raise ConfigError(
                f"[python.flatten] unknown option(s): {', '.join(sorted(unknown))}"
            )
        value = raw.get("min_statements", 3)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ConfigError("python.flatten.min_statements must be a positive integer")
        return cls(min_statements=value)


def flatten(tree: ast.Module, ctx: TransformContext, options: FlattenOptions) -> ast.Module:
    if has_dynamic_name_access(tree):
        ctx.warn("control-flow flattening skipped: module uses dynamic name access")
        return tree

    rng = ctx.rng("flatten")
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        if not _eligible(function, options):
            continue

        body = list(function.body)
        prefix: list[ast.stmt] = []
        if body and is_docstring_statement(body[0]):
            prefix.append(body.pop(0))
        if len(body) < options.min_statements:
            continue
        if any(
            isinstance(child, (ast.Yield, ast.YieldFrom, ast.Await))
            for statement in body
            for child in ast.walk(statement)
        ):
            continue

        reserved = collect_identifiers(tree)
        state_name = ctx.unique_name(
            f"flatten_state_{function.name}_{function.lineno}",
            reserved=reserved,
        )
        states = rng.sample(range(1, 2**31), len(body))
        chain: list[ast.stmt] = [ast.Break()]
        for index in range(len(body) - 1, -1, -1):
            block: list[ast.stmt] = [body[index]]
            if index + 1 < len(body):
                block.append(
                    ast.Assign(
                        targets=[ast.Name(id=state_name, ctx=ast.Store())],
                        value=ast.Constant(value=states[index + 1]),
                    )
                )
            else:
                # Leave the state machine after the last block.  Without this
                # break the last state would match again on the next iteration.
                block.append(ast.Break())
            test = ast.Compare(
                left=ast.Name(id=state_name, ctx=ast.Load()),
                ops=[ast.Eq()],
                comparators=[ast.Constant(value=states[index])],
            )
            chain = [ast.If(test=test, body=block, orelse=chain)]

        init = ast.Assign(
            targets=[ast.Name(id=state_name, ctx=ast.Store())],
            value=ast.Constant(value=states[0]),
        )
        loop = ast.While(test=ast.Constant(value=True), body=chain, orelse=[])
        function.body = prefix + [init, loop]

    ast.fix_missing_locations(tree)
    return tree


def _eligible(function: ast.FunctionDef, options: FlattenOptions) -> bool:
    if isinstance(function, ast.AsyncFunctionDef):
        return False
    body = list(function.body)
    if body and is_docstring_statement(body[0]):
        body.pop(0)
    if len(body) < options.min_statements:
        return False
    return all(isinstance(statement, _SIMPLE_STATEMENTS) for statement in body)
