from app import CABLE, SOC, TIME_LEFT, view
from lane_sdk import FakeVehicle


def test_charging():
    tile = view(FakeVehicle({SOC: 41.27, CABLE: True, TIME_LEFT: 2700}))
    assert tile == {"soc_pct": 41.3, "cable_connected": True, "minutes_to_full": 45}


def test_unplugged():
    tile = view(FakeVehicle({SOC: 88.0, CABLE: False, TIME_LEFT: 0}))
    assert tile["cable_connected"] is False
    assert tile["minutes_to_full"] == 0
