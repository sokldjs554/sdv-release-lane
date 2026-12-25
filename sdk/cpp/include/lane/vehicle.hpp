// Typed signal access for vehicle-data apps. Apps depend only on this header and
// on the generated vss_model.hpp, so they compile without gRPC.
#pragma once

#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <variant>
#include <vector>

namespace lane {

template <typename T>
struct Signal {
  const char* path;
  const char* unit;
};

using Value = std::variant<std::monostate, bool, std::int64_t, std::uint64_t, double, std::string>;

class SignalError : public std::runtime_error {
 public:
  SignalError(std::string kind, std::string path, const std::string& message = "")
      : std::runtime_error(message.empty() ? kind + ": " + path : message), kind(std::move(kind)), path(std::move(path)) {}
  std::string kind;
  std::string path;
};

class Vehicle {
 public:
  virtual ~Vehicle() = default;

  // Throws SignalError: not_found, no_value, type_mismatch or broker.
  template <typename T>
  T get(const Signal<T>& signal) {
    const Value value = read(signal.path);
    if constexpr (std::is_same_v<T, bool>) {
      if (auto v = std::get_if<bool>(&value)) return *v;
    } else if constexpr (std::is_same_v<T, std::string>) {
      if (auto v = std::get_if<std::string>(&value)) return *v;
    } else if constexpr (std::is_floating_point_v<T>) {
      if (auto v = std::get_if<double>(&value)) return static_cast<T>(*v);
    } else if constexpr (std::is_signed_v<T>) {
      if (auto v = std::get_if<std::int64_t>(&value)) return static_cast<T>(*v);
    } else {
      if (auto v = std::get_if<std::uint64_t>(&value)) return static_cast<T>(*v);
    }
    throw SignalError("type_mismatch", signal.path);
  }

 protected:
  virtual Value read(const std::string& path) = 0;
};

// The three gRPC generations a Databroker release may or may not serve.
enum class Api { SdvDatabrokerV1, KuksaValV1, KuksaValV2 };

struct Field {
  std::string name;
  Value value;
};
using View = std::vector<Field>;

std::string to_json(const View& view);

// Serves GET /healthz and GET /view until the process is stopped.
int serve(View (*view)(Vehicle&), Api api);

}  // namespace lane
