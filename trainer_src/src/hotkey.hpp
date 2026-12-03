#pragma once

// 呼出热键：存在 HKCU\Software\VictoryMenu\MenuKey（REG_DWORD）。
// 启动器的「呼出热键」下拉写这个值，菜单线程每秒读一次，改完不用重开游戏。
// 2.1.0 起是系统级全局热键：RegisterHotKey 为主，GetAsyncKeyState 兜底，
// 不再要求游戏在前台。

namespace hotkey {

constexpr int kDefaultKey = 0x24; // VK_HOME

// 支持的键：修饰键不用，只要一个能被 GetAsyncKeyState 读到的普通键。
[[nodiscard]] bool supported(int virtual_key) noexcept;

[[nodiscard]] int load() noexcept;
bool store(int virtual_key) noexcept;

// 界面展示用的键名（Home / F8 / Insert …），始终返回非空。
[[nodiscard]] const char* name(int virtual_key) noexcept;
[[nodiscard]] const wchar_t* wide_name(int virtual_key) noexcept;

} // namespace hotkey
