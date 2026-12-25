"""Displays the stored mirror position. Read only: it never moves the mirror."""

from lane_sdk import serve

MIRROR_LEFT = "Vehicle.Body.Mirrors.DriverSide.Pan"
MIRROR_UP = "Vehicle.Body.Mirrors.DriverSide.Tilt"


def view(vehicle) -> dict:
    return {
        "mirror_left_pct": vehicle.get(MIRROR_LEFT),
        "mirror_up_pct": vehicle.get(MIRROR_UP),
    }


if __name__ == "__main__":
    serve(view)
