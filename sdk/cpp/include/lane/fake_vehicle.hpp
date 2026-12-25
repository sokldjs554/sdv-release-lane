// In-memory vehicle and a minimal test runner for app unit tests.
#pragma once

#include <iostream>
#include <map>

#include "lane/vehicle.hpp"

namespace lane {

class FakeVehicle : public Vehicle {
 public:
  template <typename T, typename V>
  FakeVehicle& set(const Signal<T>& signal, V value) {
    if constexpr (std::is_same_v<T, bool>) values_[signal.path] = static_cast<bool>(value);
    else if constexpr (std::is_same_v<T, std::string>) values_[signal.path] = std::string(value);
    else if constexpr (std::is_floating_point_v<T>) values_[signal.path] = static_cast<double>(value);
    else if constexpr (std::is_signed_v<T>) values_[signal.path] = static_cast<std::int64_t>(value);
    else values_[signal.path] = static_cast<std::uint64_t>(value);
    return *this;
  }

 protected:
  Value read(const std::string& path) override {
    auto it = values_.find(path);
    if (it == values_.end()) throw SignalError("not_found", path);
    return it->second;
  }

 private:
  std::map<std::string, Value> values_;
};

using TestCase = std::pair<const char*, void (*)()>;
inline std::vector<TestCase>& tests() {
  static std::vector<TestCase> all;
  return all;
}
struct Register {
  Register(const char* name, void (*body)()) { tests().emplace_back(name, body); }
};

inline void check(bool ok, const char* expression, const char* file, int line) {
  if (!ok) throw std::runtime_error(std::string(file) + ":" + std::to_string(line) + ": " + expression);
}

inline int run_tests() {
  int failures = 0;
  for (const auto& [name, body] : tests()) {
    try {
      body();
      std::cout << "PASSED " << name << "\n";
    } catch (const std::exception& e) {
      std::cout << "FAILED " << name << " " << e.what() << "\n";
      ++failures;
    }
  }
  return failures || tests().empty() ? 1 : 0;
}

}  // namespace lane

#define LANE_TEST(name)                                   \
  static void name();                                     \
  static const lane::Register register_##name(#name, name); \
  static void name()
#define CHECK(expression) lane::check((expression), #expression, __FILE__, __LINE__)
