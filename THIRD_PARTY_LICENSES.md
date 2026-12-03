第三方开源说明

Pumo-Ayla / series-relay-launcher

作者：璞墨Ayla（Pumo-Ayla）
项目：https://github.com/Pumo-Ayla/series-relay-launcher
许可证：Creative Commons Attribution-NonCommercial 4.0 International（CC BY-NC 4.0）
许可证全文：assets/series-relay-launcher-LICENSE.txt

本项目在以下实现里借鉴了 series-relay-launcher 的代码思路与数据结构，保留作者署名与非商业许可说明：

一是 game_key_prompts.py，data.rpf 内 Scaleform platform_xbsx.input_icons 的按钮图标与文字提示修补、zlib 槽回写、硬链接会话与补丁缓存。
二是 save_library.py，多槽存档库、SARC 容器与 manifest 解析、ZIP 导入导出、切槽前备份。
三是 achievements.py，GtaViAchievements.tsv 目录、成就日志解析与进度合并。
四是 envcheck.py，按组件组检查游戏、运行库、数据和组件完整性，以及只补缺失、建目录、回收临时文件的安全修复边界。

感谢璞墨Ayla大佬的开源，本启动器借鉴了其代码思路。

说明：本项目不是 series-relay-launcher 的官方分支，也不代表原作者对本站改动的认可。如再分发，请同时保留本说明、作者署名、项目链接和 CC BY-NC 4.0 许可证全文，并遵守非商业使用条件。

VIctory-NVIDIA 1.4.3（内置 RTX 调优版）

组件：bin/nvidia/victory.exe、bin/nvidia/D3D12/D3D12Core.dll
许可证：GNU General Public License v3.0，全文见 bin/nvidia/LICENSE-GPLv3.txt
来源：用户提供的 VIctory-NVIDIA-1.4.3 构建产物。本启动器只把它作为独立进程随包分发，不修改其源码。
如再分发该 GPLv3 组件，请同时提供对应源码或有效的源码获取方式，并保留本说明与许可证全文。

Victory 修改器（内置修改器）

组件：bin/trainer/victorymenu-cli.exe、bin/trainer/victorymenu.dll
许可证：MIT License，全文见 bin/trainer/LICENSE。Dear ImGui、MinHook、Lua 5.4 的许可证同在 bin/trainer 目录。
来源：项目自有的 trainer_src 源码，本启动器只随包分发已编译产物与示例脚本，不修改游戏 exe，也不改存档。
说明：修改器仅用于单机模式，使用前请自行确认游戏许可与平台规则。

NVIDIA Streamline / DLSS（自备组件）

组件：bin/nvidia/nvidia-sdk/Streamline/bin/x64 下的 DLL
许可证：该目录下的 license.txt 与各 DLL 附带的 license.txt
版权归 NVIDIA 所有。源码包不带这些 DLL，需要时自己放进对应目录，启动器只负责调用，不修改 DLL。

AMD FidelityFX FSR3（自备组件）

组件：amd_fidelityfx_loader_dx12.dll、amd_fidelityfx_framegeneration_dx12.dll
许可证：以 AMD FidelityFX SDK 的许可证为准，下载脚本会尝试保存 amd-fidelityfx-license.md
来源：AMD GPUOpen FidelityFX SDK 的 signedbin 目录，两个 DLL 的 SHA-256 由 assets/scripts/get-amd-fsr.ps1 固定校验。
