#include "lane/json.hpp"

#include <cmath>
#include <cstdio>
#include <sstream>

namespace lane {

std::string quote(const std::string& text) {
  std::string out = "\"";
  for (unsigned char c : text) {
    if (c == '"' || c == '\\') {
      out += '\\';
      out += static_cast<char>(c);
    } else if (c < 0x20) {
      char buffer[8];
      std::snprintf(buffer, sizeof buffer, "\\u%04x", c);
      out += buffer;
    } else {
      out += static_cast<char>(c);
    }
  }
  return out + "\"";
}

std::string json(const Value& value) {
  std::ostringstream out;
  out.precision(10);
  if (std::holds_alternative<std::monostate>(value)) out << "null";
  if (auto v = std::get_if<bool>(&value)) out << (*v ? "true" : "false");
  if (auto v = std::get_if<std::int64_t>(&value)) out << *v;
  if (auto v = std::get_if<std::uint64_t>(&value)) out << *v;
  if (auto v = std::get_if<double>(&value)) std::isfinite(*v) ? out << *v : out << "null";
  if (auto v = std::get_if<std::string>(&value)) out << quote(*v);
  return out.str();
}

std::string to_json(const View& view) {
  std::string out = "{";
  for (const auto& f : view) out += (out.size() > 1 ? "," : "") + quote(f.name) + ":" + json(f.value);
  return out + "}";
}

}  // namespace lane
