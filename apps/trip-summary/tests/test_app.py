from app import ODOMETER, SERVICE, TRIP, view
from lane_sdk import FakeVehicle


def test_distances_are_shown_in_km():
    card = view(FakeVehicle({ODOMETER: 18250.42, TRIP: 36.75, SERVICE: 1480.0}))
    assert card["odometer_km"] == 18250.4
    assert card["trip_km"] in (36.7, 36.8)
    assert card["service_in_km"] == 1480


def test_overdue_service_is_negative():
    card = view(FakeVehicle({ODOMETER: 30100.0, TRIP: 0.0, SERVICE: -120.0}))
    assert card["service_in_km"] == -120
