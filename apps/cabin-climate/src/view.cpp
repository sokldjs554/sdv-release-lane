// Climate card: driver-side temperature and fan level.
#include "view.hpp"

#include "vss_model.hpp"

namespace station = vss::Vehicle::Cabin::HVAC::Station::Row1::Driver;

lane::View view(lane::Vehicle& vehicle) {
  const int temperature = vehicle.get(station::Temperature);
  const int fan = vehicle.get(station::FanSpeed);
  return {
      {"driver_temp_c", static_cast<double>(temperature)},
      {"fan_pct", static_cast<double>(fan)},
  };
}
