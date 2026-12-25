// Head-up speed for the passenger display.
#include "view.hpp"

#include "vss_model.hpp"

lane::View view(lane::Vehicle& vehicle) {
  return {{"speed_kmh", static_cast<double>(vehicle.get(vss::Vehicle::Speed))}};
}
