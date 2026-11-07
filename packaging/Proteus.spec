# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone windowed GUI (dist/Proteus.exe).

The Babel bridge is copied as data so the JavaScript plugin works without a
source checkout.  Node.js itself is still an external runtime requirement.
"""

from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).parent
SRC = PROJECT_ROOT / "src"
BRIDGE = PROJECT_ROOT / "bridge"

hiddenimports = [
    "proteus.gui",
    "proteus.plugins.python.plugin",
    "proteus.plugins.javascript.plugin",
    "proteus.plugins.java.plugin",
    "proteus.plugins.csharp.plugin",
]

a = Analysis(
    [str(PROJECT_ROOT / "packaging" / "gui_entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[(str(BRIDGE), "bridge")] if BRIDGE.is_dir() else [],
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
    name="Proteus",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
