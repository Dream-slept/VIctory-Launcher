# -*- mode: python ; coding: utf-8 -*-
# 目录版打包配置：不用每次启动都自解压。
# BUILD_STAGE 在 SOURCE 隔壁，按 spec 自己的位置算，换目录也不用改。
import os
STAGE = os.path.abspath(os.path.join(SPECPATH, '..', 'BUILD_STAGE'))

def _opt(src, dest):
    """BUILD_STAGE 里没有的东西直接跳过，缺资源也能出一版能跑的 exe。"""
    return (src, dest) if os.path.exists(src) else None



a = Analysis(
    ['ui_app.py'],
    pathex=[],
    binaries=[],
    datas=[d for d in (
        _opt(STAGE + r'\assets', 'assets'),
        _opt(STAGE + r'\payload_bin', 'payload_bin'),
        _opt(STAGE + r'\version.json', '.'),
        _opt(STAGE + r'\launcher_update.json', '.'),
        _opt(STAGE + r'\THIRD_PARTY_LICENSES.md', '.'),
        # Python 3.14 的 Tk 9 数据在 zipfs 里，PyInstaller 自带的 TclTkInfo
        # 找不到；显式按运行时钩子认的目录名塞进去，否则 exe 启动会报
        # Tcl data directory not found。
        _opt(STAGE + r'\..\SOURCE\tcl9_data\tcl_library', '_tcl_data'),
        _opt(STAGE + r'\..\SOURCE\tcl9_data\tk_library', '_tk_data'),
    ) if d],
    hiddenimports=['tray_icon', 'hwcheck', 'victory_launcher', 'state_store',
                   'fg_support', 'nvidia_fg', 'envcheck', 'game_key_prompts',
                   'save_library', 'save_watch', 'save_mover', 'achievements',
                   'shader_source', 'd3d12_runtime', 'nvidia_sdk_scan', 'fsr_scan',
                   'graphics_guard', 'global_hotkey', 'mouse_unlock',
                   'download_progress', 'download_manager', 'exclusivity',
                   'xess_runtime', 'hardware_autoconfig', 'hardware_identity',
                   'play_log_diag', 'pagefile_setup', 'nvidia_sdk_install',
                   'trainer_bridge', 'power_plan', 'game_state', 'victory_compat',
                   'key_bindings', 'image_compat', 'amd_fsr_install', 'remote_zip'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'matplotlib', 'scipy', 'pandas', 'PyQt5', 'PySide2', 'IPython',
              'pytest', 'setuptools', 'pip', 'wheel', 'tkinter.test', 'unittest',
              'test', 'pydoc_data'],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='VIctory启动器',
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
    icon=[p for p in (os.path.join(SPECPATH, 'assets', 'app.ico'),) if os.path.exists(p)],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='VIctory启动器',
)
