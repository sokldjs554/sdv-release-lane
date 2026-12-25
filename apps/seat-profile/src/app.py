"""Shows which seat profile applies to the driver."""

from lane_sdk import serve

POSITION = "Vehicle.Cabin.Seat.Row1.DriverSide.Position"
OCCUPIED = "Vehicle.Cabin.Seat.Row1.DriverSide.IsOccupied"


def view(vehicle) -> dict:
    return {
        "position_mm": vehicle.get(POSITION),
        "driver_present": vehicle.get(OCCUPIED),
    }


if __name__ == "__main__":
    serve(view)
