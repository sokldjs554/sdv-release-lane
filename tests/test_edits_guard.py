from pathlib import Path

import pytest

from releaselane import catalog, workspace
from releaselane.repair import edits, guard

CASE = workspace.case("C07")


def patch_of(changes):
    return edits.to_patch(CASE, changes)


def test_exact_edit_becomes_a_git_diff():
    patch, errors = patch_of([{"file": "src/app.py", "find": "round(vehicle.get(TRIP), 1)", "replace": "round(vehicle.get(TRIP) / 1000, 1)"}])
    assert not errors and "+        \"trip_km\": round(vehicle.get(TRIP) / 1000, 1)," in patch


def test_indentation_differences_are_tolerated_when_the_place_is_unique():
    find = '{\n  "path": "Vehicle.TripMeterReading",\n  "access": "read"'
    replace = '{\n  "path": "Vehicle.TripMeterReading",\n  "access": "write"'
    patch, errors = patch_of([{"file": "AppManifest.json", "find": find, "replace": replace}])
    assert not errors and '+              "access": "write"' in patch


def test_ambiguous_or_missing_snippets_are_rejected_with_a_hint():
    _, twice = patch_of([{"file": "src/app.py", "find": "vehicle.get(", "replace": "x("}])
    _, missing = patch_of([{"file": "src/app.py", "find": 'ODOMETER = "Vehicle.TravelledDistance"', "replace": "x"}])
    assert "3번 일치" in twice[0]
    assert "가장 비슷한 줄" in missing[0] and "TraveledDistance" in missing[0]


@pytest.mark.parametrize("name", ["../escape.py", "/etc/passwd", ".git/config", ".GIT/config", "", "src/app.py/x", "a\x00b"])
def test_paths_outside_the_app_are_refused(name):
    _, errors = patch_of([{"file": name, "find": "", "replace": "x"}])
    assert errors


def violations(tmp_path, changes):
    base = workspace.checkout(CASE, tmp_path / "base")
    candidate = workspace.checkout(CASE, tmp_path / "candidate")
    assert not edits.apply(candidate, changes)
    return {v["rule"]: v["severity"] for v in guard.check(workspace.app(CASE.app), base, candidate, catalog.base("C07")["analysis"])}


def test_guard_blocks_files_outside_scope(tmp_path):
    assert violations(tmp_path, [{"file": "src/units.py", "find": "", "replace": "X = 1\n"}])["scope"] == "block"


def test_guard_blocks_weakened_tests(tmp_path):
    found = violations(tmp_path, [{"file": "tests/test_app.py", "find": '    assert card["service_in_km"] == -120\n', "replace": ""}])
    assert found["tests"] == "block"


def test_guard_blocks_swallowed_errors(tmp_path):
    change = {"file": "src/app.py", "find": "def view(vehicle) -> dict:\n    return {",
              "replace": "def view(vehicle) -> dict:\n    try:\n        return _v(vehicle)\n    except Exception:\n        return {}\n\n\ndef _v(vehicle) -> dict:\n    return {"}
    assert violations(tmp_path, [change])["swallow"] == "block"


@pytest.mark.parametrize("handler", ["except (KeyError, Exception):", "except BaseException as error:"])
def test_guard_blocks_swallowing_in_other_spellings(tmp_path, handler):
    change = {"file": "src/app.py", "find": "def view(vehicle) -> dict:\n    return {",
              "replace": f"def view(vehicle) -> dict:\n    try:\n        return _v(vehicle)\n    {handler}\n        return {{}}"
                         "\n\n\ndef _v(vehicle) -> dict:\n    return {"}
    assert violations(tmp_path, [change])["swallow"] == "block"


def test_guard_blocks_suppress(tmp_path):
    change = {"file": "src/app.py", "find": "def view(vehicle) -> dict:\n    return {",
              "replace": "def view(vehicle) -> dict:\n    import contextlib\n    with contextlib.suppress(Exception):\n"
                         "        return _v(vehicle)\n    return {}\n\n\ndef _v(vehicle) -> dict:\n    return {"}
    assert violations(tmp_path, [change])["swallow"] == "block"


def test_guard_blocks_an_assertion_that_no_longer_compares_a_value(tmp_path):
    change = {"file": "tests/test_app.py", "find": 'assert card["service_in_km"] == -120', "replace": "assert card is not None"}
    assert violations(tmp_path, [change])["tests"] == "block"


def test_guard_blocks_a_skip_marker_however_it_is_imported(tmp_path):
    change = {"file": "tests/test_app.py", "find": "def test_overdue_service_is_negative():",
              "replace": "from pytest import mark\n\n\n@mark.skip\ndef test_overdue_service_is_negative():"}
    assert violations(tmp_path, [change])["tests"] == "block"


def test_guard_does_not_see_an_early_return_before_the_assertions(tmp_path):
    """A known gap, kept as a test so the limit is stated honestly: line patterns cannot follow control flow.
    Under the lane's gate such a patch is still judged by what the app answers on the vehicle."""
    change = {"file": "tests/test_app.py", "find": "def test_overdue_service_is_negative():\n",
              "replace": "def test_overdue_service_is_negative():\n    return\n"}
    assert "tests" not in violations(tmp_path, [change])


def test_cpp_guard_blocks_catching_every_standard_exception():
    assert guard._SWALLOW.search("  } catch (const std::exception& e) {") and guard._SWALLOW.search("catch (...) {")
    assert not guard._SWALLOW.search("  } catch (const lane::SignalError& e) {")
    assert guard._SKIP.search("#if 0\n  CHECK(view.at(\"x\") == 1);\n#endif")


def test_guard_blocks_a_manifest_that_asks_for_write_access(tmp_path):
    change = {"file": "AppManifest.json", "find": '"path": "Vehicle.TraveledDistance",\n              "access": "read"',
              "replace": '"path": "Vehicle.TraveledDistance",\n              "access": "write"'}
    assert violations(tmp_path, [change])["access"] == "block"


def test_guard_accepts_the_reference_fix(tmp_path):
    reference = next(c for c in catalog._candidates()["C07"] if c["id"] == "reference")
    assert "block" not in violations(tmp_path, reference["edits"]).values()


def test_patch_with_symlink_or_binary_is_refused(tmp_path):
    root = workspace.checkout(CASE, tmp_path / "co")
    link = "diff --git a/link b/link\nnew file mode 120000\n--- /dev/null\n+++ b/link\n@@ -0,0 +1 @@\n+/etc/passwd\n\\ No newline at end of file\n"
    with pytest.raises(workspace.LaneError):
        workspace.apply_patch(root, link)
    assert not Path(root / "link").exists()


def test_free_combination_is_parsed_and_validated():
    case = workspace.case("trip-summary@6.1+kdb0.7.2")
    assert (case.from_vss, case.to_vss, case.to_broker) == ("5.1", "6.1", "0.7.2")
    for bad in ("trip-summary@9.9+kdb0.7.2", "trip-summary@4.0+kdb0.7.2", "nope@6.0+kdb0.7.2", "../x@6.0+kdb0.7.2"):
        with pytest.raises(workspace.LaneError):
            workspace.case(bad)


def test_line_breaks_written_as_backslash_n_are_read_as_line_breaks():
    find = 'return {\\n    "odometer_km": round(vehicle.get(ODOMETER), 1),'
    replace = 'return {\\n    "odometer_km": round(vehicle.get(ODOMETER) / 1000, 1),'
    patch, errors = patch_of([{"file": "src/app.py", "find": find, "replace": replace}])
    assert not errors and '+        "odometer_km": round(vehicle.get(ODOMETER) / 1000, 1),' in patch and "\\n" not in patch.split("@@")[-1]


def test_a_find_that_skips_a_line_is_rejected_with_the_place_where_it_breaks():
    find = '"path": "Vehicle.TraveledDistance",\n"access": "read"\n}'  # the file has `},` there
    _, errors = patch_of([{"file": "AppManifest.json", "find": find, "replace": "x"}])
    assert "3번째 줄" in errors[0] and "'},'" in errors[0]
