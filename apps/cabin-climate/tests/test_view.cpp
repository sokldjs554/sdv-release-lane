#include "lane/fake_vehicle.hpp"
#include "view.hpp"
#include "vss_model.hpp"

namespace station = vss::Vehicle::Cabin::HVAC::Station::Row1::Driver;

LANE_TEST(shows_driver_temperature) {
  lane::FakeVehicle vehicle;
  vehicle.set(station::Temperature, 22).set(station::FanSpeed, 40);
  CHECK(lane::to_json(view(vehicle)) == "{\"driver_temp_c\":22,\"fan_pct\":40}");
}

LANE_TEST(shows_negative_temperature) {
  lane::FakeVehicle vehicle;
  vehicle.set(station::Temperature, -5).set(station::FanSpeed, 0);
  CHECK(lane::to_json(view(vehicle)) == "{\"driver_temp_c\":-5,\"fan_pct\":0}");
}

int main() { return lane::run_tests(); }
