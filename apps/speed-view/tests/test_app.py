from app import SPEED, view
from lane_sdk import FakeVehicle


def test_speed_is_rounded():
    assert view(FakeVehicle({SPEED: 87.34})) == {"speed_kmh": 87.3}
