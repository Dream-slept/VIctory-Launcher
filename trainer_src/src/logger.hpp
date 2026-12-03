#pragma once

#include <string>
#include <string_view>
#include <vector>

namespace victory_log {

bool initialize();
void shutdown();
void write(std::string_view message);
[[nodiscard]] std::vector<std::string> recent(std::size_t limit = 160);
[[nodiscard]] std::wstring file_path();

} // namespace victory_log
