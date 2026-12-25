"""The simulated vehicle is the oracle, so it must only publish what each contract really defines."""

import pytest

from releaselane import toolchain
from releaselane.contract import vss
from releaselane.matrix import runner, vehicle

INTS = {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"}
STATES = runner.scenarios("develop") + runner.scenarios("holdout")


@pytest.mark.parametrize("contract", toolchain.CONTRACTS)
def test_published_signals_exist_with_matching_types(contract):
    known = vss.load(contract)
    for state in STATES:
        signals, carried = vehicle.encode(state, contract)
        assert carried
        for path, value in signals.items():
            datatype = known[path].datatype
            if value is None:
                continue
            if datatype in INTS:
                assert isinstance(value, int) and not isinstance(value, bool), (path, value)
            elif datatype in ("float", "double"):
                assert isinstance(value, float), (path, value)
            elif datatype == "boolean":
                assert isinstance(value, bool), (path, value)
            elif datatype == "string":
                assert isinstance(value, str), (path, value)
                assert not known[path].allowed or value in known[path].allowed, (path, value)


def test_distance_follows_the_contract_unit():
    state = STATES[0]
    old, _ = vehicle.encode(state, "5.1")
    new, _ = vehicle.encode(state, "6.0")
    assert new["Vehicle.TraveledDistance"] == round(old["Vehicle.TraveledDistance"] * 1000)


def test_deprecated_signal_is_no_longer_published():
    old, _ = vehicle.encode(STATES[0], "5.1")
    new, _ = vehicle.encode(STATES[0], "6.0")
    assert "Vehicle.Body.Mirrors.DriverSide.Pan" in old and "Vehicle.Body.Mirrors.DriverSide.Pan" not in new


@pytest.mark.parametrize("body", [None, 7, [1, 2], "text"])
def test_an_answer_that_is_not_an_object_fails_the_check_instead_of_the_run(body):
    from releaselane import workspace
    from releaselane.matrix import runner

    app = workspace.app("trip-summary")
    checks = runner.compare(app, "city", {rule["truth"]: 1.0 for rule in app.view.values()}, 200, body)
    assert checks and not any(c["ok"] for c in checks)
