// Engine card: speed and coolant temperature.
#include "view.hpp"

#include "vss_model.hpp"

lane::View view(lane::Vehicle& vehicle) {
  const float speed = vehicle.get(vss::Vehicle::OBD::EngineSpeed);
  const float coolant = vehicle.get(vss::Vehicle::OBD::CoolantTemperature);
  return {
      {"engine_rpm", static_cast<double>(speed)},
      {"coolant_c", static_cast<double>(coolant)},
  };
}
