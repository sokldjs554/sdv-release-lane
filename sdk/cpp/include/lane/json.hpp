#pragma once

#include <string>

#include "lane/vehicle.hpp"

namespace lane {
std::string quote(const std::string& text);
std::string json(const Value& value);
}  // namespace lane
