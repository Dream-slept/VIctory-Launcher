Victory Trainer

English | [简体中文](README.zh-CN.md)

victorymenu is a Windows x64 trainer module for GTA VI single-player. The current Native runtime targets Scarlett 1.0.2.1 under VIctory. The launcher (or the CLI) attaches victorymenu.dll to the VIctory runner that owns the game window; the panel is drawn by the DLL in its own Win32/D3D11 window, leaving VIctory's source and F1/F3 panels untouched. No separate loader window ships with it — attach and detach go through victorymenu-cli.exe.

Running the trainer

The archive includes a Chinese quick-start guide covering every section and the common issues. [Usage guide](使用说明.txt)

Start VIctory through the launcher and enter Story Mode; the launcher attaches the module automatically. To do it by hand:

.\victorymenu-cli.exe list
.\victorymenu-cli.exe attach <PID>
.\victorymenu-cli.exe detach <PID>

Back in game press Home to raise the panel, and Home or Esc to fold it. The hotkey is configurable: launcher → trainer page → Raise hotkey (Home / Insert / End / PageUp / PageDown /  / F6–F12); changes apply in game within a second, no re-injection needed. Drag the title area to move the panel. The launcher's trainer page keeps a single action, Remove trainer.

The module identifies VIctory by the runner executable name, so titles such as Americas | VIctory work. A renamed runner is skipped.

Interface language

The panel picks its language from the Windows display language, falling back to English when the system language is unsupported or when neither Microsoft YaHei nor SimSun is available. Command-line output, diagnostic details, and Lua script text stay in their original language.

The translation catalog stores both languages for each built-in string. Keep format placeholders and the ImGui identifier after the triple hash separator consistent across translations. [Translation catalog](src/translations.inc)

Features

The panel is split into twelve sections, in this order: Overview, Mobility, Heat, Funds, Navigation, Garage, Deployment, Arsenal, Conditions, Growth, Extension, Diagnostics. Each section holds one kind of operation only.

· Overview: condition and stamina readouts; patch condition, refill endurance, top up armour plates; damage shield toggle; stamina curve (drain and recovery factors).
· Mobility: stay on feet, invisible, deep-dive air, free travel with a speed slider.
· Heat: wipe the heat, write the heat level, write the heat ceiling.
· Funds: write the balance directly, or fund it through batched trades.
· Navigation: jump to the map marker; bookmark save / jump / delete, with cancel and a 12-second timeout.
· Garage: service, ignition on/off, wash body, level body, energy tank, reinforced tyres, boost kit.
· Deployment: clone the occupied car or pick a preset chassis, drop it 5–30 m ahead, abortable.
· Arsenal: top up the held weapon, no magazine drain.
· Conditions: write the world clock, the time flow rate and the sky, each with a restore.
· Growth: Lucia / Jason vitality, endurance, melee and focus ranks, record tier and bond points.
· Extension: load local Lua scripts; a script can register its own section and call Natives.
· Diagnostics: community group, process PID, record file path and the recent run log.

Step-by-step instructions for every button are in the bundled [usage guide](使用说明.txt).

Temporary player and vehicle switches follow the current entity while the menu is hidden. Disabling, changing entity or unloading requests restoration of captured settings on the game script thread. A stalled script thread can prevent cleanup, which is recorded in the log. Cash and character progress changes persist as game changes rather than temporary switches. The PS5-derived additions were checked against the Scarlett image and compiled, without running tests or verifying their effects in-game. The full paint/mod catalogue is not included. Vehicle spawning currently provides a small model selection and nearby-vehicle detection rather than a complete model catalogue or a game completion receipt. [Reverse-engineering evidence and implementation limits](analysis/ps5-feature-port.md) · [Vehicle spawn IDB analysis](analysis/vehicle-spawn-scarlett.md)

Lua scripting

Place Lua 5.4 source files in %LOCALAPPDATA%\VictoryMenu\scripts, then select Rescan scripts on the Scripts tab. Each .lua file can register one or more tabs. Script errors appear in the log and disable the affected script.

victorymenu.register_tab("My menu", function(ui)
    ui.text("Single-player script example")
    if ui.button("Write to log") then
        victorymenu.log("Menu button clicked")
    end
end)

Available controls are ui.text, ui.button, ui.checkbox, ui.slider_int, and ui.separator. Use victorymenu.on_tick(interval_ms, callback) for tasks that run every 16 to 60,000 milliseconds, including while the menu is hidden. Use victorymenu.on_event(name, callback) for menu.open and menu.close. The event callback receives the event name.

Native calls

victorymenu.native.invoke(hash, signature, args, callback) accepts a 64-bit hash as a Lua integer, a decimal string, or a hexadecimal string with a 0x prefix. The script provides the signature. For example, { args = { "ped", "bool" }, returns = "void" } describes arguments of the form { ped, true }.

Supported types are bool, int8/uint8, int16/uint16, int32/uint32, int64/uint64, float, double, pointer, string, guid, ped, entity, and vector3. Pass pointer addresses as Lua integers or hexadecimal strings. The host passes string arguments as pointers to NUL-terminated buffers and returns string results as integer addresses. GUID, Ped, and Entity values use the array { low, high } in both arguments and results. Indices 1 and 2 contain the low and high 64-bit Lua integers. Vector3 values use a three-number array. Each call can use up to 32 Native argument slots.

Queueing returns true, request_id on success or nil, error on failure. After execution the callback receives true, result, true for a void return, or false, error. [Native call example](examples/native_invoke.lua)

Memory API

victorymenu.memory provides asynchronous operations. Submission returns true, request_id or nil, error. An execution error reaches the callback as false, error.

Function：Success callback
find_pattern(module, section, pattern, callback)：callback(true, address)
read(address, type, callback)：callback(true, value)
write(address, type, value, callback)：callback(true)
read(address, "bytes", length, callback)：callback(true, data)
write(address, "bytes", data, callback)：callback(true)

find_pattern looks for a unique match in the readable regions of one PE section. Select "game" for the detected game image, "self" for the process's main executable, or provide the file name of a loaded module. For example, use ".text" as the section and "48 8B ?? 89" as the pattern. Each ?? matches one byte. Patterns support up to 256 bytes. Zero matches and multiple matches produce separate errors.

Pass addresses as nonzero Lua integers, decimal strings, or hexadecimal strings with a 0x prefix. Read and write support bool, int8/uint8, int16/uint16, int32/uint32, int64/uint64, float, double, and pointer. A bool occupies one byte and a pointer occupies eight bytes. Lua represents a uint64 with its highest bit set as a signed integer with the same bit pattern. Raw transfers support 1 to 65,536 bytes in a Lua string, including embedded NUL bytes. Writes require writable, non-executable pages.

Pattern scans run on a dedicated worker. A separate memory worker processes reads and writes in submission order, and the Lua scheduler delivers the callbacks. Scans, memory transfers, and Native calls use separate queues. Chain dependent operations in their completion callbacks. The game can update the same data concurrently, so reads of several fields can reflect different game updates. Reloading scripts cancels their queued memory requests and drops their old callbacks. A write already in progress can still finish.

Runtime and diagnostics

Logs are stored at %LOCALAPPDATA%\VictoryMenu\logs\victorymenu-<PID>.log. They include Native handler discovery, signature validation, hook installation, player Native checks, queueing, and unload status. A DLL logging thread writes to disk.

The Native runtime identifies Scarlett 1.0.2.1 using the PE timestamp and image size. It validates the Native stubs and script-update signatures before installing the MinHook hook. It resolves Native handlers from the PE exception directory and drains the Native queue from the hooked script-update function.

The local game_scarlett_master.exe has SHA-256 E95020B2FA4A721DB3DF59FDECF75621730AC559D8835252F6C3B658D5A08993. The health, vehicle repair, and ammo refill Native argument and return layouts were checked against this executable. Their gameplay effects still need in-game confirmation. Health uses the integer Native getters from the newer supplied Native list. [ScriptHookVI Native notes](https://github.com/larpingvibecoder/gta-vi-scripthook/blob/main/docs/natives-database.md) · [GTA VI Native database](https://github.com/OnlyMoisties/gta6-native-db)

The invincibility, stamina, and wanted-level hashes each matched once in .text of the tested Xbox image. Invincibility was verified in-game on this build. Stamina and wanted-level effects still need individual Xbox verification. The player controls call SET_PED_STAMINA_FULL_FRACTION(ped, 1.0), SET_PLAYER_WANTED_LEVEL(ped, 0), and SET_MAX_WANTED_LEVEL(level) for these actions.

Building

GitHub Actions builds Windows x64 Release on pushes to main, pull requests targeting main, and manual runs. Open Actions → Windows build, select a successful run, and download GTAVI-Master-windows-x64 from Artifacts. Extract the artifact to get the program ZIP, which includes the programs, usage guide, Lua examples, and licenses. The workflow uses BUILD_TESTING=OFF.

Install Visual Studio 2022 with the C++ desktop workload and CMake 3.24 or later. CMake builds Lua 5.4.8 statically. It verifies the dependency archives and uses local copies when present in the repository root.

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

The ZIP contains the MIT project license and the licenses for Dear ImGui v1.92.6, MinHook v1.3.4, and Lua 5.4.8. [Project license](LICENSE)

CTest uses a standalone Win32 host to exercise loading, startup logging, menu visibility, title-bar dragging, control hit testing, unloading, reloading, and the Lua memory API. Test Home and Esc with the actual game window focused. In-game testing confirmed that the loader found the correct runner, the DLL loaded, the log recorded 6,818 Native handlers and hook initialization, and VIctory remained responsive.
