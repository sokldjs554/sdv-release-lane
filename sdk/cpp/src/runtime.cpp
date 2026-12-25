#include <arpa/inet.h>
#include <grpcpp/grpcpp.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <memory>

#include "kuksa/val/v1/val.grpc.pb.h"
#include "kuksa/val/v2/val.grpc.pb.h"
#include "lane/json.hpp"
#include "lane/vehicle.hpp"
#include "sdv/databroker/v1/broker.grpc.pb.h"

namespace lane {
namespace {

void log_failure(const std::string& path, const std::string& kind, const std::string& message) {
  std::cerr << "{\"event\":\"read_failed\",\"path\":" << quote(path) << ",\"kind\":" << quote(kind)
            << ",\"message\":" << quote(message) << "}" << std::endl;
}

const char* name(Api api) {
  switch (api) {
    case Api::SdvDatabrokerV1: return "sdv.databroker.v1";
    case Api::KuksaValV1: return "kuksa.val.v1";
    default: return "kuksa.val.v2";
  }
}

class BrokerVehicle : public Vehicle {
 public:
  BrokerVehicle(const std::string& address, Api api)
      : api_(api), channel_(grpc::CreateChannel(address, grpc::InsecureChannelCredentials())) {}

 protected:
  Value read(const std::string& path) override {
    Value value;
    try {
      value = api_ == Api::SdvDatabrokerV1 ? sdv(path) : api_ == Api::KuksaValV1 ? v1(path) : v2(path);
      if (std::holds_alternative<std::monostate>(value)) throw SignalError("no_value", path);
    } catch (const SignalError& e) {
      log_failure(path, e.kind, e.what());
      throw;
    }
    std::cerr << "{\"event\":\"read\",\"path\":" << quote(path) << ",\"value\":" << json(value) << "}" << std::endl;
    return value;
  }

 private:
  static void deadline(grpc::ClientContext& context) {
    context.set_deadline(std::chrono::system_clock::now() + std::chrono::seconds(3));
  }

  void raise(const grpc::Status& status, const std::string& path) const {
    if (status.ok()) return;
    if (status.error_code() == grpc::StatusCode::NOT_FOUND) throw SignalError("not_found", path);
    if (status.error_code() == grpc::StatusCode::UNIMPLEMENTED)
      throw SignalError("api_unavailable", path, std::string(name(api_)) + " is not served by this Databroker");
    throw SignalError("broker", path, status.error_message());
  }

  Value sdv(const std::string& path) {
    auto stub = sdv::databroker::v1::Broker::NewStub(channel_);
    grpc::ClientContext context;
    deadline(context);
    sdv::databroker::v1::GetDatapointsRequest request;
    request.add_datapoints(path);
    sdv::databroker::v1::GetDatapointsReply reply;
    raise(stub->GetDatapoints(&context, request, &reply), path);
    auto it = reply.datapoints().find(path);
    if (it == reply.datapoints().end()) throw SignalError("not_found", path);
    const auto& d = it->second;
    using D = sdv::databroker::v1::Datapoint;
    switch (d.value_case()) {
      case D::kFailureValue:
        if (d.failure_value() == D::UNKNOWN_DATAPOINT) throw SignalError("not_found", path);
        return {};
      case D::kBoolValue: return d.bool_value();
      case D::kStringValue: return d.string_value();
      case D::kInt32Value: return static_cast<std::int64_t>(d.int32_value());
      case D::kInt64Value: return static_cast<std::int64_t>(d.int64_value());
      case D::kUint32Value: return static_cast<std::uint64_t>(d.uint32_value());
      case D::kUint64Value: return static_cast<std::uint64_t>(d.uint64_value());
      case D::kFloatValue: return static_cast<double>(d.float_value());
      case D::kDoubleValue: return d.double_value();
      default: return {};
    }
  }

  Value v1(const std::string& path) {
    auto stub = kuksa::val::v1::VAL::NewStub(channel_);
    grpc::ClientContext context;
    deadline(context);
    kuksa::val::v1::GetRequest request;
    auto* entry = request.add_entries();
    entry->set_path(path);
    entry->set_view(kuksa::val::v1::VIEW_CURRENT_VALUE);
    kuksa::val::v1::GetResponse reply;
    raise(stub->Get(&context, request, &reply), path);
    if (reply.error().code() == 404) throw SignalError("not_found", path);
    if (reply.entries_size() != 1) throw SignalError("broker", path, reply.error().message());
    const auto& d = reply.entries(0).value();
    using D = kuksa::val::v1::Datapoint;
    switch (d.value_case()) {
      case D::kBool: return d.bool_();
      case D::kString: return d.string();
      case D::kInt32: return static_cast<std::int64_t>(d.int32());
      case D::kInt64: return static_cast<std::int64_t>(d.int64());
      case D::kUint32: return static_cast<std::uint64_t>(d.uint32());
      case D::kUint64: return static_cast<std::uint64_t>(d.uint64());
      case D::kFloat: return static_cast<double>(d.float_());
      case D::kDouble: return d.double_();
      default: return {};
    }
  }

  Value v2(const std::string& path) {
    auto stub = kuksa::val::v2::VAL::NewStub(channel_);
    grpc::ClientContext context;
    deadline(context);
    kuksa::val::v2::GetValueRequest request;
    request.mutable_signal_id()->set_path(path);
    kuksa::val::v2::GetValueResponse reply;
    raise(stub->GetValue(&context, request, &reply), path);
    const auto& d = reply.data_point().value();
    using D = kuksa::val::v2::Value;
    switch (d.typed_value_case()) {
      case D::kBool: return d.bool_();
      case D::kString: return d.string();
      case D::kInt32: return static_cast<std::int64_t>(d.int32());
      case D::kInt64: return static_cast<std::int64_t>(d.int64());
      case D::kUint32: return static_cast<std::uint64_t>(d.uint32());
      case D::kUint64: return static_cast<std::uint64_t>(d.uint64());
      case D::kFloat: return static_cast<double>(d.float_());
      case D::kDouble: return d.double_();
      default: return {};
    }
  }

  Api api_;
  std::shared_ptr<grpc::Channel> channel_;
};

std::string environment(const char* key, const char* fallback) {
  const char* value = std::getenv(key);
  return value ? value : fallback;
}

void respond(int client, int status, const std::string& body) {
  const std::string head = "HTTP/1.1 " + std::to_string(status) + (status == 200 ? " OK" : " Error") +
                           "\r\nContent-Type: application/json\r\nContent-Length: " + std::to_string(body.size()) +
                           "\r\nConnection: close\r\n\r\n";
  const std::string message = head + body;
  std::size_t sent = 0;
  while (sent < message.size()) {
    const ssize_t n = ::send(client, message.data() + sent, message.size() - sent, MSG_NOSIGNAL);
    if (n <= 0) return;
    sent += static_cast<std::size_t>(n);
  }
}

}  // namespace

int serve(View (*view)(Vehicle&), Api api) {
  const std::string address = environment("KUKSA_ADDRESS", "127.0.0.1:55555");
  BrokerVehicle vehicle(address, api);
  const int server = ::socket(AF_INET, SOCK_STREAM, 0);
  const int yes = 1;
  ::setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
  sockaddr_in where{};
  where.sin_family = AF_INET;
  where.sin_port = htons(static_cast<std::uint16_t>(std::stoi(environment("PORT", "8080"))));
  ::inet_pton(AF_INET, environment("LISTEN_HOST", "127.0.0.1").c_str(), &where.sin_addr);
  if (::bind(server, reinterpret_cast<sockaddr*>(&where), sizeof where) != 0 || ::listen(server, 16) != 0) {
    std::cerr << "{\"event\":\"listen_failed\"}" << std::endl;
    return 1;
  }
  std::cerr << "{\"event\":\"ready\",\"broker\":" << quote(address) << ",\"api\":" << quote(name(api)) << "}" << std::endl;
  for (;;) {
    const int client = ::accept(server, nullptr, nullptr);
    if (client < 0) continue;
    const timeval limit{2, 0};
    ::setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof limit);
    char buffer[2048];
    const ssize_t n = ::recv(client, buffer, sizeof buffer, 0);
    const std::string request(buffer, n > 0 ? static_cast<std::size_t>(n) : 0);
    if (request.rfind("GET /healthz ", 0) == 0) {
      respond(client, 200, "{\"status\":\"ok\"}");
    } else if (request.rfind("GET /view ", 0) == 0) {
      try {
        respond(client, 200, to_json(view(vehicle)));
      } catch (const SignalError& e) {
        respond(client, 503, "{\"error\":{\"kind\":" + quote(e.kind) + ",\"path\":" + quote(e.path) + "}}");
      } catch (const std::exception& e) {
        respond(client, 500, "{\"error\":{\"kind\":\"app\",\"message\":" + quote(e.what()) + "}}");
      }
    } else {
      respond(client, 404, "{\"error\":{\"kind\":\"route\"}}");
    }
    ::close(client);
  }
}

}  // namespace lane
