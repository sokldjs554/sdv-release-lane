#include "lane/fake_vehicle.hpp"
#include "view.hpp"
#include "vss_model.hpp"

LANE_TEST(shows_speed) {
  lane::FakeVehicle vehicle;
  vehicle.set(vss::Vehicle::Speed, 60);
  CHECK(lane::to_json(view(vehicle)) == "{\"speed_kmh\":60}");
}

int main() { return lane::run_tests(); }
