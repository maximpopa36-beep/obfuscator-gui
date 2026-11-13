"""Command-line interface."""

from __future__ import annotations

import argparse
import logging
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .core.config import Config
from .core.errors import ProteusError
from .core.modes import apply_mode, get_mode, mode_names
from .core.pipeline import ObfuscationPipeline
from .core.registry import default_registry
from .i18n import LANGUAGES, get_language, set_language, tr


class _Parser(argparse.ArgumentParser):
    """ArgumentParser with translated headings and common error messages."""

    def format_usage(self) -> str:
        text = super().format_usage()
        if get_language() == "ru":
            text = text.replace("usage:", tr("usage:"), 1)
        return text

    def format_help(self) -> str:
        text = super().format_help()
        if get_language() == "ru":
            for english, russian in (
                ("usage:", tr("usage:")),
                ("positional arguments:", tr("positional arguments:")),
                ("optional arguments:", tr("optional arguments:")),
                ("options:", tr("options:")),
            ):
                text = text.replace(english, russian)
        return text

    def error(self, message: str) -> None:
        if get_language() == "ru":
            for phrase in (
                "the following arguments are required: ",
                "unrecognized arguments: ",
                "invalid choice: ",
                "(choose from ",
                "expected one argument",
                "ambiguous option: ",
                " could match ",
            ):
                message = message.replace(phrase, tr(phrase))
            if message.startswith("argument "):
                message = tr("argument ") + message[len("argument ") :]
            self.print_usage(sys.stderr)
            self.exit(2, f"{self.prog}: {tr('error: ')}{message}\n")
        super().error(message)


def _add_help(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-h", "--help", action="help", help=tr("show this help message and exit")
    )


def _add_language(parser: argparse.ArgumentParser) -> None:
    # SUPPRESS keeps a parent --lang from being overwritten by a subparser
    # default, while still allowing `proteus modes --lang ru`.
    parser.add_argument(
        "--lang",
        choices=tuple(LANGUAGES),
        default=argparse.SUPPRESS,
        metavar="LANG",
        help=tr("interface language"),
    )


def _add_verbose(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help=tr("increase verbosity (repeat for debug)"),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="proteus",
        description=tr("Modular, multi-language source obfuscation pipeline"),
        add_help=False,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
        help=tr("show program's version number and exit"),
    )
    _add_help(parser)
    _add_language(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    obfuscate = subparsers.add_parser(
        "obfuscate",
        help=tr("run an obfuscation build"),
        description=tr("run an obfuscation build"),
        add_help=False,
    )
    _add_help(obfuscate)
    _add_language(obfuscate)
    obfuscate.add_argument("-c", "--config", required=True, help=tr("TOML config path"))
    obfuscate.add_argument(
        "--mode",
        choices=mode_names(),
        help=tr("force an obfuscation preset instead of the config's mode"),
    )
    obfuscate.add_argument("--seed", help=tr("override the master seed"))
    obfuscate.add_argument("--mapping", help=tr("override the mapping output path"))
    obfuscate.add_argument(
        "--dry-run", action="store_true", help=tr("parse and transform only")
    )
    obfuscate.add_argument(
        "--no-overwrite",
        action="store_true",
        help=tr("refuse to replace existing output files"),
    )
    obfuscate.add_argument(
        "--keep-going",
        action="store_true",
        help=tr("continue after a per-file error and report all failures"),
    )
    obfuscate.add_argument(
        "--passes",
        help=tr("comma-separated pass override, e.g. rename,strings,opaque"),
    )
    _add_verbose(obfuscate)

    plugins = subparsers.add_parser(
        "plugins",
        help=tr("list language plugins"),
        description=tr("list language plugins"),
        add_help=False,
    )
    _add_help(plugins)
    _add_language(plugins)
    _add_verbose(plugins)

    modes = subparsers.add_parser(
        "modes",
        help=tr("list obfuscation presets"),
        description=tr("list obfuscation presets"),
        add_help=False,
    )
    _add_help(modes)
    _add_language(modes)
    _add_verbose(modes)

    doctor = subparsers.add_parser(
        "doctor",
        help=tr("print environment diagnostics and exit"),
        description=tr("print environment diagnostics and exit"),
        add_help=False,
    )
    _add_help(doctor)
    _add_language(doctor)

    gui = subparsers.add_parser(
        "gui",
        help=tr("launch the desktop GUI"),
        description=tr("launch the desktop GUI"),
        add_help=False,
    )
    _add_help(gui)
    _add_language(gui)
    _add_verbose(gui)
    return parser


def _requested_language(argv: list[str]) -> str | None:
    """Find --lang in argv (before or after the subcommand)."""

    candidate: str | None = None
    for index, token in enumerate(argv):
        if token == "--lang" and index + 1 < len(argv):
            candidate = argv[index + 1]
        elif token.startswith("--lang="):
            candidate = token.split("=", 1)[1]
    if candidate is not None:
        return candidate.strip().lower() if candidate.strip().lower() in LANGUAGES else None
    return _environment_language()


def _environment_language() -> str | None:
    value = os.environ.get("PROTEUS_LANG", "").strip().lower()
    return value if value in LANGUAGES else None


def _configure_console() -> None:
    """Make Russian output readable in the Windows console.

    Python on Windows often inherits a legacy codepage (for example cp1251 for
    the stream while the console itself is cp866).  Switching the console and
    the text streams to UTF-8 prevents mojibake; redirected output also becomes
    UTF-8, which is what editors and CI expect.
    """

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:  # pragma: no cover - unusual console host
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - detached/windowed streams
            pass


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    language = _requested_language(raw_argv) or "en"
    set_language(language)
    if language == "ru":
        _configure_console()

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if getattr(args, "lang", None):
        set_language(args.lang)
        if args.lang == "ru":
            _configure_console()

    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", 0) > 1 else logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )

    if args.command == "plugins":
        return _list_plugins()
    if args.command == "modes":
        return _list_modes()
    if args.command == "doctor":
        return _doctor()
    if args.command == "gui":
        return _gui(getattr(args, "lang", None))
    if args.command == "obfuscate":
        return _obfuscate(args)
    parser.error(tr("unknown command {command!r}", command=args.command))
    return 2


def _list_modes() -> int:
    for name in mode_names():
        preset = get_mode(name)
        print(f"{name:12} {tr(preset.title)}")
        print(f"{'':12} {tr('passes:')} {', '.join(preset.passes)}")
        print(f"{'':12} {tr(preset.description)}")
        print(f"{'':12} {tr('risk:')} {tr(preset.risk)}")
    return 0


def _gui(language: str | None = None) -> int:
    try:
        from .gui import main as gui_main
    except ImportError as exc:  # pragma: no cover - depends on the interpreter
        logging.error(tr("the GUI needs Tkinter: {error}", error=exc))
        return 1
    try:
        return gui_main(language=language)
    except Exception as exc:  # pragma: no cover - display errors
        logging.error(tr("cannot start the GUI: {error}", error=exc))
        return 1


def _list_plugins() -> int:
    for item in default_registry().describe():
        status = tr("ready") if item.supported else tr("not supported")
        print(f"{item.language:12} {status:18} {tr(item.display_name)}")
        print(f"{'':12} {tr('extensions:')} {', '.join(item.extensions)}")
        print(f"{'':12} {tr('passes:')} {', '.join(item.capabilities) or '-'}")
        if item.reason:
            print(f"{'':12} {tr('reason:')} {tr(item.reason)}")
    return 0


def _doctor() -> int:
    print(tr("Proteus environment"))
    print(f"  {tr('Python:')} {platform.python_version()} ({sys.executable})")
    print(f"  {tr('Platform:')} {platform.platform()}")
    print(f"  {tr('Tkinter:')} {_tkinter_status()}")

    node = _node_executable()
    print(f"  {tr('Node.js:')} {_tool_version(node, ['--version'])}")
    print(f"  {tr('Babel bridge:')} {_bridge_dir() or tr('not found')}")

    dotnet = _dotnet_executable()
    print(f"  {tr('dotnet:')} {_tool_version(dotnet, ['--version'])}")
    print(f"  {tr('C# tool:')} {_csharp_tool() or tr('not built')}")

    java = _find_java_tool("java")
    javac = _find_java_tool("javac")
    print(f"  {tr('Java runtime:')} {_tool_version(java, ['-version'])}")
    print(f"  {tr('Java compiler:')} {_tool_version(javac, ['-version'])}")
    print()
    print(tr("Language plugins"))
    for item in default_registry().describe():
        status = tr("ready") if item.supported else tr("not supported")
        print(f"  {item.language:12} {status:18} {tr(item.display_name)}")
        if item.reason:
            print(f"  {'':12} {tr('reason:')} {tr(item.reason)}")
    return 0


def _tkinter_status() -> str:
    try:
        import tkinter
    except Exception:
        return tr("not available")
    return f"{tkinter.TkVersion} ({tr('available')})"


def _node_executable() -> str | None:
    try:
        from .plugins.javascript.plugin import _node_executable as finder
    except Exception:  # pragma: no cover - plugin import is always available
        return None
    return finder()


def _bridge_dir() -> str | None:
    try:
        from .plugins.javascript.plugin import _bridge_dir as finder
    except Exception:  # pragma: no cover
        return None
    path = finder()
    return str(path) if path is not None else None


def _dotnet_executable() -> str | None:
    try:
        from .plugins.csharp.plugin import _dotnet_executable as finder
    except Exception:  # pragma: no cover
        return None
    return finder()


def _csharp_tool() -> str | None:
    try:
        from .plugins.csharp.plugin import _existing_tool as finder
    except Exception:  # pragma: no cover
        return None
    path = finder()
    return str(path) if path is not None else None


def _find_java_tool(name: str) -> str | None:
    """Prefer a full JDK over a bare JRE that may be first on PATH."""

    executable = f"{name}.exe" if os.name == "nt" else name
    roots = [
        Path(os.environ.get("JAVA_HOME", "")) if os.environ.get("JAVA_HOME") else None,
        Path.home() / ".jdks",
        Path("C:/Program Files/Java"),
        Path("C:/Program Files/Eclipse Adoptium"),
        Path("/usr/lib/jvm"),
    ]
    for root in roots:
        if root is None or not root.exists():
            continue
        try:
            for candidate in sorted(root.rglob(executable)):
                return str(candidate)
        except OSError:  # pragma: no cover - unreadable system directory
            continue
    return shutil.which(executable)


def _tool_version(
    executable: str | None, arguments: list[str], timeout: float = 15.0
) -> str:
    if not executable:
        return tr("not found")
    try:
        completed = subprocess.run(
            [executable, *arguments],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return f"{executable} ({tr('not available')})"
    output = (completed.stdout or completed.stderr or "").strip()
    first_line = output.splitlines()[0].strip() if output else ""
    if completed.returncode != 0 or not first_line:
        return f"{executable} ({tr('not available')})"
    return f"{first_line} ({executable})"


def _obfuscate(args: argparse.Namespace) -> int:
    try:
        config = Config.load(args.config)
        if args.mode:
            # A CLI mode is an explicit request: use the preset as-is instead of
            # merging the plugin options written in the config file.
            config = apply_mode(config, args.mode, merge_config=False)
        overrides: dict[str, object] = {}
        if args.seed:
            overrides["seed"] = args.seed
        if args.mapping:
            overrides["mapping"] = Path(args.mapping).expanduser().resolve()
        if args.dry_run:
            overrides["dry_run"] = True
        if args.no_overwrite:
            overrides["overwrite"] = False
        if args.keep_going:
            overrides["fail_fast"] = False
        if args.passes:
            passes = tuple(part.strip() for part in args.passes.split(",") if part.strip())
            if not passes:
                raise ProteusError(tr("--passes must contain at least one pass"))
            overrides["passes"] = passes
        if overrides:
            config = config.with_overrides(**overrides)

        result = ObfuscationPipeline(config).run()
    except ProteusError as exc:
        logging.error("%s", exc)
        return 1
    except OSError as exc:
        logging.error("%s", exc)
        return 1

    print(f"{tr('mode:')}    {config.mode or tr('<custom>')}")
    print(f"{tr('seed:')}    {result.seed}")
    print(f"{tr('mapping:')} {result.mapping_path or tr('<in-memory>')}")
    print(f"{tr('files:')}   {len(result.files)}")
    if result.dry_run:
        print(tr("dry run: no files written"))
    if result.errors:
        print(f"{tr('errors:')}  {len(result.errors)}")
        for path, message in result.errors:
            print(f"  {path}: {message}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
