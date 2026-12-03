Victory Trainer

[English](README.md) | 简体中文

GTA VI 单机修改器项目。

victorymenu 是 Windows x64 修改器模块，由启动器（或命令行）挂载到可见游戏窗口所属的 VIctory runner。面板由 DLL 内独立的 Win32/D3D11 窗口绘制，不修改 VIctory 源码，也不替换 VIctory 的 F1/F3 面板。不附带独立加载器窗口，挂载与卸载统一走 victorymenu-cli.exe。

运行

发行包附带「使用说明.txt」，包含各分区的操作步骤与常见问题。[使用说明](使用说明.txt)

用 VIctory 启动器进入单机剧情后，启动器会自动挂载模块；也可以手动执行：

.\victorymenu-cli.exe list
.\victorymenu-cli.exe attach <PID>
.\victorymenu-cli.exe detach <PID>

回到游戏按 Home 打开面板，再按 Home 或 Esc 收起。拖动顶部标题区域可以移动面板。启动器的修改器页只保留 卸载修改器。

模块按 runner 可执行文件名识别 VIctory 窗口。标题显示为 Americas | VIctory 也能被找到；若使用改名的 runner，模块会跳过它。

界面语言

通过加载器的 语言（英文界面为 Language）菜单选择 跟随系统、English 或 简体中文。加载器会立即切换，并为当前 Windows 用户保存选择。游戏内菜单在下次按 Home 打开时应用该设置。

跟随系统读取 Windows 显示语言，系统语言不受支持时使用英语。如果系统没有微软雅黑和宋体，游戏内菜单也会使用英语。语言设置覆盖内置界面，命令行输出、诊断详情和 Lua 脚本文案沿用各自的语言。

内置文案集中在翻译表中，每条文案包含中英文翻译。修改翻译时需保持格式占位符和三个井号后的 ImGui 控件标识一致。[翻译表](src/translations.inc)

当前功能

面板左侧分为 12 个分区，顺序是概览、身法、追缉、资金、定位、车库、投放、军械、天时、成长、扩展、诊断。每个分区只放同一类操作。

· 概览：机体状态与耐力读数；补满机体状态、填满耐力、护甲全部位填充；免伤模式开关；耐力曲线（消耗与回复系数）。
· 身法：抗失衡、隐形、深潜供氧、自由穿行（带速度滑条）。
· 追缉：清空警戒、写入警戒等级、写入警戒上限。
· 资金：直接写余额，或以交易方式分批增资。
· 定位：瞬移到地图标记、定位书签的保存 / 瞬移 / 删除，支持取消与 12 秒超时。
· 车库：整备、点火、熄火、清洗车体、回正车体、能源加满、强化轮胎、增压组件。
· 投放：克隆当前座驾或选预设车型，在正前方 5–30 米投放，可中止。
· 军械：当前武器补弹、弹匣不消耗。
· 天时：写入世界时刻、写入时间流速、写入天候，均提供还原。
· 成长：露西亚 / 杰森的体质、耐力、格斗、专注档位，案底档位与羁绊点数。
· 扩展：加载本地 Lua 脚本，脚本可注册自己的分区并调用 Native。
· 诊断：交流群号、进程 PID、记录文件路径与最近运行记录。

每个按钮的具体步骤见随包的[使用说明](使用说明.txt)。

临时角色及载具开关在菜单隐藏时继续作用于当前实体。关闭、切换实体或卸载时，会在脚本线程请求恢复保存的原设置；脚本线程停滞时可能无法完成，日志会记录该情况。现金和角色进度属于实际变更，不随临时开关恢复。本次源自 PS5 菜单的新增功能已核对 Scarlett 映像并编译，未运行测试、未进行游戏内验证。完整喷漆改装目录尚未接入；车辆生成目前提供少量预设和附近新载具检测，尚非完整车型目录或游戏完成回执。[逆向依据与实现边界](analysis/ps5-feature-port.md) · [车辆生成 IDB 分析](analysis/vehicle-spawn-scarlett.md)

Lua 脚本放在 %LOCALAPPDATA%\VictoryMenu\scripts，每个 .lua 文件可注册一个或多个页签。保存脚本后，在 扩展页面点 重新扫描脚本。

victorymenu.register_tab("我的菜单", function(ui)
    ui.text("单机脚本示例")
    if ui.button("写入日志") then
        victorymenu.log("菜单按钮已点击")
    end
end)

目前脚本控件 API 包含 ui.text、ui.button、ui.checkbox、ui.slider_int 和 ui.separator。周期任务通过 victorymenu.on_tick(interval_ms, callback) 注册，间隔范围为 16 到 60000 毫秒，即使菜单隐藏也会运行。victorymenu.on_event(name, callback) 支持 menu.open 和 menu.close，回调收到事件名参数。

victorymenu.native.invoke(hash, signature, args, callback) 接受 Lua 整数、十进制字符串或 0x 十六进制字符串作为 64 位 Native hash。签名由脚本指定，例如 { args = { "ped", "bool" }, returns = "void" } 对应 { ped, true }。支持 bool、int8/uint8、int16/uint16、int32/uint32、int64/uint64、float、double、pointer、string、guid、ped、entity 和 vector3。整数指针地址可用 Lua 整数或十六进制字符串传入。字符串参数按 NUL 结尾缓冲区地址传递，字符串返回签名按指针地址整数返回。GUID、Ped 和 Entity 的参数与回调结果均使用 { low, high } 数组，下标 1 和 2 分别存放低位和高位的 64 位 Lua 整数。Vector3 使用含三个数字的数组表。每个调用最多占用 32 个 Native 参数槽。

成功入队返回 true, request_id。参数、签名或运行时检查失败时返回 nil, error。异步执行后的回调收到 true, result、true（void 返回）或 false, error。完整示例见 examples/native_invoke.lua。脚本错误会写入日志并停用对应脚本。脚本以 Lua 5.4 源码加载。

Lua 内存接口

victorymenu.memory 提供以下异步接口。提交成功返回 true, request_id，提交失败返回 nil, error。执行失败时回调收到 false, error。

接口：成功回调
find_pattern(module, section, pattern, callback)：callback(true, address)
read(address, type, callback)：callback(true, value)
write(address, type, value, callback)：callback(true)
read(address, "bytes", length, callback)：callback(true, data)
write(address, "bytes", data, callback)：callback(true)

find_pattern 在一个 PE 节的可读区域内查找唯一匹配。模块可以是 "game"（已识别的游戏映像）、"self"（当前进程的主程序）或已加载模块的文件名。节名示例为 ".text"，特征示例为 "48 8B ?? 89"，其中每个 ?? 匹配一个字节。特征最多 256 字节，零匹配和多重匹配会分别报错。

地址使用非零 Lua 整数、十进制字符串或 0x 字符串。类型支持 bool、int8/uint8、int16/uint16、int32/uint32、int64/uint64、float、double 和 pointer。bool 占一个字节，pointer 占八个字节。高位为 1 的 uint64 值在 Lua 中用带符号整数保留原始位。原始字节以可包含 NUL 的 Lua 字符串表示，单次访问 1 到 65536 字节。写入目标须为可写的非执行页面。

扫描在单独的后台线程执行。所有读写请求在内存工作线程按提交顺序执行，回调由 Lua 调度器执行。扫描、读写和 Native 队列各自调度，可以在完成回调里提交下一步。游戏可能同时修改这些数据，多字段读取结果可能来自不同更新时刻。重载会取消旧脚本尚未开始的内存请求并丢弃旧回调，已经开始的写入可能完成。

日志文件保存在 %LOCALAPPDATA%\VictoryMenu\logs\victorymenu-<PID>.log。Native handler 扫描、签名校验、hook 安装、玩家 Native 探测、请求队列和卸载状态都会记录。写文件由 DLL 的日志线程完成，游戏脚本更新点只投递一条内存日志。

Native runtime 按 PE 时间戳和映像大小识别 Scarlett 1.0.2.1，验证 Native stub 与脚本更新签名后才安装 MinHook。Native handler 从映像的 Exception Directory 动态解析。任务队列直接从已 hook 的游戏脚本更新函数消费，避免 TLS 线程指针访问。

本机 game_scarlett_master.exe 的 SHA-256 为 E95020B2FA4A721DB3DF59FDECF75621730AC559D8835252F6C3B658D5A08993。生命读取与恢复、修复载具和补充弹药接口的参数及返回值布局已与此文件核对，实际游戏效果仍待确认。生命功能使用新版 Native 清单中的整数读取接口。[ScriptHookVI Native 适配说明](https://github.com/larpingvibecoder/gta-vi-scripthook/blob/main/docs/natives-database.md) · [GTA VI Native 数据库](https://github.com/OnlyMoisties/gta6-native-db)

无敌、恢复体力和通缉等级 Native hash 均在本机 Xbox 映像的 .text 中唯一命中。公开数据库的 confirmed 标记来自其对应平台，Xbox 上的实际效果仍需逐项验证。无敌已在当前游戏构建中启用。恢复体力和通缉操作调用 SET_PED_STAMINA_FULL_FRACTION(ped, 1.0)、SET_PLAYER_WANTED_LEVEL(ped, 0) 与 SET_MAX_WANTED_LEVEL(level)。[ScriptHookVI Native 适配说明](https://github.com/larpingvibecoder/gta-vi-scripthook/blob/main/docs/natives-database.md) · [GTA VI Native 数据库](https://github.com/OnlyMoisties/gta6-native-db)

构建

GitHub Actions 会在推送到 main、向 main 提交 PR 或手动运行时构建 Windows x64 Release。进入仓库的 Actions → Windows build，打开成功的运行，在 Artifacts 中下载 GTAVI-Master-windows-x64，解压即可取得程序 ZIP。包内包含程序、使用说明、Lua 示例和许可证。自动构建使用 BUILD_TESTING=OFF。

需要 Visual Studio 2022 的 C/C++ 工作负载和 CMake 3.24+。项目固定使用 Lua 5.4.8，CMake 在构建时静态编译 Lua。

cmake -S . -B build -G "Visual Studio 17 2022" -A x64
cmake --build build --config Release --parallel
ctest --test-dir build -C Release --output-on-failure
cmake -S . -B build/victorymenu-package-build -G "Visual Studio 17 2022" -A x64 -DBUILD_TESTING=OFF
cmake --build build/victorymenu-package-build --config Release --parallel
cmake --install build/victorymenu-package-build --config Release --prefix build/victorymenu-release
New-Item -ItemType Directory -Force build/victorymenu-distribution
Copy-Item build/victorymenu-release/victorymenu-cli.exe,build/victorymenu-release/victorymenu.dll,build/victorymenu-release/README.md,build/victorymenu-release/README.zh-CN.md,build/victorymenu-release/LICENSE,build/victorymenu-release/LICENSE-Dear-ImGui.txt,build/victorymenu-release/LICENSE-MinHook.txt,build/victorymenu-release/LICENSE-Lua-5.4.txt build/victorymenu-distribution
New-Item -ItemType Directory -Force build/victorymenu-distribution/examples
Copy-Item build/victorymenu-release/examples/quick_actions.lua build/victorymenu-distribution/examples
Copy-Item build/victorymenu-release/examples/native_invoke.lua,build/victorymenu-release/examples/position_probe.lua build/victorymenu-distribution/examples
把 build/victorymenu-distribution 目录压成 build/victorymenu-x64.zip，覆盖同名文件

Dear ImGui 使用固定版本 v1.92.6，MinHook 使用固定版本 v1.3.4。下载归档 SHA-256 会在配置时校验。若根目录提供 imgui-v1.92.6.tar.gz 和 minhook-v1.3.4.tar.gz 则使用本地归档。发行包附带 MIT 项目许可证，以及 Dear ImGui、MinHook 和 Lua 的许可证。 [项目许可证](LICENSE)

CTest 使用独立的 Win32 测试宿主，验证注入、启动日志、菜单初始隐藏、标题拖动命中区域、控件区域、窗口显示与关闭、卸载日志和重新加载。Home/Esc 需要在真实桌面中游戏获得焦点时验证。实机已验证加载器识别正确 runner、DLL 能进入本机游戏进程，文件日志包含 6818 个 Native handler 与 hook 初始化记录，VIctory 持续响应。
