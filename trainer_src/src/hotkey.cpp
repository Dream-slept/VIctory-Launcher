#include "hotkey.hpp"

#include <Windows.h>

namespace hotkey {
namespace {

constexpr wchar_t kKeyPath[] = L"Software\\VictoryMenu";
constexpr wchar_t kValueName[] = L"MenuKey";

} // namespace

bool supported(int virtual_key) noexcept {
    switch (virtual_key) {
        case VK_HOME:
        case VK_END:
        case VK_INSERT:
        case VK_DELETE:
        case VK_PRIOR:   // PageUp
        case VK_NEXT:    // PageDown
        case VK_OEM_3:   // `
        case VK_F6:
        case VK_F7:
        case VK_F8:
        case VK_F9:
        case VK_F10:
        case VK_F11:
        case VK_F12:
            return true;
        default:
            return false;
    }
}

int load() noexcept {
    DWORD value{};
    DWORD size = sizeof(value);
    if (RegGetValueW(HKEY_CURRENT_USER, kKeyPath, kValueName, RRF_RT_REG_DWORD,
            nullptr, &value, &size) == ERROR_SUCCESS) {
        const int key = static_cast<int>(value);
        if (supported(key)) return key;
    }
    return kDefaultKey;
}

bool store(int virtual_key) noexcept {
    if (!supported(virtual_key)) return false;
    const DWORD value = static_cast<DWORD>(virtual_key);
    return RegSetKeyValueW(HKEY_CURRENT_USER, kKeyPath, kValueName, REG_DWORD,
        &value, sizeof(value)) == ERROR_SUCCESS;
}

const char* name(int virtual_key) noexcept {
    switch (virtual_key) {
        case VK_HOME: return "Home";
        case VK_END: return "End";
        case VK_INSERT: return "Insert";
        case VK_DELETE: return "Delete";
        case VK_PRIOR: return "PageUp";
        case VK_NEXT: return "PageDown";
        case VK_OEM_3: return "`";
        case VK_F6: return "F6";
        case VK_F7: return "F7";
        case VK_F8: return "F8";
        case VK_F9: return "F9";
        case VK_F10: return "F10";
        case VK_F11: return "F11";
        case VK_F12: return "F12";
        default: return "Home";
    }
}

const wchar_t* wide_name(int virtual_key) noexcept {
    switch (virtual_key) {
        case VK_HOME: return L"Home";
        case VK_END: return L"End";
        case VK_INSERT: return L"Insert";
        case VK_DELETE: return L"Delete";
        case VK_PRIOR: return L"PageUp";
        case VK_NEXT: return L"PageDown";
        case VK_OEM_3: return L"`";
        case VK_F6: return L"F6";
        case VK_F7: return L"F7";
        case VK_F8: return L"F8";
        case VK_F9: return L"F9";
        case VK_F10: return L"F10";
        case VK_F11: return L"F11";
        case VK_F12: return L"F12";
        default: return L"Home";
    }
}

} // namespace hotkey
