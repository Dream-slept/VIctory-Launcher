# -*- mode: python ; coding: utf-8 -*-
# V1.9.20：与官方 1.4.3 源码对差；F1 路径/毒键、FSR3 帧生成、TEXTURE_ROOM、
# CPU 池、HAGS 提示、cid 机器绑定与在线设备口径。
# python -m PyInstaller victory_v119.spec --noconfirm --clean
# 输出 dist\victory_v119.exe

# 便携包用的打包配置，build_portable.ps1 会把下面这行的 STAGE 改成实际路径。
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
    a.binaries,
    a.datas,
    [],
    name='victory_v119',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['D3D12Core.dll', 'd3d12SDKLayers.dll', 'victory.exe',
                 'sl.interposer.dll', 'sl.common.dll', 'sl.dlss.dll', 'sl.dlss_g.dll',
                 'sl.reflex.dll', 'sl.pcl.dll', 'nvngx_dlss.dll', 'nvngx_dlssg.dll',
                 'amd_fidelityfx_loader_dx12.dll',
                 'amd_fidelityfx_framegeneration_dx12.dll',
                 'libxess_fg.dll', 'libxell.dll', 'MFGUnlocker.dll',
                 'victorymenu-cli.exe', 'victorymenu.dll'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[p for p in (os.path.join(SPECPATH, 'assets', 'app.ico'),) if os.path.exists(p)],
)
