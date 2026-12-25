#include "lane/fake_vehicle.hpp"
#include "view.hpp"
#include "vss_model.hpp"

LANE_TEST(shows_engine_values) {
  lane::FakeVehicle vehicle;
  vehicle.set(vss::Vehicle::OBD::EngineSpeed, 2150).set(vss::Vehicle::OBD::CoolantTemperature, 88);
  CHECK(lane::to_json(view(vehicle)) == "{\"engine_rpm\":2150,\"coolant_c\":88}");
}

LANE_TEST(shows_engine_off) {
  lane::FakeVehicle vehicle;
  vehicle.set(vss::Vehicle::OBD::EngineSpeed, 0).set(vss::Vehicle::OBD::CoolantTemperature, -12);
  CHECK(lane::to_json(view(vehicle)) == "{\"engine_rpm\":0,\"coolant_c\":-12}");
}

int main() { return lane::run_tests(); }
