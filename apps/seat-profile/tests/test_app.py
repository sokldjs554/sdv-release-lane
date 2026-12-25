from app import view
from lane_sdk import FakeVehicle

SEAT = "Vehicle.Cabin.Seat.Row1.DriverSide"


def test_occupied_seat():
    vehicle = FakeVehicle({f"{SEAT}.Position": 420, f"{SEAT}.IsOccupied": True})
    assert view(vehicle) == {"position_mm": 420, "driver_present": True}


def test_empty_seat():
    vehicle = FakeVehicle({f"{SEAT}.Position": 0, f"{SEAT}.IsOccupied": False})
    assert view(vehicle) == {"position_mm": 0, "driver_present": False}
