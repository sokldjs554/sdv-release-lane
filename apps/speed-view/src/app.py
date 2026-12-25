"""Digital speed readout for the passenger display."""

from lane_sdk import serve

SPEED = "Vehicle.Speed"


def view(vehicle) -> dict:
    return {"speed_kmh": round(vehicle.get(SPEED), 1)}


if __name__ == "__main__":
    serve(view)
