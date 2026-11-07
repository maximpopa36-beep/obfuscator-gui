"""String-constant encryption with a per-module runtime decoder."""

from __future__ import annotations

import ast
import base64
import hashlib
import hmac
from dataclasses import dataclass
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import ConfigError
from .util import collect_identifiers, is_docstring_statement

_KNOWN_KEYS = {"min_length", "codec"}
_CODECS = {"hmac", "xor"}

# These names are part of a protocol, not payload data.  Encrypting their
# strings changes class layout, documentation, or typing metadata.
_PROTECTED_ASSIGNMENTS = {
    "__all__",
    "__slots__",
    "__match_args__",
    "__annotations__",
    "__doc__",
    "__module__",
    "__qualname__",
}

# Runtime type helpers whose first argument is a diagnostic/type string.
_TYPE_HELPERS = {"TypeVar", "ParamSpec", "TypeVarTuple", "NewType", "cast"}


@dataclass(frozen=True, slots=True)
class StringOptions:
    min_length: int = 1
    codec: str = "hmac"

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "StringOptions":
        unknown = set(raw) - _KNOWN_KEYS
        if unknown:
            raise ConfigError(
                f"[python.strings] unknown option(s): {', '.join(sorted(unknown))}"
            )
        value = raw.get("min_length", 1)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ConfigError("python.strings.min_length must be a non-negative integer")
        codec = raw.get("codec", "hmac")
        if not isinstance(codec, str) or codec not in _CODECS:
            raise ConfigError(
                "python.strings.codec must be one of: " + ", ".join(sorted(_CODECS))
            )
        return cls(min_length=value, codec=codec)


def encrypt_strings(
    tree: ast.Module, ctx: TransformContext, options: StringOptions
) -> ast.Module:
    protected = _protected_string_ids(tree)
    reserved = collect_identifiers(tree)
    decoder_name = ctx.unique_name("string_decoder", reserved=reserved)
    key_name = ctx.unique_name("string_key", reserved=reserved)
    transformer = _StringTransformer(
        protected, ctx, options, decoder_name, key_name
    )
    tree = transformer.visit(tree)
    if transformer.count == 0:
        return tree

    insertion: list[ast.stmt] = []
    if options.codec == "hmac":
        insertion.append(_make_key_assignment(key_name, transformer.key))
        decoder = _make_hmac_decoder(decoder_name, key_name)
    else:
        decoder = _make_xor_decoder(decoder_name)
    insertion.append(decoder)

    body = list(tree.body)
    index = _insertion_index(body)
    body[index:index] = insertion
    tree.body = body
    ast.fix_missing_locations(tree)
    return tree


def _protected_string_ids(tree: ast.Module) -> set[int]:
    protected: set[int] = set()

    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            body = getattr(node, "body", ())
            if body and is_docstring_statement(body[0]):
                protected.add(id(body[0].value))

        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        elif isinstance(node, ast.AugAssign):
            targets = [node.target]
            value = node.value
        if not value:
            continue
        protected_target = any(
            isinstance(target, ast.Name) and target.id in _PROTECTED_ASSIGNMENTS
            for target in targets
        )
        if protected_target:
            for child in ast.walk(value):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    protected.add(id(child))
    return protected


class _StringTransformer(ast.NodeTransformer):
    def __init__(
        self,
        protected: set[int],
        ctx: TransformContext,
        options: StringOptions,
        decoder_name: str,
        key_name: str,
    ) -> None:
        self.protected = protected
        self.ctx = ctx
        self.options = options
        self.decoder_name = decoder_name
        self.rng = ctx.rng("strings")
        self.key = self.rng.randbytes(32)
        self.key_name = key_name
        self.count = 0

    # ------------------------------------------------------------- expressions

    def visit_Constant(self, node: ast.Constant) -> ast.expr:
        if (
            isinstance(node.value, str)
            and id(node) not in self.protected
            and len(node.value) >= self.options.min_length
            and node.value
        ):
            payload = node.value.encode("utf-8", "surrogatepass")
            if self.options.codec == "hmac":
                nonce = self.rng.randbytes(8)
                ciphertext = _hmac_crypt(self.key, nonce, payload)
                extra = ast.Constant(nonce.hex())
            else:
                key = self.rng.randrange(1, 256)
                ciphertext = bytes(byte ^ key for byte in payload)
                extra = ast.Constant(key)
            encoded = base64.b64encode(ciphertext).decode("ascii")
            call = ast.Call(
                func=ast.Name(id=self.decoder_name, ctx=ast.Load()),
                args=[ast.Constant(encoded), extra],
                keywords=[],
            )
            self.count += 1
            return ast.copy_location(call, node)
        return node

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.JoinedStr:
        # f-strings mix literal and computed parts; leave them intact for now.
        return node

    def visit_Subscript(self, node: ast.Subscript) -> ast.Subscript:
        if isinstance(node.value, ast.Name) and node.value.id in {
            "Literal",
            "Annotated",
        }:
            node.value = self.visit(node.value)
            return node
        return self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> ast.Call:
        if isinstance(node.func, ast.Name) and node.func.id in _TYPE_HELPERS:
            node.func = self.visit(node.func)
            # The first argument is a type/diagnostic name, not payload.
            for arg in node.args[1:]:
                self.visit(arg)
            for keyword in node.keywords:
                self.visit(keyword.value)
            return node
        return self.generic_visit(node)

    # -------------------------------------------------------------- statements

    def visit_Assign(self, node: ast.Assign) -> ast.Assign:
        if any(
            isinstance(target, ast.Name) and target.id in _PROTECTED_ASSIGNMENTS
            for target in node.targets
        ):
            return node
        return self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AnnAssign:
        if isinstance(node.target, ast.Name) and node.target.id in _PROTECTED_ASSIGNMENTS:
            return node
        node.target = self.visit(node.target)
        # Annotations are evaluated (or stringified) separately; encrypting
        # their contents would break get_type_hints().
        if node.value is not None:
            node.value = self.visit(node.value)
        return node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AugAssign:
        if isinstance(node.target, ast.Name) and node.target.id in _PROTECTED_ASSIGNMENTS:
            return node
        return self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.decorator_list = [self.visit(item) for item in node.decorator_list]
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        node.body = [self.visit(stmt) for stmt in node.body]
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        return self.visit_FunctionDef(node)  # type: ignore[return-value]

    def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        node.body = self.visit(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.decorator_list = [self.visit(item) for item in node.decorator_list]
        node.bases = [self.visit(item) for item in node.bases]
        for keyword in node.keywords:
            self.visit(keyword.value)
        node.body = [self.visit(stmt) for stmt in node.body]
        return node

    def visit_TypeAlias(self, node) -> ast.AST:
        # ``type X = ...`` is a type expression; leave it untouched.
        return node

    def visit_Match(self, node: ast.Match) -> ast.Match:
        node.subject = self.visit(node.subject)
        for case in node.cases:
            # Patterns are not expressions: a call cannot appear in them.
            if case.guard is not None:
                case.guard = self.visit(case.guard)
            case.body = [self.visit(stmt) for stmt in case.body]
        return node


def _hmac_crypt(key: bytes, nonce: bytes, payload: bytes) -> bytes:
    output = bytearray()
    for offset in range(0, len(payload), 32):
        counter = (offset // 32).to_bytes(4, "big")
        stream = hmac.new(key, nonce + counter, hashlib.sha256).digest()
        chunk = payload[offset : offset + 32]
        output.extend(a ^ b for a, b in zip(chunk, stream))
    return bytes(output)


def _make_key_assignment(name: str, key: bytes) -> ast.stmt:
    node = ast.parse(f"{name} = bytes.fromhex({key.hex()!r})").body[0]
    return node


def _make_hmac_decoder(name: str, key_name: str) -> ast.FunctionDef:
    source = (
        f"def {name}(_s, _n):\n"
        "    _d = __import__('base64').b64decode(_s)\n"
        "    _n = bytes.fromhex(_n)\n"
        "    _o = bytearray()\n"
        "    for _i in range(0, len(_d), 32):\n"
        "        _o.extend(_a ^ _b for _a, _b in zip(_d[_i:_i + 32], "
        "__import__('hmac').new("
        f"{key_name}, _n + (_i // 32).to_bytes(4, 'big'), "
        "__import__('hashlib').sha256).digest()))\n"
        "    return _o.decode('utf-8', 'surrogatepass')\n"
    )
    node = ast.parse(source).body[0]
    assert isinstance(node, ast.FunctionDef)
    return node


def _make_xor_decoder(name: str) -> ast.FunctionDef:
    source = (
        f"def {name}(_s, _k):\n"
        "    return bytes(_b ^ _k for _b in "
        "__import__('base64').b64decode(_s)).decode('utf-8', 'surrogatepass')\n"
    )
    node = ast.parse(source).body[0]
    assert isinstance(node, ast.FunctionDef)
    return node


def _insertion_index(body: list[ast.stmt]) -> int:
    index = 0
    if body and is_docstring_statement(body[0]):
        index = 1
    while index < len(body):
        stmt = body[index]
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
            index += 1
        else:
            break
    return index
