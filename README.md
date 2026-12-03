# VIctory Launcher 6.6.6

Portable GTA6 / Leonida launcher for Windows. Tkinter UI, no installer, local-first.

GTA6 / Leonida 便携启动器，Tkinter 界面，免安装，数据只存本机。

[中文](#中文) | [English](#english)

---

## 中文

### 概述

VIctory Launcher 是 GTA6 / Leonida 的 Windows 便携启动器。单机版负责游戏启动、修改器挂载、画质与运行库配置、环境检查、本地存档和成就读取，不包含账号、云存档、排行榜或自建服务端。

### 组件

| 模块 | 功能 |
| --- | --- |
| `ui_app.py` | 主窗口与页面：启动、修改器、画质、环境、存档、成就、键位、设置。 |
| `victory_launcher.py` | 核心库：路径解析、PE 校验、运行时选择、存档与键位。 |
| `d3d12_runtime.py` | 按运行时导出匹配并安装 D3D12 Agility 版本。 |
| `fg_support.py` | 插帧检测与 Windows 10 兼容处理，含 AFMF 2。 |
| `nvidia_fg.py` | RTX 20/30 的 DLSS-G 兼容层。 |
| `nvidia_sdk_install.py` | NVIDIA Streamline / DLSS 组件安装。 |
| `amd_fsr_install.py` | AMD FidelityFX FSR 组件安装。 |
| `xess_runtime.py` | Intel XeSS 运行库安装与校验。 |
| `hwcheck.py` | CPU、GPU、内存与系统版本检查。 |
| `envcheck.py` | 游戏目录、运行库、D3D12 与存档目录的深度检查及修复。 |
| `power_plan.py` | 电源计划切换。 |
| `pagefile_setup.py` | 页面文件大小检查与设置。 |
| `save_library.py` | 本地多槽存档库，支持导入、导出、切换与备份。 |
| `save_mover.py` | 存档目录搬家。 |
| `save_watch.py` | 存档目录变动监听。 |
| `achievements.py` | 本地成就数据解析与完成度统计。 |
| `game_key_prompts.py` | 手柄键帽与按钮提示修补。 |
| `key_bindings.py` | 键位映射与冲突检查。 |
| `trainer_bridge.py` | 修改器挂载、卸载与进程通信。 |
| `trainer_src/` | Victory 修改器 C++ / Lua 源码。 |
| `play_stats.py` | 游戏时长与启动次数统计。 |
| `play_log_diag.py` | 运行日志诊断与安全档建议。 |
| `hardware_identity.py` | CPU / GPU 型号归一。 |
| `graphics_guard.py` | 画质与性能选项冲突检查。 |
| `exclusivity.py` | 画质选项互斥规则表。 |
| `global_hotkey.py` | 全局热键注册。 |
| `mouse_unlock.py` | 多显示器场景的鼠标解锁。 |
| `tray_icon.py` | 系统托盘图标与菜单。 |
| `download_manager.py` | 组件包下载、重试与 SHA256 校验。 |
| `download_progress.py` | 下载进度模型。 |
| `remote_zip.py` | 按需读取远端 ZIP 条目。 |
| `assets/` | 图标、清单、成就表、种子档案与运行时脚本。 |
| `tests/` | pytest 用例。 |
| `tools/` | 开发、打包与发布校验脚本。 |
| `victory_v119*.spec` | PyInstaller 单文件、目录与便携包配置。 |
| `build_portable.ps1` | 便携包构建脚本。 |

### 运行

需要 Windows 10/11 x64、Python 3.13 或 3.14，并带 tkinter 与 Tcl/Tk 9。

```
python ui_app.py
```

仓库不含 `bin/` 运行时，完整可运行包见 Release。首次运行生成 `config.json` 与 `keymap.json`，游戏时长写入 `logs/playtime.json`。

### 运行库

- `bin/nvidia/victory.exe`：默认 RTX 调优版运行时，GPLv3，许可证见同目录 `LICENSE-GPLv3.txt`
- `bin/victory.exe`：FOX 层运行时
- `bin/leonida.exe`：Leonida 重写运行时
- `bin/D3D12/`、`bin/nvidia/D3D12/`：D3D12Core.dll 与 d3d12SDKLayers.dll
- `assets/game_dlls/`：游戏缺失的 VC/DLL
- `payload/*.zip`：可选组件包，含 d3d12-all、nvidia-sdk、fidelityfx、xess_runtime、mfg_unlocker

### 构建

```
pyinstaller victory_v119.spec
pyinstaller victory_v119_onedir.spec
powershell -File build_portable.ps1
```

spec 的 `STAGE` 指向 `../BUILD_STAGE`，缺失资源会跳过。

### 测试

```
python -m pytest tests -q
```

### 许可

第三方组件许可见 `THIRD_PARTY_LICENSES.md`，修改器部分见 `trainer_src/LICENSE`。

---

## English

### Overview

VIctory Launcher is a portable Windows launcher for GTA6 / Leonida. The standalone build handles game launch, trainer attach, graphics and runtime configuration, environment checks, local saves, and achievements. It has no accounts, cloud saves, leaderboards, or self-hosted backend.

### Components

| Module | Function |
| --- | --- |
| `ui_app.py` | Main window and pages: launch, trainer, graphics, environment, saves, achievements, keys, settings. |
| `victory_launcher.py` | Core library: path resolution, PE checks, runtime selection, saves, key bindings. |
| `d3d12_runtime.py` | Matches and installs the D3D12 Agility version required by the runtime exports. |
| `fg_support.py` | Frame-generation detection and Windows 10 compatibility, including AFMF 2. |
| `nvidia_fg.py` | DLSS-G compatibility layer for RTX 20/30. |
| `nvidia_sdk_install.py` | Installs NVIDIA Streamline / DLSS components. |
| `amd_fsr_install.py` | Installs AMD FidelityFX FSR components. |
| `xess_runtime.py` | Installs and verifies the Intel XeSS runtime. |
| `hwcheck.py` | CPU, GPU, memory and OS checks. |
| `envcheck.py` | Deep checks and repairs for game files, runtimes, D3D12 and save folders. |
| `power_plan.py` | Power plan switching. |
| `pagefile_setup.py` | Pagefile sizing and setup. |
| `save_library.py` | Multi-slot local save library with import, export, switch and backup. |
| `save_mover.py` | Moves save data between roots. |
| `save_watch.py` | Watches save directory changes. |
| `achievements.py` | Parses local achievement data and progress. |
| `game_key_prompts.py` | Patches gamepad button prompts. |
| `key_bindings.py` | Key mapping and conflict checks. |
| `trainer_bridge.py` | Trainer attach, detach and inter-process communication. |
| `trainer_src/` | Victory trainer source in C++ / Lua. |
| `play_stats.py` | Playtime and launch counters. |
| `play_log_diag.py` | Runtime log diagnostics and safe-profile suggestions. |
| `hardware_identity.py` | Normalizes CPU / GPU model names. |
| `graphics_guard.py` | Graphics and performance option conflict checks. |
| `exclusivity.py` | Exclusivity rules for graphics options. |
| `global_hotkey.py` | Global hotkey registration. |
| `mouse_unlock.py` | Mouse unlock for multi-monitor setups. |
| `tray_icon.py` | System tray icon and menu. |
| `download_manager.py` | Component downloads with retries and SHA256 checks. |
| `download_progress.py` | Download progress model. |
| `remote_zip.py` | Reads remote ZIP entries on demand. |
| `assets/` | Icons, manifests, achievement table, seed profile and runtime scripts. |
| `tests/` | Pytest suite. |
| `tools/` | Development, packaging and release checks. |
| `victory_v119*.spec` | PyInstaller onefile, onedir and portable configs. |
| `build_portable.ps1` | Portable build script. |

### Run

Windows 10/11 x64, Python 3.13 or 3.14 with tkinter and Tcl/Tk 9.

```
python ui_app.py
```

The repository does not ship the `bin/` runtime. See Releases for the runnable package. First launch creates `config.json` and `keymap.json`; playtime is written to `logs/playtime.json`.

### Runtime files

- `bin/nvidia/victory.exe`: default RTX-tuned runtime, GPLv3, license in `LICENSE-GPLv3.txt`
- `bin/victory.exe`: FOX-layer runtime
- `bin/leonida.exe`: Leonida runtime
- `bin/D3D12/`, `bin/nvidia/D3D12/`: D3D12Core.dll and d3d12SDKLayers.dll
- `assets/game_dlls/`: missing VC/DLL files for the game
- `payload/*.zip`: optional components: d3d12-all, nvidia-sdk, fidelityfx, xess_runtime, mfg_unlocker

### Build

```
pyinstaller victory_v119.spec
pyinstaller victory_v119_onedir.spec
powershell -File build_portable.ps1
```

`STAGE` in the spec points to `../BUILD_STAGE`; missing resources are skipped.

### Test

```
python -m pytest tests -q
```

### License

Third-party licenses are listed in `THIRD_PARTY_LICENSES.md`; trainer licenses are in `trainer_src/LICENSE`.
