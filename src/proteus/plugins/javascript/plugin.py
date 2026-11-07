"""JavaScript/TypeScript plugin backed by a Node.js Babel bridge.

The bridge (``bridge/obfuscate.js``) owns the Babel AST, scope analysis, and
printer.  Python owns configuration, deterministic seeds, mapping persistence,
file discovery, and validation.  The two processes exchange one JSON request and
one JSON response per file.

The bridge is stateless and is started per file.  That costs a Node startup per
source file but keeps a failed transform isolated; a long-lived JSON-RPC bridge
is a straightforward future optimization.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ...core.context import TransformContext
from ...core.errors import (
    ConfigError,
    ParseError,
    TransformError,
    UnsupportedLanguageError,
)
from ...core.types import EmittedUnit, SourceUnit
from ..base import Obfuscator

_TOP_LEVEL = {"rename", "strings", "opaque", "flatten"}
_BRIDGE_TIMEOUT = 180.0


@dataclass(slots=True)
class _JSUnit:
    code: str
    filename: str


def _node_executable() -> str | None:
    return shutil.which("node") or shutil.which("node.exe")


def _bridge_dir() -> Path | None:
    candidates: list[Path] = []
    configured = os.environ.get("PROTEUS_BABEL_BRIDGE")
    if configured:
        candidates.append(Path(configured).expanduser())

    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "bridge")
    candidates.append(Path(sys.executable).resolve().parent / "bridge")

    # Source checkout: src/proteus/plugins/javascript/plugin.py -> project/bridge
    here = Path(__file__).resolve()
    if len(here.parents) > 4:
        candidates.append(here.parents[4] / "bridge")
    candidates.append(Path.cwd() / "bridge")

    for candidate in candidates:
        if (candidate / "obfuscate.js").is_file() and (
            candidate / "node_modules" / "@babel" / "parser"
        ).is_dir():
            return candidate
    return None


class JavaScriptObfuscator(Obfuscator):
    language = "javascript"
    extensions = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")
    capabilities = frozenset({"rename", "strings", "opaque", "flatten"})
    display_name = "JavaScript/TypeScript (Babel bridge)"

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(options)
        unknown = set(self.options) - _TOP_LEVEL
        if unknown:
            raise ConfigError(
                "[javascript] unknown option table(s): " + ", ".join(sorted(unknown))
            )

    def check_supported(self) -> None:
        if _node_executable() is None:
            raise UnsupportedLanguageError(
                "language 'javascript' is not supported: Node.js is not installed "
                "or is not on PATH"
            )
        if _bridge_dir() is None:
            raise UnsupportedLanguageError(
                "language 'javascript' is not supported: the Babel bridge or its "
                "node_modules is missing; run 'npm install' in the bridge directory "
                "or set PROTEUS_BABEL_BRIDGE"
            )

    # ---------------------------------------------------------------- pipeline

    def parse(self, unit: SourceUnit, ctx: TransformContext) -> _JSUnit:
        try:
            code = unit.raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ParseError(f"cannot decode JavaScript as UTF-8: {exc}") from exc
        return _JSUnit(code=code, filename=unit.relative_path)

    def transform(
        self, tree: _JSUnit, unit: SourceUnit, ctx: TransformContext
    ) -> _JSUnit:
        response = self._invoke(
            {
                "code": tree.code,
                "filename": unit.relative_path,
                "seed": ctx.seed.master,
                "passes": list(ctx.config.passes),
                "options": dict(self.options),
            }
        )

        for warning in response.get("warnings", []):
            ctx.warn(str(warning))

        for item in response.get("names", []):
            self._record_name(ctx, unit.relative_path, item)

        code = response.get("code")
        if not isinstance(code, str):
            raise TransformError("Babel bridge returned no code")
        return _JSUnit(code=code, filename=unit.relative_path)

    def emit(self, tree: _JSUnit, unit: SourceUnit, ctx: TransformContext) -> EmittedUnit:
        text = tree.code
        if not text.endswith("\n"):
            text += "\n"
        return EmittedUnit(text=text, encoding="utf-8")

    def validate(
        self, emitted: EmittedUnit, unit: SourceUnit, ctx: TransformContext
    ) -> None:
        # The bridge re-parses its own output with Babel before returning it.
        # Running `node --check` here would reject JSX/TypeScript, so syntax
        # validation stays in the bridge and runtime validation belongs to the
        # pipeline's optional validation command.
        if not emitted.text.strip():
            raise TransformError("generated JavaScript is empty")

    # ----------------------------------------------------------------- helpers

    def _record_name(
        self, ctx: TransformContext, relative_path: str, item: Any
    ) -> None:
        if not isinstance(item, Mapping):
            raise TransformError("Babel bridge returned an invalid name record")
        try:
            scope = str(item["scope"])
            original = str(item["original"])
            generated = str(item["generated"])
            kind = str(item["kind"])
        except KeyError as exc:
            raise TransformError(
                f"Babel bridge name record is missing {exc}"
            ) from exc
        ctx.mapping.record(
            language=self.language,
            namespace=f"{relative_path}:js:{scope}",
            original=original,
            kind=kind,
            generated=generated,
        )

    def _invoke(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        node = _node_executable()
        bridge = _bridge_dir()
        if node is None or bridge is None:
            self.check_supported()
            raise UnsupportedLanguageError("JavaScript backend is unavailable")

        try:
            completed = subprocess.run(
                [node, str(bridge / "obfuscate.js")],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=_BRIDGE_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TransformError(
                f"Babel bridge timed out after {_BRIDGE_TIMEOUT:.0f}s"
            ) from exc
        except OSError as exc:
            raise TransformError(f"cannot start the Babel bridge: {exc}") from exc

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise TransformError(
                f"Babel bridge exited with {completed.returncode}"
                + (f":\n{detail}" if detail else "")
            )
        try:
            response = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise TransformError(
                f"Babel bridge returned invalid JSON: {exc}"
            ) from exc
        if not isinstance(response, Mapping):
            raise TransformError("Babel bridge returned a non-object response")
        if not response.get("ok"):
            error = response.get("error") or "unknown bridge error"
            raise TransformError(f"Babel transform failed: {error}")
        return response
