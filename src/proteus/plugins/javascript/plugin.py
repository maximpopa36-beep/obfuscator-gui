"""JavaScript/TypeScript plugin backed by a Node.js Babel bridge.

The bridge (``bridge/obfuscate.js``) owns the Babel AST, scope analysis, and
printer.  Python owns configuration, deterministic seeds, mapping persistence,
file discovery, and validation.  The two processes exchange one JSON request and
one JSON response per file.

The bridge runs in a long-lived ``--server`` mode: Node and Babel initialize once
per build, not once per file.  A crashed bridge is restarted lazily, so one bad
transform cannot poison the rest of the build.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from collections import deque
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
_STRING_KEYS = {"min_length", "chunk_size", "decoder_variants"}
_BRIDGE_TIMEOUT = 180.0
_STDERR_LIMIT = 40


@dataclass(slots=True)
class _JSUnit:
    code: str
    filename: str


def _node_name() -> str:
    return "node.exe" if sys.platform == "win32" else "node"


def _bundled_node() -> Path | None:
    candidates: list[Path] = []
    configured = os.environ.get("PROTEUS_NODE")
    if configured:
        candidates.append(Path(configured).expanduser())

    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "node" / _node_name())
    executable_dir = Path(sys.executable).resolve().parent
    candidates.append(executable_dir / "node" / _node_name())
    candidates.append(executable_dir / _node_name())

    # Source checkout: src/proteus/plugins/javascript/plugin.py -> project root.
    here = Path(__file__).resolve()
    if len(here.parents) > 4:
        project = here.parents[4]
        candidates.append(project / "packaging" / "vendor" / "node" / _node_name())
        candidates.append(project / "node" / _node_name())

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _node_executable() -> str | None:
    bundled = _bundled_node()
    if bundled is not None:
        return str(bundled)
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


class _BridgeProcess:
    """A long-lived NDJSON client for ``bridge/obfuscate.js --server``."""

    def __init__(self, node: str, bridge: Path) -> None:
        self._node = node
        self._bridge = bridge
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=_STDERR_LIMIT)

    def request(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._lock:
            self._ensure_started()
            process = self._process
            assert process is not None and process.stdin is not None
            line = json.dumps(payload, ensure_ascii=False)
            try:
                process.stdin.write(line + "\n")
                process.stdin.flush()
            except (OSError, ValueError) as exc:
                self._terminate()
                raise TransformError(
                    f"cannot write to the Babel bridge: {exc}"
                ) from exc

            try:
                response_line = self._queue.get(timeout=_BRIDGE_TIMEOUT)
            except queue.Empty:
                self._terminate()
                raise TransformError(
                    f"Babel bridge timed out after {_BRIDGE_TIMEOUT:.0f}s"
                ) from None

            if response_line is None:
                detail = "\n".join(self._stderr).strip()
                self._terminate()
                raise TransformError(
                    "Babel bridge exited unexpectedly"
                    + (f":\n{detail}" if detail else "")
                )

            try:
                response = json.loads(response_line)
            except json.JSONDecodeError as exc:
                self._terminate()
                raise TransformError(
                    f"Babel bridge returned invalid JSON: {exc}"
                ) from exc
            if not isinstance(response, Mapping):
                self._terminate()
                raise TransformError("Babel bridge returned a non-object response")
            if not response.get("ok"):
                error = response.get("error") or "unknown bridge error"
                raise TransformError(f"Babel transform failed: {error}")
            return response

    def close(self) -> None:
        with self._lock:
            self._terminate()

    def _ensure_started(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        self._terminate()
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._process = subprocess.Popen(
                [self._node, str(self._bridge / "obfuscate.js"), "--server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=flags,
            )
        except OSError as exc:
            raise TransformError(f"cannot start the Babel bridge: {exc}") from exc
        self._queue = queue.Queue()
        self._stderr.clear()
        threading.Thread(
            target=self._read_stdout,
            args=(self._process, self._queue),
            daemon=True,
            name="proteus-babel-out",
        ).start()
        threading.Thread(
            target=self._read_stderr,
            args=(self._process,),
            daemon=True,
            name="proteus-babel-err",
        ).start()

    def _read_stdout(
        self, process: subprocess.Popen[str], sink: queue.Queue[str | None]
    ) -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                sink.put(line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            sink.put(None)

    def _read_stderr(self, process: subprocess.Popen[str]) -> None:
        assert process.stderr is not None
        try:
            for line in process.stderr:
                self._stderr.append(line.rstrip())
        except (OSError, ValueError):
            pass

    def _terminate(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
        for stream in (process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass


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
        strings = self.options.get("strings", {})
        if not isinstance(strings, Mapping):
            raise ConfigError("[javascript.strings] must be a table")
        unknown = set(strings) - _STRING_KEYS
        if unknown:
            raise ConfigError(
                "[javascript.strings] unknown key(s): "
                + ", ".join(sorted(unknown))
            )
        for key, minimum, maximum in (
            ("min_length", 0, None),
            ("chunk_size", 0, None),
            ("decoder_variants", 1, 8),
        ):
            if key not in strings:
                continue
            value = strings[key]
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or value < minimum
                or (maximum is not None and value > maximum)
            ):
                bound = (
                    f"between {minimum} and {maximum}"
                    if maximum is not None
                    else f">= {minimum}"
                )
                raise ConfigError(
                    f"[javascript.strings].{key} must be an integer {bound}"
                )
        self._bridge_process: _BridgeProcess | None = None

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

    def close(self) -> None:
        process = self._bridge_process
        self._bridge_process = None
        if process is not None:
            process.close()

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

        if self._bridge_process is None:
            self._bridge_process = _BridgeProcess(node, bridge)
        return self._bridge_process.request(payload)
