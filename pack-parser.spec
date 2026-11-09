# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one-file Windows app with the camera icon.

Build:  py -3.12 -m PyInstaller --noconfirm pack-parser.spec
Output: dist/Pack Parser.exe
"""

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("packparser/resources/pack-parser.ico", "packparser/resources"),
        ("packparser/schemas/schema.json", "packparser/schemas"),
        ("guide.txt", "."),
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
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="packparser/resources/pack-parser.ico",
)
