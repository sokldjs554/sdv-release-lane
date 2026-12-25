import json

from releaselane import toolchain
from releaselane.contract import cpp_model, diff, vss


def changes(old, new, path):
    return [c for c in diff.compare(vss.load(old), vss.load(new), {path})]


def test_unit_change_is_silent():
    kinds = {c.kind: c for c in changes("5.1", "6.0", "Vehicle.TraveledDistance")}
    assert kinds["unit"].impact == "silent"
    assert (kinds["unit"].before.unit, kinds["unit"].after.unit) == ("km", "m")


def test_removed_signal_is_loud_and_offers_the_renamed_one():
    (change,) = changes("3.1.1", "4.0", "Vehicle.Cabin.HVAC.Station.Row1.Left.Temperature")
    assert (change.kind, change.impact) == ("removed", "loud")
    assert change.successors[0]["path"] == "Vehicle.Cabin.HVAC.Station.Row1.Driver.Temperature"


def test_deprecation_note_names_the_successor():
    (change,) = changes("5.1", "6.0", "Vehicle.Body.Mirrors.DriverSide.Pan")
    assert change.kind == "deprecated"
    assert change.successors[0]["path"] == "Vehicle.Body.Mirrors.DriverSide.Yaw"


def test_unit_respelling_is_not_a_behaviour_change():
    spelled = [c for c in diff.compare(vss.load("5.1"), vss.load("6.0")) if c.kind == "unit_spelling"]
    assert spelled and all(c.impact == "none" for c in spelled)


def test_unchanged_signal_reports_nothing():
    assert changes("5.1", "6.0", "Vehicle.Speed") == []


def test_broker_model_repairs_the_published_5_1_file():
    """The official VSS 5.1 JSON has float bounds on two int16 signals; Databroker refuses to load it."""
    path, fixed = toolchain.broker_model("5.1")
    assert len(fixed) == 2 and all("TorqueElectricMinimum" in p for p in fixed)
    assert json.loads(path.read_text())["Vehicle"]["children"]
    assert toolchain.broker_model("6.0")[1] == []


def test_cpp_model_marks_deprecated_signals():
    header = cpp_model.generate(vss.load("6.0"), "6.0")
    assert "[[deprecated" in header and "namespace vss" in header
