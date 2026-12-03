#pragma once
#include "i18n.hpp"
#include <cstddef>

namespace vehicle_spawn {
bool available() noexcept;
bool busy() noexcept;
std::size_t preset_count() noexcept;
i18n::Text preset_name(std::size_t index) noexcept;
bool spawn(std::size_t preset, float distance);
bool cancel();
void tick(); // Script thread only.
void shutdown(); // Script thread only; submitted requests remain owned by the game.
}
