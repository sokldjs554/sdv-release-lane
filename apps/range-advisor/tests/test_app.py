from app import FUEL, RANGE, view
from lane_sdk import FakeVehicle


def test_range_is_converted_from_metres():
    assert view(FakeVehicle({FUEL: 62, RANGE: 431_000})) == {"fuel_pct": 62, "range_km": 431}


def test_empty_tank():
    assert view(FakeVehicle({FUEL: 0, RANGE: 0})) == {"fuel_pct": 0, "range_km": 0}
