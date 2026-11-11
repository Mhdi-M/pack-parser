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
        ("guide.txt", "."),
        ("packparser/resources/pack-parser.ico", "packparser/resources"),
        ("packparser/resources/pack-parser.png", "packparser/resources"),
        ("packparser/resources/pack-parser-cover.png", "packparser/resources"),
        ("packparser/resources/guide", "packparser/resources/guide"),
        ("packparser/schemas/schema.json", "packparser/schemas"),
    ],
    hiddenimports=["packparser.sync", "packparser.export_extras", "packparser.kpi", "packparser.event_extract", "packparser.ui.app_api", "packparser.ui.analysis_panel", "packparser.ui.guide_content", "packparser.signs", "packparser.ui.music_notch", "PySide6.QtMultimedia"],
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
