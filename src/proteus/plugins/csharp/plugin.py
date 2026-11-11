"""C# plugin backed by a small .NET tool.

The tool has two backends and one long-lived NDJSON process:

* source files (``.cs``) are parsed with Roslyn from the .NET SDK, so the local
  renamer can use a semantic model;
* compiled assemblies (``.dll``/``.exe``) are rewritten with Mono.Cecil, which
  changes private metadata names without touching IL offsets.

The tool runs in a long-lived NDJSON mode, mirroring the JavaScript bridge: one
process per build, one JSON request and response per file.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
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

_ALLOWED_OPTIONS = {"rename"}
_ALLOWED_RENAME_OPTIONS = {"locals", "parameters", "members", "preserve"}
_TOOL_TIMEOUT = 180.0
_STDERR_LIMIT = 40
_DLL_NAME = "Proteus.CSharpObfuscator.dll"
_PROJECT_NAME = "Proteus.CSharpObfuscator.csproj"
_BINARY_EXTENSIONS = frozenset({".dll", ".exe"})


@dataclass(slots=True)
class _CSUnit:
    code: str
    filename: str
    binary: bool = False
    data: bytes | None = None


def _dotnet_executable() -> str | None:
    configured = os.environ.get("PROTEUS_DOTNET")
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate)
    return shutil.which("dotnet") or shutil.which("dotnet.exe")


def _meipass() -> Path | None:
    bundle = getattr(sys, "_MEIPASS", None)
    return Path(bundle) if bundle else None


def _project_root() -> Path | None:
    here = Path(__file__).resolve()
    if len(here.parents) > 4:
        return here.parents[4]
    return None


def _tool_candidates() -> list[Path]:
    candidates: list[Path] = []
    configured = os.environ.get("PROTEUS_CSHARP_TOOL")
    if configured:
        candidates.append(Path(configured).expanduser())

    bundle = _meipass()
    if bundle:
        candidates.append(bundle / "bridge" / "csharp" / "bin" / _DLL_NAME)
    executable_dir = Path(sys.executable).resolve().parent
    candidates.append(executable_dir / "bridge" / "csharp" / "bin" / _DLL_NAME)

    project = _project_root()
    if project is not None:
        candidates.append(project / "bridge" / "csharp" / "bin" / _DLL_NAME)
        candidates.append(project / ".proteus" / "csharp" / _DLL_NAME)
    candidates.append(Path.home() / ".proteus" / "csharp" / _DLL_NAME)
    return candidates


def _existing_tool() -> Path | None:
    for candidate in _tool_candidates():
        if candidate.is_file():
            return candidate
    return None


def _project_candidates() -> list[Path]:
    candidates: list[Path] = []
    bundle = _meipass()
    if bundle:
        candidates.append(bundle / "bridge" / "csharp" / _PROJECT_NAME)
    executable_dir = Path(sys.executable).resolve().parent
    candidates.append(executable_dir / "bridge" / "csharp" / _PROJECT_NAME)
    project = _project_root()
    if project is not None:
        candidates.append(project / "bridge" / "csharp" / _PROJECT_NAME)
    candidates.append(Path.cwd() / "bridge" / "csharp" / _PROJECT_NAME)
    return candidates


def _project_file() -> Path | None:
    for candidate in _project_candidates():
        if candidate.is_file():
            return candidate
    return None


def _roslyn_dir() -> Path | None:
    configured = os.environ.get("PROTEUS_ROSLYN_DIR")
    if configured:
        candidate = Path(configured).expanduser()
        if (candidate / "Microsoft.CodeAnalysis.CSharp.dll").is_file():
            return candidate

    dotnet = _dotnet_executable()
    if dotnet is None:
        return None
    try:
        completed = subprocess.run(
            [dotnet, "--list-sdks"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    for line in completed.stdout.splitlines():
        match = re.match(r"^(\S+)\s+\[(.+)\]$", line.strip())
        if not match:
            continue
        version, root = match.groups()
        candidate = Path(root) / version / "Roslyn" / "bincore"
        if (candidate / "Microsoft.CodeAnalysis.CSharp.dll").is_file():
            return candidate
    return None


def _build_tool(project: Path, roslyn: Path) -> Path:
    dotnet = _dotnet_executable()
    if dotnet is None:
        raise TransformError("cannot build the C# tool: dotnet is not installed")
    target = Path.home() / ".proteus" / "csharp"
    target.mkdir(parents=True, exist_ok=True)
    command = [
        dotnet,
        "build",
        str(project),
        "-c",
        "Release",
        "-p:RoslynDir=" + str(roslyn),
        "-o",
        str(target),
        "--nologo",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TransformError(f"cannot build the C# Roslyn tool: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise TransformError(
            "cannot build the C# Roslyn tool; install the .NET SDK or set "
            "PROTEUS_CSHARP_TOOL to a prebuilt DLL"
            + (f":\n{detail}" if detail else "")
        )
    dll = target / _DLL_NAME
    if not dll.is_file():
        raise TransformError("the C# tool build produced no DLL")
    return dll


def _ensure_tool() -> Path:
    project = _project_file()
    existing = _existing_tool()
    if existing is not None:
        if project is None:
            return existing
        newest_source = max(
            (
                path.stat().st_mtime
                for path in (*project.parent.glob("*.cs"), project)
            ),
            default=0.0,
        )
        if existing.stat().st_mtime >= newest_source:
            return existing

    if project is None:
        raise TransformError(
            "the C# Roslyn tool is missing; set PROTEUS_CSHARP_TOOL to a "
            "prebuilt Proteus.CSharpObfuscator.dll"
        )
    roslyn = _roslyn_dir()
    if roslyn is None:
        raise TransformError(
            "the .NET SDK Roslyn assemblies were not found; install the .NET 8 "
            "SDK or set PROTEUS_ROSLYN_DIR"
        )
    return _build_tool(project, roslyn)


class _ToolProcess:
    """Long-lived NDJSON client for ``Proteus.CSharpObfuscator --server``."""

    def __init__(self, dotnet: str, dll: Path) -> None:
        self._dotnet = dotnet
        self._dll = dll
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
                    f"cannot write to the C# Roslyn tool: {exc}"
                ) from exc

            try:
                response_line = self._queue.get(timeout=_TOOL_TIMEOUT)
            except queue.Empty:
                self._terminate()
                raise TransformError(
                    f"C# Roslyn tool timed out after {_TOOL_TIMEOUT:.0f}s"
                ) from None

            if response_line is None:
                detail = "\n".join(self._stderr).strip()
                self._terminate()
                raise TransformError(
                    "C# Roslyn tool exited unexpectedly"
                    + (f":\n{detail}" if detail else "")
                )

            try:
                response = json.loads(response_line)
            except json.JSONDecodeError as exc:
                self._terminate()
                raise TransformError(
                    f"C# Roslyn tool returned invalid JSON: {exc}"
                ) from exc
            if not isinstance(response, Mapping):
                self._terminate()
                raise TransformError("C# Roslyn tool returned a non-object response")
            if not response.get("ok"):
                error = response.get("error") or "unknown Roslyn error"
                raise TransformError(f"C# transform failed: {error}")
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
                [self._dotnet, str(self._dll), "--server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=flags,
            )
        except OSError as exc:
            raise TransformError(f"cannot start the C# Roslyn tool: {exc}") from exc
        self._queue = queue.Queue()
        self._stderr.clear()
        threading.Thread(
            target=self._read_stdout,
            args=(self._process, self._queue),
            daemon=True,
            name="proteus-csharp-out",
        ).start()
        threading.Thread(
            target=self._read_stderr,
            args=(self._process,),
            daemon=True,
            name="proteus-csharp-err",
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


class CSharpObfuscator(Obfuscator):
    language = "csharp"
    extensions = (".cs", ".dll", ".exe")
    capabilities = frozenset({"rename"})
    display_name = "C# (Roslyn source / Cecil assembly renamer)"

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(options)
        unknown = set(self.options) - _ALLOWED_OPTIONS
        if unknown:
            raise ConfigError(
                "[csharp] unknown option table(s): " + ", ".join(sorted(unknown))
            )
        rename = self.options.get("rename", {})
        if not isinstance(rename, Mapping):
            raise ConfigError("[csharp.rename] must be a table")
        unknown = set(rename) - _ALLOWED_RENAME_OPTIONS
        if unknown:
            raise ConfigError(
                "[csharp.rename] unknown key(s): " + ", ".join(sorted(unknown))
            )
        self._locals = _bool_option(rename, "locals", True)
        self._parameters = _bool_option(rename, "parameters", True)
        self._members = _bool_option(rename, "members", False)
        preserve = rename.get("preserve", ["value"])
        if isinstance(preserve, str):
            preserve = [preserve]
        if not isinstance(preserve, (list, tuple)) or not all(
            isinstance(item, str) for item in preserve
        ):
            raise ConfigError("[csharp.rename].preserve must be a list of strings")
        self._preserve = tuple(preserve)
        self._tool: _ToolProcess | None = None

    def check_supported(self) -> None:
        if _dotnet_executable() is None:
            raise UnsupportedLanguageError(
                "language 'csharp' is not supported: the .NET runtime is not "
                "installed or 'dotnet' is not on PATH"
            )
        if _existing_tool() is None and _project_file() is None:
            raise UnsupportedLanguageError(
                "language 'csharp' is not supported: the C# tool is missing; "
                "set PROTEUS_CSHARP_TOOL or install the .NET SDK"
            )

    def prepare(self, units: tuple[SourceUnit, ...], ctx: TransformContext) -> None:
        # Build the tool before any file is written, so a missing SDK produces a
        # clear error instead of a partially written output tree.
        self._tool = _ToolProcess(_dotnet_executable() or "dotnet", _ensure_tool())

    def parse(self, unit: SourceUnit, ctx: TransformContext) -> _CSUnit:
        if Path(unit.relative_path).suffix.lower() in _BINARY_EXTENSIONS:
            return _CSUnit(
                code=base64.b64encode(unit.raw).decode("ascii"),
                filename=unit.relative_path,
                binary=True,
            )
        try:
            code = unit.raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ParseError(f"cannot decode C# as UTF-8: {exc}") from exc
        return _CSUnit(code=code, filename=unit.relative_path)

    def transform(
        self, tree: _CSUnit, unit: SourceUnit, ctx: TransformContext
    ) -> _CSUnit:
        if self._tool is None:
            raise TransformError("C# Roslyn tool was not initialized")
        response = self._tool.request(
            {
                "code": tree.code,
                "filename": unit.relative_path,
                "seed": ctx.seed.master,
                "options": {
                    "locals": self._locals,
                    "parameters": self._parameters,
                    "members": self._members,
                    "preserve": list(self._preserve),
                },
            }
        )
        for warning in response.get("warnings", []):
            ctx.warn(str(warning))
        names = response.get("names", [])
        if not isinstance(names, list):
            raise TransformError("C# tool returned invalid name records")
        for item in names:
            self._record_name(ctx, unit.relative_path, item)
        code = response.get("code")
        if not isinstance(code, str):
            raise TransformError("C# tool returned no code")
        result = _CSUnit(code=code, filename=unit.relative_path, binary=tree.binary)
        if tree.binary:
            try:
                result.data = base64.b64decode(code, validate=True)
            except ValueError as exc:
                raise TransformError(
                    f"C# tool returned invalid base64 assembly data: {exc}"
                ) from exc
        return result

    def emit(self, tree: _CSUnit, unit: SourceUnit, ctx: TransformContext) -> EmittedUnit:
        if tree.binary:
            if not tree.data:
                raise TransformError("C# assembly transform produced no data")
            return EmittedUnit(
                data=tree.data,
                preview=f"C# assembly: {len(tree.data)} bytes rewritten",
                encoding="binary",
            )
        text = tree.code
        if not text.endswith("\n"):
            text += "\n"
        return EmittedUnit(text=text, encoding="utf-8")

    def validate(
        self, emitted: EmittedUnit, unit: SourceUnit, ctx: TransformContext
    ) -> None:
        if emitted.data is not None:
            if len(emitted.data) < 2 or emitted.data[:2] != b"MZ":
                raise TransformError("generated C# assembly is not a PE file")
            return
        if not (emitted.text or "").strip():
            raise TransformError("generated C# is empty")

    def close(self) -> None:
        tool = self._tool
        self._tool = None
        if tool is not None:
            tool.close()

    def _record_name(
        self, ctx: TransformContext, relative_path: str, item: Any
    ) -> None:
        if not isinstance(item, Mapping):
            raise TransformError("C# Roslyn tool returned an invalid name record")
        try:
            scope = str(item["scope"])
            original = str(item["original"])
            generated = str(item["generated"])
            kind = str(item["kind"])
        except KeyError as exc:
            raise TransformError(
                f"C# Roslyn name record is missing {exc}"
            ) from exc
        ctx.mapping.record(
            language=self.language,
            namespace=f"{relative_path}:cs:{scope}",
            original=original,
            kind=kind,
            generated=generated,
        )


def _bool_option(
    table: Mapping[str, Any], name: str, fallback: bool
) -> bool:
    if name not in table:
        return fallback
    value = table[name]
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise ConfigError(f"[csharp.rename].{name} must be a boolean")
