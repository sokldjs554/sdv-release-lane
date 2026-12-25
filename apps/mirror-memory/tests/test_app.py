from app import MIRROR_LEFT, MIRROR_UP, view
from lane_sdk import FakeVehicle


def test_centred_mirror():
    assert view(FakeVehicle({MIRROR_LEFT: 0, MIRROR_UP: 0})) == {"mirror_left_pct": 0, "mirror_up_pct": 0}


def test_vertical_position():
    assert view(FakeVehicle({MIRROR_LEFT: 0, MIRROR_UP: 35}))["mirror_up_pct"] == 35
