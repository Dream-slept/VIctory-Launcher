#pragma once

#include <windows.h>
#include <filesystem>
#include <string>
#include <vector>

namespace victory_windows {

struct Target {
    DWORD pid{};
    HWND window{};
    std::wstring path;
    std::wstring title;
    LONG64 area{};
};

inline std::wstring process_path(HANDLE process) {
    std::wstring path(32768, L'\0');
    DWORD size = static_cast<DWORD>(path.size());
    if (!QueryFullProcessImageNameW(process, 0, path.data(), &size)) return {};
    path.resize(size);
    return path;
}

inline bool expected_runner(const std::wstring& path) {
    auto name = std::filesystem::path(path).filename().wstring();
    for (auto& c : name) {
        if (c >= L'A' && c <= L'Z') c += L'a' - L'A';
    }
    if (!name.ends_with(L".exe")) return false;
    if (name.starts_with(L"victory")) return true;
    // 2.1.0：移植层/不同打包名（现场日志 game_scarlett_master.exe，以及
    // Americas/sga 变体）也要能挂载，不能只认 victory*.exe。
    return name.starts_with(L"game_scarlett") || name.starts_with(L"americas") ||
           name.starts_with(L"gta6") || name.starts_with(L"sga");
}

inline BOOL CALLBACK collect_window(HWND window, LPARAM param) {
    // 全屏/无边框游戏可能没有标题，也可能带 owner；只按“可见 + 有面积 +
    // 进程路径属于游戏”筛选，避免现场那种 list 能看到、attach 却说没有窗口。
    if (!IsWindowVisible(window)) return TRUE;

    DWORD pid{};
    GetWindowThreadProcessId(window, &pid);
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return TRUE;
    const auto path = process_path(process);
    CloseHandle(process);
    if (!expected_runner(path)) return TRUE;

    wchar_t title[512]{};
    GetWindowTextW(window, title, 512);
    RECT bounds{};
    if (!GetClientRect(window, &bounds) || bounds.right <= 0 || bounds.bottom <= 0) return TRUE;
    const auto area = static_cast<LONG64>(bounds.right) * bounds.bottom;
    auto& targets = *reinterpret_cast<std::vector<Target>*>(param);
    for (auto& existing : targets) {
        if (existing.pid != pid) continue;
        if (existing.area < area) existing = Target{pid, window, path, title, area};
        return TRUE;
    }
    targets.push_back(Target{pid, window, path, title, area});
    return TRUE;
}

inline std::vector<Target> find_targets() {
    std::vector<Target> targets;
    EnumWindows(collect_window, reinterpret_cast<LPARAM>(&targets));
    return targets;
}

} // namespace victory_windows
