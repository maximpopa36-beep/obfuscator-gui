"""Copy the local Node.js runtime into packaging/vendor for PyInstaller.

Usage (from the project root):

    python packaging/bundle_node.py

The resulting ``packaging/vendor/node/node.exe`` (Windows) or
``packaging/vendor/node/node`` (macOS/Linux) is copied into the one-file
executables, so the JavaScript plugin no longer depends on Node.js being on PATH.
The vendor directory is intentionally ignored by git because the runtime is
large; run this script before building the executables.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path


def main() -> int:
    target_dir = Path(__file__).resolve().parent / "vendor" / "node"
    node = shutil.which("node") or shutil.which("node.exe")
    if node is None:
        print("Node.js was not found on PATH; nothing to bundle.", file=sys.stderr)
        return 1

    source = Path(node).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    if target.resolve() == source:
        print(f"Node is already vendored at {target}")
        return 0

    shutil.copy2(source, target)
    license_file = source.parent / "LICENSE"
    if license_file.is_file():
        shutil.copy2(license_file, target_dir / "LICENSE")

    print(f"Bundled {source} -> {target} ({target.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
