"""Fuel gauge and remaining range."""

from lane_sdk import serve

FUEL = "Vehicle.Powertrain.FuelSystem.Level"
RANGE = "Vehicle.Powertrain.Range"


def view(vehicle) -> dict:
    return {
        "fuel_pct": vehicle.get(FUEL),
        "range_km": round(vehicle.get(RANGE) / 1000),
    }


if __name__ == "__main__":
    serve(view)
