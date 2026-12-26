from app import MOTOR, view
from lane_sdk import FakeVehicle


def test_motor_speed_is_shown_as_whole_rpm():
    assert view(FakeVehicle({MOTOR: 3784.4})) == {"motor_rpm": 3784}
