# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone console CLI (dist/ProteusCLI.exe)."""

from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).parent
SRC = PROJECT_ROOT / "src"
BRIDGE = PROJECT_ROOT / "bridge"
NODE = PROJECT_ROOT / "packaging" / "vendor" / "node"

hiddenimports = [
    "proteus.cli",
    "proteus.gui",
    "proteus.plugins.python.plugin",
    "proteus.plugins.javascript.plugin",
    "proteus.plugins.java.plugin",
    "proteus.plugins.csharp.plugin",
]

datas = []
if BRIDGE.is_dir():
    datas.append((str(BRIDGE), "bridge"))
if NODE.is_dir():
    datas.append((str(NODE), "node"))

a = Analysis(
    [str(PROJECT_ROOT / "packaging" / "cli_entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ProteusCLI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
