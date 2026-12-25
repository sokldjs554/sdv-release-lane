"""Experiment 3: how often does the successor ranker put the right replacement first?

Ground truth is the hand-written reference patch of each case, so this measures the ranker against
this corpus only. The sample is small and was visible while the ranker was written; treat it as a
smoke measurement, not an accuracy claim.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from releaselane import catalog

TRUTH = {
    ("C01", "Vehicle.Cabin.Seat.Row1.Pos1.Position"): "Vehicle.Cabin.Seat.Row1.DriverSide.Position",
    ("C01", "Vehicle.Cabin.Seat.Row1.Pos1.IsOccupied"): "Vehicle.Cabin.Seat.Row1.DriverSide.IsOccupied",
    ("C02", "Vehicle.Cabin.HVAC.Station.Row1.Left.Temperature"): "Vehicle.Cabin.HVAC.Station.Row1.Driver.Temperature",
    ("C02", "Vehicle.Cabin.HVAC.Station.Row1.Left.FanSpeed"): "Vehicle.Cabin.HVAC.Station.Row1.Driver.FanSpeed",
    ("C03", "Vehicle.Powertrain.FuelSystem.Level"): "Vehicle.Powertrain.FuelSystem.RelativeLevel",
    ("C05", "Vehicle.Powertrain.TractionBattery.Charging.IsChargingCableConnected"):
        "Vehicle.Powertrain.TractionBattery.Charging.ChargingPort.AnyPosition.IsChargingCableConnected",
    ("C06", "Vehicle.OBD.EngineSpeed"): "Vehicle.Powertrain.CombustionEngine.Speed",
    ("C06", "Vehicle.OBD.CoolantTemperature"): "Vehicle.Powertrain.CombustionEngine.EngineCoolant.Temperature",
    ("C08", "Vehicle.Cabin.Seat.Row1.DriverSide.IsOccupied"): "Vehicle.Cabin.Seat.Row1.DriverSide.OccupancyStatus",
    ("C09", "Vehicle.Body.Mirrors.DriverSide.Pan"): "Vehicle.Body.Mirrors.DriverSide.Yaw",
}


def main(out: Path) -> None:
    rows = []
    for (case_id, path), expected in TRUTH.items():
        changes = catalog.base(case_id)["analysis"]["changes"]
        change = next(c for c in changes if c["path"] == path)
        ranked = [s["path"] for s in change["successors"]]
        rows.append({"case": case_id, "path": path, "expected": expected, "first": ranked[0] if ranked else None,
                     "rank": ranked.index(expected) + 1 if expected in ranked else None, "offered": len(ranked)})
    result = {"total": len(rows), "top1": sum(r["rank"] == 1 for r in rows),
              "top3": sum(r["rank"] is not None and r["rank"] <= 3 for r in rows), "rows": rows,
              "note": "정답은 사람이 쓴 기준 수정안에서 가져왔습니다. 표본 10건이고 추정 규칙을 만들 때 본 사례라 정확도 주장으로 쓸 수 없습니다."}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    print(result["top1"], result["top3"], result["total"])
    for r in rows:
        print(r["rank"], r["path"], "->", r["first"])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
