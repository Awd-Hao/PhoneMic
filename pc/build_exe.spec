# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成 PhoneMic.exe（含 PortAudio，无需另装任何运行库）。

用法：
    pyinstaller --clean --noconfirm build_exe.spec
产物：
    dist/PhoneMic/PhoneMic.exe
"""

import os
from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = os.path.abspath(os.getcwd())
ASSETS = os.path.join(ROOT, "assets")

# sounddevice 的 portaudio DLL 必须一起打包，否则运行时报 "PortAudio library not found"。
# 注意：DLL 在 _sounddevice_data 包里，sounddevice 本身是单文件模块（不是包），
# 所以只收集 _sounddevice_data，避免 PyInstaller 打出无用的 warning。
binaries = collect_dynamic_libs("_sounddevice_data")

datas = []
manifest = os.path.join(ASSETS, "phonemic.manifest")
if os.path.exists(manifest):
    datas.append((manifest, "."))

a = Analysis(
    ["main.py"],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "phonemic",
        "phonemic.gui",
        "phonemic.engine",
        "phonemic.net_rx",
        "phonemic.audio_out",
        "phonemic.protocol",
        "phonemic.vbcable",
        "sounddevice",
        "numpy",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 明显用不到的大件，减体积
        "matplotlib", "scipy", "pandas", "PIL", "PyQt5", "PySide2",
        "tkinter.test", "test", "unittest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PhoneMic",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI 程序，不弹黑窗；--headless 模式仍可写日志到文件
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ASSETS, "icon.ico") if os.path.exists(os.path.join(ASSETS, "icon.ico")) else None,
    manifest=manifest if os.path.exists(manifest) else None,
    uac_admin=True,         # 与 manifest 里的 requireAdministrator 一致
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PhoneMic",
)
