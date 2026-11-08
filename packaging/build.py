"""Build the standalone Proteus executables on Windows, macOS, or Linux.

Typical use from the repository root::

    python packaging/build.py

The driver performs every step the release artifacts need:

1. build the optional Roslyn C# bridge when the .NET SDK is available;
2. vendor the Node.js runtime so the JavaScript plugin is self-contained;
3. run the test suite (unless ``--skip-tests`` is given);
4. run PyInstaller for the GUI and CLI specs;
5. print the resulting executable paths and sizes.

PyInstaller must be installed in the active environment.  Everything else is
optional: a missing .NET SDK only disables C#, and a missing Node.js only
disables string/local obfuscation for JavaScript at runtime.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SPECS = {
    "gui": ROOT / "packaging" / "Proteus.spec",
    "cli": ROOT / "packaging" / "ProteusCLI.spec",
}
CSHARP_PROJECT = ROOT / "bridge" / "csharp" / "Proteus.CSharpObfuscator.csproj"
CSHARP_OUTPUT = ROOT / "bridge" / "csharp" / "bin"


def executable_name(base: str) -> str:
    return f"{base}.exe" if os.name == "nt" else base


def run(command: list[str], *, cwd: Path = ROOT) -> int:
    printable = " ".join(command)
    print(f"+ {printable}", flush=True)
    return subprocess.call(command, cwd=str(cwd))


def _dotnet() -> str | None:
    return shutil.which("dotnet") or shutil.which("dotnet.exe")


def _roslyn_dir(dotnet: str) -> Path | None:
    completed = subprocess.run(
        [dotnet, "--list-sdks"],
        capture_output=True,
        text=True,
        check=False,
    )
    candidates: list[Path] = []
    for line in completed.stdout.splitlines():
        match = re.match(r"^(\S+)\s+\[(.+)\]$", line.strip())
        if not match:
            continue
        version, root = match.groups()
        candidate = Path(root) / version / "Roslyn" / "bincore"
        if (candidate / "Microsoft.CodeAnalysis.CSharp.dll").is_file():
            candidates.append(candidate)
    return candidates[-1] if candidates else None


def build_csharp() -> bool:
    dotnet = _dotnet()
    if dotnet is None:
        print("C#: dotnet not found, skipping the Roslyn bridge.")
        return False
    if not CSHARP_PROJECT.is_file():
        print("C#: project not found, skipping the Roslyn bridge.")
        return False
    roslyn = _roslyn_dir(dotnet)
    if roslyn is None:
        print("C#: Roslyn assemblies not found in the SDK, skipping.")
        return False
    code = run(
        [
            dotnet,
            "build",
            str(CSHARP_PROJECT),
            "-c",
            "Release",
            f"-p:RoslynDir={roslyn}",
            "-o",
            str(CSHARP_OUTPUT),
            "--nologo",
        ]
    )
    if code != 0:
        raise SystemExit("C#: Roslyn bridge build failed")
    print(f"C#: bridge built at {CSHARP_OUTPUT}")
    return True


def bundle_node() -> None:
    code = run([sys.executable, str(ROOT / "packaging" / "bundle_node.py")])
    if code != 0:
        print("Node.js: runtime not bundled; JavaScript builds will use PATH.")


def run_tests() -> None:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get(
        "PYTHONPATH", ""
    )
    print("+ python -m unittest discover -s tests -v", flush=True)
    code = subprocess.call(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=str(ROOT),
        env=environment,
    )
    if code != 0:
        raise SystemExit("tests failed; executables were not built")


def build(targets: list[str]) -> list[Path]:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        raise SystemExit(
            "PyInstaller is not installed; run 'python -m pip install pyinstaller'"
        ) from None

    outputs: list[Path] = []
    for target in targets:
        code = run(
            [
                sys.executable,
                "-m",
                "PyInstaller",
                "--noconfirm",
                "--clean",
                str(SPECS[target]),
            ]
        )
        if code != 0:
            raise SystemExit(f"PyInstaller failed for {target}")
        base = "Proteus" if target == "gui" else "ProteusCLI"
        output = DIST / executable_name(base)
        outputs.append(output)
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only",
        choices=("gui", "cli", "both"),
        default="both",
        help="which executable to build (default: both)",
    )
    parser.add_argument(
        "--skip-tests", action="store_true", help="do not run the test suite"
    )
    parser.add_argument(
        "--no-node", action="store_true", help="do not vendor the Node.js runtime"
    )
    parser.add_argument(
        "--no-csharp", action="store_true", help="do not build the Roslyn bridge"
    )
    args = parser.parse_args(argv)

    if not args.no_csharp:
        build_csharp()
    if not args.no_node:
        bundle_node()
    if not args.skip_tests:
        run_tests()

    targets = ["gui", "cli"] if args.only == "both" else [args.only]
    outputs = build(targets)

    print("\nBuild complete:")
    for output in outputs:
        if output.is_file():
            print(f"  {output}  ({output.stat().st_size:,} bytes)")
        else:  # pragma: no cover - PyInstaller should always produce these
            print(f"  {output}  (missing)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
