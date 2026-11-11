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

_KNOWN_KEYS = {"min_length", "codec", "chunk_size", "decoder_variants"}
_CODECS = {"hmac", "xor"}
_MAX_VARIANTS = 8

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
    # Split each literal into encrypted chunks of at most this many UTF-8 bytes.
    # 0 keeps a single payload per literal.
    chunk_size: int = 16
    # Number of semantically equivalent runtime decoders.  Each call site uses
    # one of them, which makes a single decoder signature/AST pattern useless.
    decoder_variants: int = 3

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
        chunk_size = raw.get("chunk_size", 16)
        if (
            not isinstance(chunk_size, int)
            or isinstance(chunk_size, bool)
            or chunk_size < 0
        ):
            raise ConfigError(
                "python.strings.chunk_size must be a non-negative integer"
            )
        variants = raw.get("decoder_variants", 3)
        if (
            not isinstance(variants, int)
            or isinstance(variants, bool)
            or not 1 <= variants <= _MAX_VARIANTS
        ):
            raise ConfigError(
                "python.strings.decoder_variants must be an integer between 1 and "
                f"{_MAX_VARIANTS}"
            )
        return cls(
            min_length=value,
            codec=codec,
            chunk_size=chunk_size,
            decoder_variants=variants,
        )


def encrypt_strings(
    tree: ast.Module, ctx: TransformContext, options: StringOptions
) -> ast.Module:
    protected = _protected_string_ids(tree)
    reserved = collect_identifiers(tree)
    decoder_names = [ctx.unique_name("string_decoder", reserved=reserved)]
    for index in range(1, options.decoder_variants):
        decoder_names.append(
            ctx.unique_name(f"string_decoder_{index}", reserved=reserved)
        )
    key_name = ctx.unique_name("string_key", reserved=reserved)
    transformer = _StringTransformer(
        protected, ctx, options, decoder_names, key_name
    )
    tree = transformer.visit(tree)
    if transformer.count == 0:
        return tree

    insertion: list[ast.stmt] = []
    if options.codec == "hmac":
        insertion.append(_make_key_assignment(key_name, transformer.key))
    for index, name in enumerate(decoder_names):
        if options.codec == "hmac":
            insertion.append(_make_hmac_decoder(name, key_name, index))
        else:
            insertion.append(_make_xor_decoder(name, index))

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
        decoder_names: list[str],
        key_name: str,
    ) -> None:
        self.protected = protected
        self.ctx = ctx
        self.options = options
        self.decoder_names = decoder_names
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
            parts = _split_payload(payload, self.options.chunk_size, self.rng)
            encoded: list[str] = []
            extras: list[Any] = []
            if self.options.codec == "hmac":
                for part in parts:
                    nonce = self.rng.randbytes(8)
                    ciphertext = _hmac_crypt(self.key, nonce, part)
                    encoded.append(base64.b64encode(ciphertext).decode("ascii"))
                    extras.append(nonce.hex())
            else:
                for part in parts:
                    key = self.rng.randrange(1, 256)
                    ciphertext = bytes(byte ^ key for byte in part)
                    encoded.append(base64.b64encode(ciphertext).decode("ascii"))
                    extras.append(key)
            decoder_name = self.decoder_names[
                self.rng.randrange(len(self.decoder_names))
            ]
            call = ast.Call(
                func=ast.Name(id=decoder_name, ctx=ast.Load()),
                args=[
                    ast.List(
                        elts=[ast.Constant(item) for item in encoded],
                        ctx=ast.Load(),
                    ),
                    ast.List(
                        elts=[ast.Constant(item) for item in extras],
                        ctx=ast.Load(),
                    ),
                ],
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


def _split_payload(
    payload: bytes, chunk_size: int, rng: Any
) -> list[bytes]:
    if chunk_size <= 0 or len(payload) <= 1:
        return [payload]
    parts: list[bytes] = []
    offset = 0
    while offset < len(payload):
        size = rng.randint(1, chunk_size)
        parts.append(payload[offset : offset + size])
        offset += size
    return parts


def _make_hmac_decoder(
    name: str, key_name: str, variant: int = 0
) -> ast.FunctionDef:
    variant %= 3
    if variant == 1:
        source = (
            f"def {name}(_s, _n):\n"
            "    _parts = []\n"
            "    for _p, _x in enumerate(_s):\n"
            "        _d = __import__('base64').b64decode(_x)\n"
            "        _nonce = bytes.fromhex(_n[_p])\n"
            "        _stream = b''.join(\n"
            "            __import__('hmac').new(\n"
            f"                {key_name}, _nonce + _k.to_bytes(4, 'big'),\n"
            "                __import__('hashlib').sha256).digest()\n"
            "            for _k in range((len(_d) + 31) // 32))\n"
            "        _parts.append(\n"
            "            bytes(_a ^ _b for _a, _b in zip(_d, _stream)))\n"
            "    return b''.join(_parts).decode('utf-8', 'surrogatepass')\n"
        )
    elif variant == 2:
        source = (
            f"def {name}(_s, _n):\n"
            "    _o = bytearray()\n"
            "    _hm = __import__('hmac').new\n"
            "    _sha = __import__('hashlib').sha256\n"
            "    _b64 = __import__('base64').b64decode\n"
            "    for _p in range(len(_s)):\n"
            "        _d = _b64(_s[_p])\n"
            "        _nonce = bytes.fromhex(_n[_p])\n"
            "        _stream = b''.join(\n"
            f"            _hm({key_name}, _nonce + _c.to_bytes(4, 'big'), _sha).digest()\n"
            "            for _c in range((len(_d) + 31) // 32))\n"
            "        _o.extend(_d[_i] ^ _stream[_i] for _i in range(len(_d)))\n"
            "    return _o.decode('utf-8', 'surrogatepass')\n"
        )
    else:
        source = (
            f"def {name}(_s, _n):\n"
            "    _o = bytearray()\n"
            "    for _p in range(len(_s)):\n"
            "        _d = __import__('base64').b64decode(_s[_p])\n"
            "        _nonce = bytes.fromhex(_n[_p])\n"
            "        for _i in range(0, len(_d), 32):\n"
            "            _o.extend(_a ^ _b for _a, _b in zip(\n"
            "                _d[_i:_i + 32],\n"
            "                __import__('hmac').new(\n"
            f"                    {key_name}, _nonce + (_i // 32).to_bytes(4, 'big'),\n"
            "                    __import__('hashlib').sha256).digest()))\n"
            "    return _o.decode('utf-8', 'surrogatepass')\n"
        )
    node = ast.parse(source).body[0]
    assert isinstance(node, ast.FunctionDef)
    return node


def _make_xor_decoder(name: str, variant: int = 0) -> ast.FunctionDef:
    variant %= 3
    if variant == 1:
        source = (
            f"def {name}(_s, _k):\n"
            "    return b''.join(\n"
            "        bytes(_b ^ _k[_p] for _b in "
            "__import__('base64').b64decode(_x))\n"
            "        for _p, _x in enumerate(_s)\n"
            "    ).decode('utf-8', 'surrogatepass')\n"
        )
    elif variant == 2:
        source = (
            f"def {name}(_s, _k):\n"
            "    _o = bytearray()\n"
            "    for _p in range(len(_s)):\n"
            "        _d = __import__('base64').b64decode(_s[_p])\n"
            "        for _i in range(len(_d)):\n"
            "            _o.append(_d[_i] ^ _k[_p])\n"
            "    return _o.decode('utf-8', 'surrogatepass')\n"
        )
    else:
        source = (
            f"def {name}(_s, _k):\n"
            "    _o = bytearray()\n"
            "    for _p in range(len(_s)):\n"
            "        _o.extend(_b ^ _k[_p] for _b in "
            "__import__('base64').b64decode(_s[_p]))\n"
            "    return _o.decode('utf-8', 'surrogatepass')\n"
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
