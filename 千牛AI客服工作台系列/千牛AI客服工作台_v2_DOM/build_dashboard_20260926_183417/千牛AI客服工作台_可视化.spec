# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['F:\\workspace\\千牛AI客服工作台_v2_DOM\\run_dashboard.py'],
    pathex=[],
    binaries=[],
    datas=[('F:\\workspace\\千牛AI客服工作台_v2_DOM\\data', 'data'), ('F:\\workspace\\千牛AI客服工作台_v2_DOM\\app', 'app')],
    hiddenimports=[],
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
    name='千牛AI客服工作台_可视化',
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
