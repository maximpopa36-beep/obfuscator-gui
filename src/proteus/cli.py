"""Command-line interface."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .core.config import Config
from .core.errors import ProteusError
from .core.modes import apply_mode, get_mode, mode_names
from .core.pipeline import ObfuscationPipeline
from .core.registry import default_registry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proteus",
        description="Modular, multi-language source obfuscation pipeline",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    obfuscate = subparsers.add_parser("obfuscate", help="run an obfuscation build")
    obfuscate.add_argument("-c", "--config", required=True, help="TOML config path")
    obfuscate.add_argument(
        "--mode",
        choices=mode_names(),
        help="force an obfuscation preset instead of the config's mode",
    )
    obfuscate.add_argument("--seed", help="override the master seed")
    obfuscate.add_argument("--mapping", help="override the mapping output path")
    obfuscate.add_argument("--dry-run", action="store_true", help="parse and transform only")
    obfuscate.add_argument(
        "--no-overwrite",
        action="store_true",
        help="refuse to replace existing output files",
    )
    obfuscate.add_argument(
        "--keep-going",
        action="store_true",
        help="continue after a per-file error and report all failures",
    )
    obfuscate.add_argument(
        "--passes",
        help="comma-separated pass override, e.g. rename,strings,opaque",
    )
    obfuscate.add_argument("-v", "--verbose", action="count", default=0)

    plugins = subparsers.add_parser("plugins", help="list language plugins")
    plugins.add_argument("-v", "--verbose", action="count", default=0)

    modes = subparsers.add_parser("modes", help="list obfuscation presets")
    modes.add_argument("-v", "--verbose", action="count", default=0)

    gui = subparsers.add_parser("gui", help="launch the desktop GUI")
    gui.add_argument("-v", "--verbose", action="count", default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", 0) > 1 else logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )

    if args.command == "plugins":
        return _list_plugins()
    if args.command == "modes":
        return _list_modes()
    if args.command == "gui":
        return _gui()
    if args.command == "obfuscate":
        return _obfuscate(args)
    parser.error(f"unknown command {args.command!r}")
    return 2


def _list_modes() -> int:
    for name in mode_names():
        preset = get_mode(name)
        print(f"{name:12} {preset.title}")
        print(f"{'':12} passes: {', '.join(preset.passes)}")
        print(f"{'':12} {preset.description}")
        print(f"{'':12} risk:   {preset.risk}")
    return 0


def _gui() -> int:
    try:
        from .gui import main as gui_main
    except ImportError as exc:  # pragma: no cover - depends on the interpreter
        logging.error("the GUI needs Tkinter: %s", exc)
        return 1
    try:
        return gui_main()
    except Exception as exc:  # pragma: no cover - display errors
        logging.error("cannot start the GUI: %s", exc)
        return 1


def _list_plugins() -> int:
    descriptions = default_registry().describe()
    for item in descriptions:
        status = "ready" if item.supported else "unsupported"
        print(f"{item.language:12} {status:12} {item.display_name}")
        print(f"{'':12} extensions: {', '.join(item.extensions)}")
        print(f"{'':12} passes:     {', '.join(item.capabilities) or '-'}")
        if item.reason:
            print(f"{'':12} reason:     {item.reason}")
    return 0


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
                raise ProteusError("--passes must contain at least one pass")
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

    print(f"mode:    {config.mode or '<custom>'}")
    print(f"seed:    {result.seed}")
    print(f"mapping: {result.mapping_path or '<in-memory>'}")
    print(f"files:   {len(result.files)}")
    if result.dry_run:
        print("dry run: no files written")
    if result.errors:
        print(f"errors:  {len(result.errors)}")
        for path, message in result.errors:
            print(f"  {path}: {message}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
