#include "ipc.hpp"
#include "game_features.hpp"
#include "hotkey.hpp"
#include "i18n.hpp"
#include "logger.hpp"
#include "lua_scripts.hpp"
#include "native_invoker.hpp"
#include "world_features.hpp"
#include "trainer_features.hpp"
#include "player_progress.hpp"
#include "vehicle_spawn.hpp"

#include <d3d11.h>
#include <wrl/client.h>
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <thread>
#if defined(VICTORYMENU_TESTING)
#include <atomic>
#endif

#include <imgui.h>
#include <backends/imgui_impl_dx11.h>
#include <backends/imgui_impl_win32.h>

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND, UINT, WPARAM, LPARAM);

namespace {

using Microsoft::WRL::ComPtr;
using i18n::Text;

// 与启动器同一套配色：BG #0b0e14 / BG2 #121722 / BG3 #1a2130 / 主色 #ff2e88。
namespace palette {
inline const ImVec4 window{0.043f, 0.055f, 0.078f, 1.0f};        // BG
inline const ImVec4 panel{0.071f, 0.090f, 0.133f, 1.0f};         // BG2
inline const ImVec4 sunken{0.102f, 0.129f, 0.188f, 1.0f};        // BG3
inline const ImVec4 sunken_hover{0.133f, 0.169f, 0.239f, 1.0f};
inline const ImVec4 sunken_active{0.169f, 0.212f, 0.290f, 1.0f};
inline const ImVec4 line{0.145f, 0.176f, 0.239f, 1.0f};          // LINE
inline const ImVec4 text{0.910f, 0.933f, 0.988f, 1.0f};          // TXT
inline const ImVec4 dim{0.576f, 0.627f, 0.722f, 1.0f};           // TXT2
inline const ImVec4 faint{0.373f, 0.420f, 0.510f, 1.0f};         // TXT3
inline const ImVec4 accent{1.000f, 0.180f, 0.533f, 1.0f};        // ACCENT
inline const ImVec4 accent_dim{0.702f, 0.129f, 0.376f, 1.0f};
inline const ImVec4 accent_alt{0.486f, 0.361f, 1.000f, 1.0f};    // ACCENT2
inline const ImVec4 button{0.102f, 0.129f, 0.188f, 1.0f};
inline const ImVec4 button_hover{0.137f, 0.173f, 0.243f, 1.0f};
inline const ImVec4 nav_hover{0.086f, 0.106f, 0.157f, 1.0f};
inline const ImVec4 nav_active{0.102f, 0.129f, 0.188f, 1.0f};
inline const ImVec4 good{0.192f, 0.816f, 0.478f, 1.0f};          // GREEN
} // namespace palette

// 侧栏顺序即分区顺序：刻意避开“玩家/属性/载具/武器/地图/世界”那套排列。
constexpr i18n::Text kSections[] = {
    Text::PlayerTab, Text::MobilityTab, Text::HeatTab, Text::FundsTab,
    Text::MapTab, Text::VehicleTab, Text::DeployTab, Text::WeaponsTab,
    Text::WorldTab, Text::AttributesTab, Text::ScriptsTab, Text::SessionTab,
};
constexpr int kSectionCount = static_cast<int>(sizeof(kSections) / sizeof(kSections[0]));

std::string utf8(const std::wstring& text) {
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 1) return {};
    std::string result(static_cast<std::size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, result.data(), size, nullptr, nullptr);
    result.resize(static_cast<std::size_t>(size - 1));
    return result;
}

#if defined(VICTORYMENU_TESTING)
std::atomic<bool> test_visibility_override{};
#endif

// 全局呼出：RegisterHotKey 的 WM_HOTKEY 先落到窗口过程，再由菜单线程消费。
// 这样游戏不在前台、鼠标在别的窗口、甚至启动器盖在上面时也能一次呼出。
constexpr int kHotkeyId = 0x5649; // 'VI'
std::atomic<bool> g_hotkey_hit{false};

LRESULT CALLBACK menu_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message == WM_HOTKEY && static_cast<int>(wparam) == kHotkeyId) {
        g_hotkey_hit.store(true);
        return 0;
    }
#if defined(VICTORYMENU_TESTING)
    // Let the desktop smoke test toggle visibility without stealing the user's focus.
    if (message == WM_APP + 1) {
        const bool visible = !test_visibility_override.load();
        test_visibility_override.store(visible);
        ShowWindow(window, visible ? SW_SHOW : SW_HIDE);
        lua_scripts::emit_event(visible ? "menu.open" : "menu.close");
        return 0;
    }
#endif
    if (message == WM_NCHITTEST) {
        const LRESULT hit = DefWindowProcW(window, message, wparam, lparam);
        if (hit != HTCLIENT) return hit;
        POINT point{
            static_cast<short>(LOWORD(lparam)),
            static_cast<short>(HIWORD(lparam)),
        };
        if (!ScreenToClient(window, &point)) return hit;
        const int drag_height = MulDiv(48, static_cast<int>(GetDpiForWindow(window)),
            USER_DEFAULT_SCREEN_DPI);
        if (point.y >= 0 && point.y < drag_height) return HTCAPTION;
        return hit;
    }
    if (message == WM_SYSCOMMAND && (wparam & 0xfff0) == SC_KEYMENU) return 0;
    if (message == WM_CLOSE) {
        ShowWindow(window, SW_HIDE);
        return 0;
    }
    if (ImGui::GetCurrentContext() && ImGui_ImplWin32_WndProcHandler(window, message, wparam, lparam)) {
        return 1;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

class Menu {
public:
    explicit Menu(HINSTANCE instance) : instance_(instance) {}
    ~Menu() {
        if (hotkey_registered_ && window_) UnregisterHotKey(window_, kHotkeyId);
        trainer_features::set_menu_window(nullptr);
        if (dx11_ready_) ImGui_ImplDX11_Shutdown();
        if (win32_ready_) ImGui_ImplWin32_Shutdown();
        if (context_) ImGui::DestroyContext(context_);
        if (device_context_) device_context_->ClearState();
        if (window_) DestroyWindow(window_);
        if (class_registered_) UnregisterClassW(victory_window_class, instance_);
    }

    bool initialize(HWND game) {
        WNDCLASSW cls{};
        cls.lpfnWndProc = menu_proc;
        cls.hInstance = instance_;
        cls.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        cls.lpszClassName = victory_window_class;
        class_registered_ = RegisterClassW(&cls) != 0;
        if (!class_registered_) return false;

        dpi_scale_ = static_cast<float>(GetDpiForWindow(game)) / USER_DEFAULT_SCREEN_DPI;
        if (dpi_scale_ <= 0) dpi_scale_ = 1.0f;
        width_ = static_cast<int>(792 * dpi_scale_);
        height_ = static_cast<int>(566 * dpi_scale_);
        // 不作为游戏窗口的 owned window：owned 窗口的显隐会让无边框全屏的
        // 标题重新做一次 z-order/全屏切换，表现为画面黑一下或"加载不出来"。
        // 改成独立顶层窗口 + 打开时置顶。
        window_ = CreateWindowExW(WS_EX_TOOLWINDOW, victory_window_class,
            i18n::wide(language_, Text::AppTitle),
            WS_POPUP, 0, 0, width_, height_, nullptr, nullptr, instance_, nullptr);
        if (!window_) return false;

        DXGI_SWAP_CHAIN_DESC desc{};
        desc.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.SampleDesc.Count = 1;
        desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        desc.BufferCount = 2;
        desc.OutputWindow = window_;
        desc.Windowed = TRUE;
        desc.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
        HRESULT result = create_device(D3D_DRIVER_TYPE_HARDWARE, desc);
        if (FAILED(result)) result = create_device(D3D_DRIVER_TYPE_WARP, desc);
        if (FAILED(result)) return false;

        ComPtr<ID3D11Texture2D> buffer;
        if (FAILED(swap_chain_->GetBuffer(0, IID_PPV_ARGS(&buffer))) ||
            FAILED(device_->CreateRenderTargetView(buffer.Get(), nullptr, &target_))) return false;
        ComPtr<IDXGIFactory> factory;
        if (SUCCEEDED(swap_chain_->GetParent(IID_PPV_ARGS(&factory)))) {
            factory->MakeWindowAssociation(window_, DXGI_MWA_NO_ALT_ENTER | DXGI_MWA_NO_WINDOW_CHANGES);
        }

        IMGUI_CHECKVERSION();
        context_ = ImGui::CreateContext();
        auto& io = ImGui::GetIO();
        io.IniFilename = nullptr;
        io.LogFilename = nullptr;
        io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
        std::wstring windows_directory(MAX_PATH, L'\0');
        const UINT windows_directory_length = GetWindowsDirectoryW(
            windows_directory.data(), static_cast<UINT>(windows_directory.size()));
        if (windows_directory_length > 0 && windows_directory_length < windows_directory.size()) {
            windows_directory.resize(windows_directory_length);
            ImFontConfig font_config{};
            font_config.Flags |= ImFontFlags_NoLoadError;
            for (const auto* file : {L"msyh.ttc", L"simsun.ttc"}) {
                const auto font_path = utf8(windows_directory + L"\\Fonts\\" + file);
                if (io.Fonts->AddFontFromFileTTF(font_path.c_str(), 16.0f, &font_config)) {
                    chinese_font_available_ = true;
                    victory_log::write("Loaded menu font: " + utf8(file));
                    break;
                }
            }
        }
        if (!chinese_font_available_) {
            victory_log::write("No Chinese menu font was found. ImGui will use its default font and English labels.");
        }
        refresh_language();
        hotkey_vk_ = hotkey::load();
        sync_hotkey_registration();
        ImGui::StyleColorsDark();
        auto& style = ImGui::GetStyle();
        style.FontScaleDpi = dpi_scale_;
        style.FontSizeBase = 16.0f;
        // 左侧导航 + 右侧工作区：内边距比默认更松，圆角统一 8，边框细。
        style.WindowPadding = ImVec2(0, 0);
        style.ChildRounding = 8;
        style.ChildBorderSize = 1;
        style.ItemSpacing = ImVec2(9, 10);
        style.FramePadding = ImVec2(10, 6);
        style.FrameRounding = 6;
        style.GrabRounding = 6;
        style.ScrollbarRounding = 6;
        style.SeparatorTextBorderSize = 1;
        style.SeparatorTextPadding = ImVec2(14, 6);
        style.WindowRounding = 0;
        style.WindowBorderSize = 0;
        style.Colors[ImGuiCol_WindowBg] = palette::window;
        style.Colors[ImGuiCol_ChildBg] = palette::panel;
        style.Colors[ImGuiCol_Border] = palette::line;
        style.Colors[ImGuiCol_Text] = palette::text;
        style.Colors[ImGuiCol_TextDisabled] = palette::dim;
        style.Colors[ImGuiCol_FrameBg] = palette::sunken;
        style.Colors[ImGuiCol_FrameBgHovered] = palette::sunken_hover;
        style.Colors[ImGuiCol_FrameBgActive] = palette::sunken_active;
        style.Colors[ImGuiCol_Header] = palette::nav_active;
        style.Colors[ImGuiCol_HeaderHovered] = palette::nav_hover;
        style.Colors[ImGuiCol_HeaderActive] = palette::nav_active;
        style.Colors[ImGuiCol_Button] = palette::button;
        style.Colors[ImGuiCol_ButtonHovered] = palette::button_hover;
        style.Colors[ImGuiCol_ButtonActive] = palette::accent_dim;
        style.Colors[ImGuiCol_CheckMark] = palette::accent;
        style.Colors[ImGuiCol_SliderGrab] = palette::accent_dim;
        style.Colors[ImGuiCol_SliderGrabActive] = palette::accent;
        style.Colors[ImGuiCol_Separator] = palette::line;
        style.Colors[ImGuiCol_PopupBg] = palette::panel;
        style.Colors[ImGuiCol_ScrollbarBg] = palette::window;
        style.Colors[ImGuiCol_ScrollbarGrab] = palette::sunken_active;
        style.ScaleAllSizes(dpi_scale_);
        win32_ready_ = ImGui_ImplWin32_Init(window_);
        dx11_ready_ = win32_ready_ && ImGui_ImplDX11_Init(device_.Get(), device_context_.Get());
        return dx11_ready_;
    }

    void run(HWND game, HANDLE stop) {
        // 游戏满载时普通优先级线程可能几十毫秒才被调度一次，热键反应会发木。
        // 抬一档即可，不影响游戏本身的调度。
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_ABOVE_NORMAL);
        while (true) {
            const bool visible = IsWindowVisible(window_) != FALSE;
            const auto timeout = visible ? 8u : 8u;
            const DWORD wait = MsgWaitForMultipleObjects(1, &stop, FALSE, timeout, QS_ALLINPUT);
            if (wait == WAIT_OBJECT_0 || wait == WAIT_FAILED || !IsWindow(game)) break;
            MSG message{};
            while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
                if (message.message == WM_QUIT) return;
                TranslateMessage(&message);
                DispatchMessageW(&message);
            }
            // 热键每秒从注册表对齐一次：启动器改完设置，游戏里最迟 1 秒生效，
            // 不需要重新注入。
            const ULONGLONG tick = GetTickCount64();
            if (tick >= next_hotkey_check_) {
                hotkey_vk_ = hotkey::load();
                sync_hotkey_registration();
                next_hotkey_check_ = tick + 1000;
            }
            const auto foreground = GetForegroundWindow();
            // 全局热键：RegisterHotKey 的 WM_HOTKEY 优先；万一被别的程序占用，
            // GetAsyncKeyState 的 0x0001 也是全系统边沿，不再要求游戏在前台。
            const bool registered_hit = g_hotkey_hit.exchange(false);
            // 兜底不能再用 0x0001（同一线程里别的调用会把“按过”吃掉），
            // 改成 0x8000 的按下沿：无论前台是谁，按住也算一次。
            const bool down = (GetAsyncKeyState(hotkey_vk_) & 0x8000) != 0;
            const bool polling_hit = down && !hotkey_down_;
            hotkey_down_ = down;
            const bool toggle_pressed = registered_hit || polling_hit ||
                (GetAsyncKeyState(hotkey_vk_) & 0x0001) != 0;
            const bool escape_pressed = (GetAsyncKeyState(VK_ESCAPE) & 0x0001) != 0;

            if (IsWindowVisible(window_)) {
#if defined(VICTORYMENU_TESTING)
                const bool test_override = test_visibility_override.load();
#else
                constexpr bool test_override = false;
#endif
                if (toggle_pressed || (escape_pressed && foreground == window_)) {
                    close(game);
                } else if (!test_override && IsIconic(game)) {
                    // 游戏最小化时面板也不再强行留在屏幕上；用户按热键
                    // 会先把游戏恢复，再显示面板。
                    ShowWindow(window_, SW_HIDE);
                } else if (FAILED(draw())) {
                    break;
                }
            } else if (toggle_pressed) {
                // 游戏最小化时先恢复；不再要求游戏在前台，桌面/浏览器
                // /启动器盖住游戏时按一次热键也要立刻呼出。
                if (IsIconic(game)) ShowWindow(game, SW_RESTORE);
                open(game);
            }
        }
        close(game);
    }

private:
    void sync_hotkey_registration() {
        if (hotkey_registered_vk_ == hotkey_vk_) return;
        if (hotkey_registered_) {
            UnregisterHotKey(window_, kHotkeyId);
            hotkey_registered_ = false;
        }
        // RegisterHotKey 是主路径：系统级、不要求游戏在前台，也不会被输入法
        // 的普通按键处理吞掉。失败（游戏/其它程序占用该键）时继续用下面
        // GetAsyncKeyState 的全局边沿检测兜底，至少保证“按一次就有反应”。
        hotkey_registered_ = RegisterHotKey(window_, kHotkeyId, MOD_NOREPEAT,
                                            static_cast<UINT>(hotkey_vk_)) != FALSE;
        hotkey_registered_vk_ = hotkey_vk_;
        g_hotkey_hit.store(false);
        victory_log::write(std::string("Menu hotkey ") + (hotkey_registered_ ? "registered" : "fallback")
            + ": " + hotkey::name(hotkey_vk_));
    }

    void refresh_language() {
        if (chinese_font_available_) language_ = i18n::resolve(i18n::load_preference());
    }

    HRESULT create_device(D3D_DRIVER_TYPE driver, const DXGI_SWAP_CHAIN_DESC& desc) {
        return D3D11CreateDeviceAndSwapChain(nullptr, driver, nullptr, 0, nullptr, 0,
            D3D11_SDK_VERSION, &desc, swap_chain_.ReleaseAndGetAddressOf(),
            device_.ReleaseAndGetAddressOf(), nullptr, device_context_.ReleaseAndGetAddressOf());
    }

    void open(HWND game) {
        trainer_features::set_menu_window(window_);
        const bool was_visible = IsWindowVisible(window_) != FALSE;
        RECT bounds{};
        if (!GetWindowRect(game, &bounds)) return;
        MONITORINFO monitor{sizeof(MONITORINFO)};
        if (!GetMonitorInfoW(MonitorFromWindow(game, MONITOR_DEFAULTTONEAREST), &monitor)) return;
        const auto& work = monitor.rcWork;
        const auto x = std::clamp((bounds.left + bounds.right - width_) / 2,
            work.left, std::max(work.left, work.right - width_));
        const auto y = std::clamp((bounds.top + bounds.bottom - height_) / 2,
            work.top, std::max(work.top, work.bottom - height_));
        // 关键：不用 SWP_NOACTIVATE 之外的任何抢焦点动作。以前这里调
        // SetForegroundWindow()，无边框全屏的游戏每次都要做一次焦点/模式
        // 切换，按 Home 之后明显卡一下。现在面板只是浮现，鼠标点进面板
        // 时 Windows 会自动激活它，游戏不受影响。
        SetWindowPos(window_, HWND_TOPMOST, x, y, 0, 0,
            SWP_NOSIZE | SWP_SHOWWINDOW | SWP_NOACTIVATE);
        refresh_language();
        if (!was_visible) lua_scripts::emit_event("menu.open");
        draw();
    }

    void close(HWND game) {
        if (!IsWindowVisible(window_)) return;
        if (GetForegroundWindow() == window_ && IsWindow(game)) SetForegroundWindow(game);
        ShowWindow(window_, SW_HIDE);
        SetWindowPos(window_, HWND_NOTOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        lua_scripts::emit_event("menu.close");
    }

    const char* t(Text key) const { return i18n::utf8(language_, key); }

    // 只取 ### 之前的部分，用于纯展示（Text/TextColored 不会像控件那样自动截断）。
    const char* t_label(Text key) const {
        const char* label = i18n::utf8(language_, key);
        const char* marker = strstr(label, "###");
        if (!marker) return label;
        static thread_local std::string trimmed;
        trimmed.assign(label, static_cast<std::size_t>(marker - label));
        return trimmed.c_str();
    }

    float px(float value) const { return value * dpi_scale_; }

    // 分区标题：左侧一条强调色竖线 + 标题，下面接细分割线。
    void section_heading(Text key) {
        ImDrawList* draw = ImGui::GetWindowDrawList();
        const ImVec2 cursor = ImGui::GetCursorScreenPos();
        const float bar = px(3.0f);
        draw->AddRectFilled(cursor, ImVec2(cursor.x + bar, cursor.y + px(19.0f)),
            ImGui::GetColorU32(palette::accent_alt), bar * 0.5f);
        ImGui::Dummy(ImVec2(bar + px(9.0f), px(19.0f)));
        ImGui::SameLine();
        ImGui::TextColored(palette::text, "%s", t_label(key));
        ImGui::Separator();
        ImGui::Dummy(ImVec2(0.0f, px(2.0f)));
    }

    void note(const char* message) const {
        ImGui::PushStyleColor(ImGuiCol_Text, palette::dim);
        ImGui::TextWrapped("%s", message);
        ImGui::PopStyleColor();
    }

    void game_status() const { note(t(game_features::status())); }

    // 圆形徽标：外发光 + 双环 + 中间的 V 折线，与启动器左上角的圆标同构。
    void draw_logo(ImVec2 center, float radius) {
        ImDrawList* draw = ImGui::GetWindowDrawList();
        const ImU32 pink = ImGui::GetColorU32(palette::accent);
        const ImU32 purple = ImGui::GetColorU32(palette::accent_alt);
        for (int ring = 4; ring >= 1; --ring) {
            draw->AddCircleFilled(center, radius + px(1.4f) * static_cast<float>(ring),
                ImGui::GetColorU32(ImVec4(1.0f, 0.18f, 0.53f, 0.035f * static_cast<float>(ring))),
                48);
        }
        draw->AddCircleFilled(center, radius, ImGui::GetColorU32(palette::sunken), 48);
        draw->AddCircle(center, radius - px(0.8f), pink, 48, px(1.8f));
        draw->AddCircle(center, radius - px(4.2f),
            ImGui::GetColorU32(ImVec4(0.486f, 0.361f, 1.0f, 0.65f)), 48, px(1.0f));
        const float half = radius * 0.52f;
        const ImVec2 top_left(center.x - half, center.y - radius * 0.42f);
        const ImVec2 bottom(center.x, center.y + radius * 0.46f);
        const ImVec2 top_right(center.x + half, center.y - radius * 0.42f);
        draw->AddLine(top_left, bottom, pink, px(2.6f));
        draw->AddLine(bottom, top_right, purple, px(2.6f));
        draw->AddCircleFilled(top_left, px(1.5f), pink, 8);
        draw->AddCircleFilled(top_right, px(1.5f), purple, 8);
    }

    // 导航项左侧的小符号：按序循环几种几何形，不依赖图标字体。
    void draw_nav_glyph(ImVec2 center, int index, ImU32 color) {
        ImDrawList* draw = ImGui::GetWindowDrawList();
        const float r = px(4.2f);
        const float t = px(1.4f);
        switch (index % 6) {
            case 0:
                draw->AddCircle(center, r, color, 16, t);
                draw->AddCircleFilled(center, r * 0.34f, color, 8);
                break;
            case 1:
                draw->AddRect(ImVec2(center.x - r, center.y - r),
                    ImVec2(center.x + r, center.y + r), color, px(1.6f), 0, t);
                break;
            case 2:
                draw->AddTriangle(ImVec2(center.x, center.y - r),
                    ImVec2(center.x + r, center.y + r * 0.8f),
                    ImVec2(center.x - r, center.y + r * 0.8f), color, t);
                break;
            case 3:
                draw->AddQuad(ImVec2(center.x, center.y - r),
                    ImVec2(center.x + r, center.y), ImVec2(center.x, center.y + r),
                    ImVec2(center.x - r, center.y), color, t);
                break;
            case 4:
                draw->AddLine(ImVec2(center.x - r, center.y - px(2.4f)),
                    ImVec2(center.x + r, center.y - px(2.4f)), color, t);
                draw->AddLine(ImVec2(center.x - r, center.y + px(2.4f)),
                    ImVec2(center.x + r * 0.4f, center.y + px(2.4f)), color, t);
                break;
            default:
                draw->AddLine(ImVec2(center.x - r, center.y),
                    ImVec2(center.x + r, center.y), color, t);
                draw->AddLine(ImVec2(center.x, center.y - r),
                    ImVec2(center.x, center.y + r), color, t);
                break;
        }
    }

    void draw_header(float width) {
        ImDrawList* draw = ImGui::GetWindowDrawList();
        const ImVec2 origin = ImGui::GetCursorScreenPos();
        const float height = px(64.0f);
        draw->AddRectFilled(origin, ImVec2(origin.x + width, origin.y + height),
            ImGui::GetColorU32(palette::panel));
        // 顶部一条粉→紫的细渐变，作为品牌色带。
        draw->AddRectFilledMultiColor(origin, ImVec2(origin.x + width, origin.y + px(2.0f)),
            ImGui::GetColorU32(palette::accent), ImGui::GetColorU32(palette::accent_alt),
            ImGui::GetColorU32(palette::accent_alt), ImGui::GetColorU32(palette::accent));
        draw->AddLine(ImVec2(origin.x, origin.y + height),
            ImVec2(origin.x + width, origin.y + height), ImGui::GetColorU32(palette::line));

        draw_logo(ImVec2(origin.x + px(32.0f), origin.y + height * 0.5f), px(15.0f));

        ImGui::SetCursorScreenPos(ImVec2(origin.x + px(56.0f), origin.y + px(12.0f)));
        ImGui::TextColored(palette::text, "%s", t(Text::AppTitle));
        ImGui::SetCursorScreenPos(ImVec2(origin.x + px(56.0f), origin.y + px(35.0f)));
        ImGui::TextColored(palette::faint, "%s", t(Text::PanelSubtitle));

        // 右侧热键做成圆角胶囊，而不是一段裸文字。
        char hint_buffer[96]{};
        sprintf_s(hint_buffer, t(Text::HotkeyHint), hotkey::name(hotkey_vk_));
        const char* hint = hint_buffer;
        const ImVec2 hint_size = ImGui::CalcTextSize(hint);
        const ImVec2 pill_max(origin.x + width - px(18.0f),
            origin.y + height * 0.5f + px(12.0f));
        const ImVec2 pill_min(pill_max.x - hint_size.x - px(20.0f),
            pill_max.y - px(24.0f));
        draw->AddRectFilled(pill_min, pill_max,
            ImGui::GetColorU32(ImVec4(0.486f, 0.361f, 1.0f, 0.16f)), px(12.0f));
        draw->AddRect(pill_min, pill_max,
            ImGui::GetColorU32(ImVec4(0.486f, 0.361f, 1.0f, 0.45f)), px(12.0f), 0, px(1.0f));
        ImGui::SetCursorScreenPos(ImVec2(pill_min.x + px(10.0f),
            pill_min.y + (pill_max.y - pill_min.y - hint_size.y) * 0.5f));
        ImGui::TextColored(palette::text, "%s", hint);
        ImGui::SetCursorScreenPos(ImVec2(origin.x, origin.y + height));
    }

    void draw_nav(float nav_width) {
        ImDrawList* draw = ImGui::GetWindowDrawList();
        const float pad = px(10.0f);
        const float item_height = px(34.0f);
        const float width = nav_width - pad * 2.0f;
        ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, ImVec2(0.0f, px(2.0f)));
        ImGui::Dummy(ImVec2(0.0f, px(10.0f)));
        for (int index = 0; index < kSectionCount; ++index) {
            const bool active = section_ == index;
            const ImVec2 pos = ImGui::GetCursorScreenPos();
            ImGui::SetCursorPosX(pad);
            // 先放一个只带 ID 的透明 Selectable，文字和图标全部自绘，方便对齐。
            char id[16]{};
            sprintf_s(id, "##nav%02d", index);
            if (ImGui::Selectable(id, active, ImGuiSelectableFlags_None,
                    ImVec2(width, item_height))) {
                section_ = index;
            }
            const ImVec2 min = ImGui::GetItemRectMin();
            const ImVec2 max = ImGui::GetItemRectMax();
            const bool hovered = ImGui::IsItemHovered();
            if (active) {
                draw->AddRectFilled(min, max,
                    ImGui::GetColorU32(palette::nav_active), px(7.0f));
                draw->AddRectFilled(ImVec2(min.x, min.y + px(7.0f)),
                    ImVec2(min.x + px(3.0f), max.y - px(7.0f)),
                    ImGui::GetColorU32(palette::accent), px(1.5f));
            } else if (hovered) {
                draw->AddRectFilled(min, max,
                    ImGui::GetColorU32(palette::nav_hover), px(7.0f));
            }
            const ImU32 glyph = ImGui::GetColorU32(
                active ? palette::accent : (hovered ? palette::text : palette::dim));
            draw_nav_glyph(ImVec2(min.x + px(17.0f), (min.y + max.y) * 0.5f), index, glyph);
            draw->AddText(ImGui::GetFont(), ImGui::GetFontSize(),
                ImVec2(min.x + px(32.0f),
                    (min.y + max.y - ImGui::GetTextLineHeight()) * 0.5f),
                ImGui::GetColorU32(active ? palette::accent : palette::text),
                t_label(kSections[index]));
            (void)pos;
        }
        ImGui::PopStyleVar();
    }

    void draw_section_body() {
        section_heading(kSections[section_]);
        switch (section_) {
            case 0: draw_overview(); break;
            case 1: draw_mobility(); break;
            case 2: draw_heat(); break;
            case 3: draw_funds(); break;
            case 4: draw_navigation(); break;
            case 5: draw_garage(); break;
            case 6: draw_deploy(); break;
            case 7: draw_arsenal(); break;
            case 8: draw_world(); break;
            case 9: draw_growth(); break;
            case 10: draw_extend(); break;
            default: draw_diagnostics(); break;
        }
    }

    void draw_overview() {
        const auto now = GetTickCount64();
        if (now >= next_health_refresh_) {
            game_features::refresh_player_health();
            next_health_refresh_ = now + 500;
        }
        if (const auto health = game_features::player_health()) {
            ImGui::TextColored(palette::text, t(Text::PlayerHealth), health->current, health->maximum);
            if (health->stamina && health->maximum_stamina) {
                ImGui::TextColored(palette::accent, t(Text::PlayerStamina), *health->stamina,
                    *health->maximum_stamina);
            }
        }
        ImGui::Spacing();
        ImGui::BeginDisabled(!game_features::health_available());
        if (ImGui::Button(t(Text::RestoreHealth))) game_features::restore_health();
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(!game_features::stamina_available());
        if (ImGui::Button(t(Text::RestoreStamina))) game_features::restore_stamina();
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(!trainer_features::armour_available());
        if (ImGui::Button(t(Text::RefillArmour))) trainer_features::refill_armour();
        ImGui::EndDisabled();

        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::Invincibility));
        const bool invincible = game_features::invincibility_enabled();
        ImGui::TextColored(invincible ? palette::good : palette::dim, "%s",
            t(invincible ? Text::On : Text::Off));
        ImGui::SameLine();
        ImGui::BeginDisabled(!game_features::invincibility_available());
        if (ImGui::Button(t(invincible ? Text::DisableInvincibility : Text::EnableInvincibility))) {
            game_features::toggle_invincibility();
        }
        ImGui::EndDisabled();
        note(t(Text::InvincibilityHelp));

        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::StaminaModifiers));
        ImGui::SliderFloat(t(Text::StaminaDepletion), &stamina_depletion_, 0.0f, 5.0f, "%.2fx");
        ImGui::SliderFloat(t(Text::StaminaRecharge), &stamina_recharge_, 0.0f, 5.0f, "%.2fx");
        ImGui::BeginDisabled(!game_features::stamina_modifiers_available());
        if (ImGui::Button(t(Text::ApplyStaminaModifiers))) {
            game_features::set_stamina_modifiers(stamina_depletion_, stamina_recharge_);
        }
        ImGui::SameLine();
        if (ImGui::Button(t(Text::RestoreStaminaModifiers))) game_features::reset_stamina_modifiers();
        ImGui::EndDisabled();

        ImGui::Spacing();
        game_status();
        char bridge[256]{};
        sprintf_s(bridge, t(Text::NativeRuntime), utf8(native_invoker::status()).c_str());
        note(bridge);
    }

    void draw_mobility() {
        const struct {
            trainer_features::Toggle feature;
            Text label;
        } entries[] = {
            {trainer_features::Toggle::NoRagdoll, Text::NoRagdoll},
            {trainer_features::Toggle::Invisible, Text::Invisible},
            {trainer_features::Toggle::LongBreath, Text::LongBreath},
            {trainer_features::Toggle::Noclip, Text::Noclip},
        };
        for (const auto& entry : entries) {
            bool enabled = trainer_features::enabled(entry.feature);
            ImGui::BeginDisabled(!trainer_features::available(entry.feature));
            if (ImGui::Checkbox(t(entry.label), &enabled)) {
                trainer_features::set_enabled(entry.feature, enabled);
            }
            ImGui::EndDisabled();
        }
        if (trainer_features::enabled(trainer_features::Toggle::Noclip)) {
            ImGui::Spacing();
            ImGui::SetNextItemWidth(px(240.0f));
            if (ImGui::SliderFloat(t(Text::NoclipSpeed), &noclip_speed_, 1.0f, 100.0f, "%.1f")) {
                trainer_features::set_noclip_speed(noclip_speed_);
            }
            note(t(Text::NoclipHelp));
        }
        ImGui::Spacing();
        game_status();
    }

    void draw_heat() {
        ImGui::BeginDisabled(!game_features::wanted_level_available());
        if (ImGui::Button(t(Text::ClearWantedLevel))) game_features::clear_wanted_level();
        ImGui::EndDisabled();
        ImGui::SetNextItemWidth(px(260.0f));
        ImGui::SliderInt(t(Text::WantedLevel), &wanted_level_, 0, 6);
        ImGui::BeginDisabled(!game_features::wanted_level_available());
        if (ImGui::Button(t(Text::SetWantedLevel))) game_features::set_wanted_level(wanted_level_);
        ImGui::EndDisabled();
        ImGui::Separator();
        ImGui::SetNextItemWidth(px(260.0f));
        ImGui::SliderInt(t(Text::MaxWantedLevel), &max_wanted_level_, 0, 6);
        ImGui::BeginDisabled(!game_features::wanted_level_available());
        if (ImGui::Button(t(Text::ApplyWantedLevel))) {
            game_features::set_max_wanted_level(max_wanted_level_);
        }
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_funds() {
        ImGui::SetNextItemWidth(px(240.0f));
        ImGui::InputScalar(t(Text::CashAmount), ImGuiDataType_S64, &cash_amount_);
        ImGui::BeginDisabled(!game_features::cash_available());
        if (ImGui::Button(t(Text::SetCash))) game_features::set_cash(cash_amount_);
        ImGui::EndDisabled();
        ImGui::Spacing();
        ImGui::BeginDisabled(!player_progress::cash_transactions_available() ||
            player_progress::cash_busy() || cash_amount_ <= 0 || cash_amount_ > 10000000);
        if (ImGui::Button(t(Text::AddCash))) player_progress::add_cash(cash_amount_);
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_navigation() {
        const auto now = GetTickCount64();
        if (now >= next_location_load_) {
            location_file_error_ = !saved_locations::load(locations_);
            next_location_load_ = now + 1000;
        }
        ImGui::BeginDisabled(!game_features::waypoint_teleport_available());
        if (ImGui::Button(t(Text::TeleportToWaypoint))) game_features::teleport_to_waypoint();
        ImGui::EndDisabled();
        if (trainer_features::teleport_busy() && ImGui::Button(t(Text::CancelTeleport))) {
            trainer_features::cancel_teleport();
        }
        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::SavedLocations));
        ImGui::SetNextItemWidth(px(280.0f));
        ImGui::InputText(t(Text::LocationName), location_name_, sizeof(location_name_));
        ImGui::BeginDisabled(!game_features::location_controls_available());
        if (ImGui::Button(t(Text::SaveCurrentLocation))) {
            game_features::save_current_location(location_name_);
        }
        ImGui::EndDisabled();
        if (location_file_error_) note(t(Text::LocationFileFailed));
        if (ImGui::BeginListBox("##bookmarks", ImVec2(-1, px(150.0f)))) {
            for (const auto& location : locations_) {
                if (ImGui::Selectable(location.name.c_str(), selected_location_ == location.name)) {
                    selected_location_ = location.name;
                }
            }
            ImGui::EndListBox();
        }
        const auto selected = std::find_if(locations_.begin(), locations_.end(),
            [this](const auto& location) { return location.name == selected_location_; });
        ImGui::BeginDisabled(selected == locations_.end() || !game_features::location_controls_available());
        if (ImGui::Button(t(Text::TeleportSavedLocation)) && selected != locations_.end()) {
            game_features::teleport_to_location(*selected);
        }
        ImGui::EndDisabled();
        ImGui::SameLine();
        ImGui::BeginDisabled(selected == locations_.end());
        if (ImGui::Button(t(Text::DeleteSavedLocation))) {
            game_features::remove_saved_location(selected_location_);
        }
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_garage() {
        ImGui::BeginDisabled(!game_features::vehicle_repair_available());
        if (ImGui::Button(t(Text::RepairVehicle))) game_features::repair_current_vehicle();
        ImGui::EndDisabled();
        ImGui::BeginDisabled(!game_features::vehicle_controls_available());
        if (ImGui::Button(t(Text::EngineOn))) game_features::set_vehicle_engine(true);
        ImGui::SameLine();
        if (ImGui::Button(t(Text::EngineOff))) game_features::set_vehicle_engine(false);
        ImGui::SameLine();
        if (ImGui::Button(t(Text::CleanVehicle))) game_features::clean_current_vehicle();
        ImGui::SameLine();
        if (ImGui::Button(t(Text::UprightVehicle))) game_features::upright_current_vehicle();
        ImGui::EndDisabled();
        ImGui::Spacing();
        ImGui::Separator();
        ImGui::BeginDisabled(!trainer_features::fuel_available());
        if (ImGui::Button(t(Text::RefillFuel))) trainer_features::refill_fuel();
        ImGui::EndDisabled();
        ImGui::Spacing();
        bool reinforced = trainer_features::enabled(trainer_features::Toggle::BulletproofTyres);
        ImGui::BeginDisabled(!trainer_features::available(trainer_features::Toggle::BulletproofTyres));
        if (ImGui::Checkbox(t(Text::BulletproofTyres), &reinforced)) {
            trainer_features::set_enabled(trainer_features::Toggle::BulletproofTyres, reinforced);
        }
        ImGui::EndDisabled();
        bool boost = trainer_features::enabled(trainer_features::Toggle::Nitro);
        ImGui::BeginDisabled(!trainer_features::available(trainer_features::Toggle::Nitro));
        if (ImGui::Checkbox(t(Text::Nitro), &boost)) {
            trainer_features::set_enabled(trainer_features::Toggle::Nitro, boost);
        }
        ImGui::EndDisabled();
        note(t(Text::NitroHelp));
        ImGui::Spacing();
        game_status();
    }

    void draw_deploy() {
        ImGui::BeginDisabled(!vehicle_spawn::available() || vehicle_spawn::busy());
        ImGui::SetNextItemWidth(px(240.0f));
        if (ImGui::BeginCombo(t(Text::SpawnModel), t(vehicle_spawn::preset_name(spawn_preset_)))) {
            for (std::size_t index = 0; index < vehicle_spawn::preset_count(); ++index) {
                if (ImGui::Selectable(t(vehicle_spawn::preset_name(index)), spawn_preset_ == index)) {
                    spawn_preset_ = index;
                }
            }
            ImGui::EndCombo();
        }
        ImGui::SetNextItemWidth(px(240.0f));
        ImGui::SliderFloat(t(Text::SpawnDistance), &spawn_distance_, 5.0f, 30.0f, "%.0f");
        if (ImGui::Button(t(Text::SpawnVehicle))) {
            vehicle_spawn::spawn(spawn_preset_, spawn_distance_);
        }
        ImGui::EndDisabled();
        if (vehicle_spawn::busy() && ImGui::Button(t(Text::StopVehicleSpawn))) vehicle_spawn::cancel();
        note(t(Text::SpawnHelp));
        ImGui::Spacing();
        game_status();
    }

    void draw_arsenal() {
        ImGui::BeginDisabled(!game_features::ammo_refill_available());
        if (ImGui::Button(t(Text::RefillCurrentWeapon))) game_features::refill_current_weapon();
        ImGui::EndDisabled();
        bool infinite = game_features::infinite_ammo_enabled();
        ImGui::BeginDisabled(!game_features::infinite_ammo_available());
        if (ImGui::Checkbox(t(Text::InfiniteAmmoClip), &infinite)) {
            game_features::set_infinite_ammo(infinite);
        }
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_world() {
        const auto now = GetTickCount64();
        if (now >= next_world_refresh_) {
            world_features::refresh();
            next_world_refresh_ = now + 500;
        }
        const auto state = world_features::state();
        if (state && state->hour >= 0 && state->hour < 24 && state->minute >= 0 && state->minute < 60) {
            ImGui::TextColored(palette::text, t(Text::GameClock), state->hour, state->minute);
        }
        ImGui::SeparatorText(t(Text::ApplyClock));
        ImGui::SetNextItemWidth(px(240.0f));
        ImGui::SliderInt(t(Text::ClockHour), &clock_hour_, 0, 23);
        ImGui::SetNextItemWidth(px(240.0f));
        ImGui::SliderInt(t(Text::ClockMinute), &clock_minute_, 0, 59);
        ImGui::BeginDisabled(!world_features::clock_available());
        if (ImGui::Button(t(Text::ApplyClock))) world_features::set_clock(clock_hour_, clock_minute_);
        ImGui::EndDisabled();

        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::TimeScale));
        ImGui::SetNextItemWidth(px(240.0f));
        ImGui::SliderFloat(t(Text::TimeScale), &time_scale_, 0.1f, 1.0f, "%.2fx");
        ImGui::BeginDisabled(!world_features::time_scale_available());
        if (ImGui::Button(t(Text::ApplyTimeScale))) world_features::set_time_scale(time_scale_);
        ImGui::SameLine();
        if (ImGui::Button(t(Text::RestoreTimeScale))) world_features::restore_time_scale();
        ImGui::EndDisabled();

        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::WeatherType));
        if (state && !state->weather_types.empty()) {
            if (std::find(state->weather_types.begin(), state->weather_types.end(),
                    selected_weather_) == state->weather_types.end()) {
                selected_weather_ = state->weather_types.front();
            }
            const auto label = [&](std::uint32_t hash) {
                char buffer[96]{};
                sprintf_s(buffer, "%s (0x%08X)", t(world_features::weather_name(hash)), hash);
                return std::string(buffer);
            };
            ImGui::SetNextItemWidth(px(240.0f));
            if (ImGui::BeginCombo(t(Text::WeatherType), label(selected_weather_).c_str())) {
                for (const auto hash : state->weather_types) {
                    if (ImGui::Selectable(label(hash).c_str(), selected_weather_ == hash)) {
                        selected_weather_ = hash;
                    }
                }
                ImGui::EndCombo();
            }
            ImGui::BeginDisabled(!world_features::weather_available());
            if (ImGui::Button(t(Text::ApplyWeather))) world_features::set_weather(selected_weather_);
            ImGui::EndDisabled();
        } else {
            note(t(Text::WeatherUnavailable));
        }
        ImGui::BeginDisabled(!world_features::weather_available());
        if (ImGui::Button(t(Text::RestoreWeather))) world_features::restore_weather();
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_growth() {
        note(t(Text::ProgressHelp));
        ImGui::Spacing();
        ImGui::RadioButton(t(Text::CharacterLucia), &progress_character_, 0);
        ImGui::SameLine();
        ImGui::RadioButton(t(Text::CharacterJason), &progress_character_, 1);
        ImGui::Separator();
        const Text labels[]{Text::AttributeHealth, Text::AttributeStamina, Text::AttributeMelee,
            Text::AttributeFocus};
        for (int index = 0; index < 4; ++index) {
            ImGui::SetNextItemWidth(px(260.0f));
            ImGui::SliderInt(t(labels[index]), &attribute_ranks_[progress_character_][index], 0, 100);
        }
        ImGui::BeginDisabled(!player_progress::attributes_available());
        if (ImGui::Button(t(Text::ApplyAttributes))) {
            player_progress::set_attributes(progress_character_, attribute_ranks_[progress_character_]);
        }
        ImGui::EndDisabled();
        ImGui::Separator();
        ImGui::SetNextItemWidth(px(260.0f));
        ImGui::SliderInt(t(Text::CriminalRecord), &criminal_record_[progress_character_], 0, 3);
        ImGui::BeginDisabled(!player_progress::criminal_record_available());
        if (ImGui::Button(t(Text::ApplyCriminalRecord))) {
            player_progress::set_criminal_record(progress_character_,
                criminal_record_[progress_character_]);
        }
        ImGui::EndDisabled();
        ImGui::Separator();
        ImGui::SetNextItemWidth(px(260.0f));
        ImGui::SliderInt(t(Text::RelationshipPoints), &relationship_points_, 0, 100);
        ImGui::BeginDisabled(!player_progress::relationship_available());
        if (ImGui::Button(t(Text::ApplyRelationship))) {
            player_progress::set_relationship(relationship_points_);
        }
        ImGui::EndDisabled();
        ImGui::Spacing();
        game_status();
    }

    void draw_extend() { lua_scripts::draw_manager_tab(language_); }

    void draw_diagnostics() {
        ImGui::TextColored(palette::accent, "%s", t(Text::QqGroup));
        ImGui::Text("VIctory PID  %lu", GetCurrentProcessId());
        const auto path = victory_log::file_path();
        if (!path.empty()) {
            ImGui::Spacing();
            ImGui::SeparatorText(t(Text::LogFile));
            note(utf8(path).c_str());
        }
        ImGui::Spacing();
        ImGui::SeparatorText(t(Text::LogsTab));
        const auto lines = victory_log::recent();
        ImGui::BeginChild("##record", ImVec2(0, 0), ImGuiChildFlags_Borders);
        for (const auto& line : lines) {
            ImGui::TextWrapped("%s", line.c_str());
        }
        if (ImGui::GetScrollY() >= ImGui::GetScrollMaxY() - 8.0f) {
            ImGui::SetScrollHereY(1.0f);
        }
        ImGui::EndChild();
    }

    HRESULT draw() {
        ImGui_ImplDX11_NewFrame();
        ImGui_ImplWin32_NewFrame();
        ImGui::NewFrame();
        const ImVec2 display = ImGui::GetIO().DisplaySize;
        ImGui::SetNextWindowPos(ImVec2(0, 0));
        ImGui::SetNextWindowSize(display);
        constexpr auto flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove |
            ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoScrollbar |
            ImGuiWindowFlags_NoScrollWithMouse;
        ImGui::Begin("victorymenu.panel", nullptr, flags);
        draw_header(display.x);

        const float nav_width = px(186.0f);
        ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0, 0));
        ImGui::PushStyleColor(ImGuiCol_ChildBg, palette::window);
        ImGui::BeginChild("##nav", ImVec2(nav_width, -1.0f), ImGuiChildFlags_None,
            ImGuiWindowFlags_NoScrollbar);
        draw_nav(nav_width);
        ImGui::EndChild();
        ImGui::PopStyleColor();
        ImGui::PopStyleVar();

        ImGui::SameLine(0.0f, 0.0f);
        ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(px(22.0f), px(12.0f)));
        ImGui::BeginChild("##work", ImVec2(0.0f, -1.0f), ImGuiChildFlags_None);
        draw_section_body();
        ImGui::EndChild();
        ImGui::PopStyleVar();

        ImGui::End();
        ImGui::Render();

        const float background[4] = {palette::window.x, palette::window.y, palette::window.z,
            palette::window.w};
        device_context_->OMSetRenderTargets(1, target_.GetAddressOf(), nullptr);
        device_context_->ClearRenderTargetView(target_.Get(), background);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
        return swap_chain_->Present(0, 0);
    }
    HINSTANCE instance_;
    HWND window_{};
    int section_{};
    int hotkey_vk_{hotkey::kDefaultKey};
    int hotkey_registered_vk_{};
    bool hotkey_registered_{};
    bool hotkey_down_{};
    ULONGLONG next_hotkey_check_{};
    int wanted_level_{};
    int max_wanted_level_{5};
    std::int64_t cash_amount_{999999};
    ULONGLONG next_health_refresh_{};
    ULONGLONG next_world_refresh_{};
    ULONGLONG next_location_load_{};
    std::vector<saved_locations::Location> locations_;
    std::string selected_location_;
    char location_name_[128]{};
    bool location_file_error_{};
    int clock_hour_{12};
    int clock_minute_{};
    float time_scale_{1.0f};
    float stamina_depletion_{1.0f};
    float noclip_speed_{10.0f};
    int progress_character_{};
    int attribute_ranks_[2][4]{{100, 100, 100, 100}, {100, 100, 100, 100}};
    int criminal_record_[2]{};
    int relationship_points_{50};
    std::size_t spawn_preset_{1};
    float spawn_distance_{10.0f};
    float stamina_recharge_{1.0f};
    std::uint32_t selected_weather_{};
    bool class_registered_{};
    bool win32_ready_{};
    bool dx11_ready_{};
    bool chinese_font_available_{};
    i18n::Language language_{i18n::Language::English};
    int width_{};
    int height_{};
    float dpi_scale_{};
    ImGuiContext* context_{};
    ComPtr<IDXGISwapChain> swap_chain_;
    ComPtr<ID3D11Device> device_;
    ComPtr<ID3D11DeviceContext> device_context_;
    ComPtr<ID3D11RenderTargetView> target_;
};

DWORD run_session(HINSTANCE instance) {
    victory_log::initialize();
    victory_log::write("victorymenu session started in VIctory PID " +
        std::to_string(GetCurrentProcessId()) + ".");
    const auto pid = GetCurrentProcessId();
    Handle map(OpenFileMappingW(FILE_MAP_WRITE, FALSE, ipc_name(pid, L".state").c_str()));
    Handle ready(OpenEventW(EVENT_MODIFY_STATE, FALSE, ipc_name(pid, L".ready").c_str()));
    Handle stop(OpenEventW(SYNCHRONIZE, FALSE, ipc_name(pid, L".stop").c_str()));
    if (!map || !ready || !stop) {
        victory_log::write("Startup failed: loader IPC objects could not be opened.");
        victory_log::shutdown();
        return 1;
    }
    SessionView session(map.value, FILE_MAP_WRITE);
    if (!session.data) {
        victory_log::write("Startup failed: loader IPC memory could not be mapped.");
        victory_log::shutdown();
        return 1;
    }

    const auto report = [&](Startup status) {
        InterlockedExchange(&session.data->startup, static_cast<LONG>(status));
        SetEvent(ready.value);
    };
    const auto game = reinterpret_cast<HWND>(session.data->game_window);
    DWORD owner{};
    GetWindowThreadProcessId(game, &owner);
    if (owner != pid) {
        victory_log::write("Startup failed: game window owner does not match the VIctory PID.");
        report(Startup::InvalidWindow);
        victory_log::shutdown();
        return 1;
    }
    Menu menu(instance);
    if (!menu.initialize(game)) {
        victory_log::write("Startup failed: menu renderer initialization failed.");
        report(Startup::GraphicsError);
        victory_log::shutdown();
        return 1;
    }
    victory_log::write("victorymenu menu initialized.");
    lua_scripts::initialize();
    report(Startup::Ready);
    std::thread runtime_thread([] { native_invoker::initialize(); });
    menu.run(game, stop.value);
    lua_scripts::shutdown();
    if (runtime_thread.joinable()) runtime_thread.join();
    if (!game_features::shutdown()) victory_log::write("Timed out restoring temporary trainer settings before unload.");
    victory_log::write("victorymenu menu session is stopping.");
    const bool stopped = native_invoker::shutdown();
    if (!stopped) victory_log::write("Native hook shutdown failed; the DLL remains pinned.");
    victory_log::shutdown();
    return stopped ? 0 : 2;
}

DWORD WINAPI session_thread(void* instance) {
    const auto module = static_cast<HINSTANCE>(instance);
    const auto result = run_session(module);
    if (result == 2) {
        HMODULE pinned{};
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
            reinterpret_cast<LPCWSTR>(&session_thread), &pinned);
    }
    FreeLibraryAndExitThread(module, result);
}

} // namespace

BOOL APIENTRY DllMain(HINSTANCE instance, DWORD reason, void*) {
    if (reason == DLL_PROCESS_ATTACH) {
        // Windows calls the worker after DLL_PROCESS_ATTACH returns. Keep all
        // window, graphics and session initialization outside the loader lock.
        const HANDLE thread = CreateThread(nullptr, 0, session_thread, instance, 0, nullptr);
        if (!thread) return FALSE;
        CloseHandle(thread);
    }
    return TRUE;
}
