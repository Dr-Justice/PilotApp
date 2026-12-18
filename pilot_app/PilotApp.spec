# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['companion.py'],
    pathex=[],
    binaries=[],
    datas=[('proto', 'proto'), ('generated', 'generated'), ('assets', 'assets')],
    hiddenimports=['grpc', 'grpc._cython', 'google.protobuf', 'psutil', 'pyperclip'],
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
    [],
    exclude_binaries=True,
    name='PilotApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['D:/RR-Pilot-Build/pilot_handoff/pilot_app/assets/pilot_app.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PilotApp',
)
