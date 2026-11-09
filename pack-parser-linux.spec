# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one-file Linux build of the desktop app.

Build on a Linux machine from the repository root:

    ./build-linux.sh

Output: dist/Pack Parser (one executable file).  The Windows build stays in
``pack-parser.spec``; the two specs share the same data files so pack decoding
and MF4 support behave identically on both platforms.
"""

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("packparser/resources/pack-parser.ico", "packparser/resources"),
        ("packparser/resources/pack-parser.png", "packparser/resources"),
        ("packparser/schemas/schema.json", "packparser/schemas"),
    ],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "pytest",
        "IPython",
        "PySide6.QtWebEngineCore",
        "PySide6.QtQuick",
        "PySide6.QtQml",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Pack Parser",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Linux has no separate windowed subsystem; this keeps the option explicit
    # for anyone building the same spec with PyInstaller on macOS/Windows.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
