"""Charging tile."""

from lane_sdk import serve

BATTERY = "Vehicle.Powertrain.TractionBattery"
SOC = f"{BATTERY}.StateOfCharge.Current"
CABLE = f"{BATTERY}.Charging.IsChargingCableConnected"
TIME_LEFT = f"{BATTERY}.Charging.TimeToComplete"


def view(vehicle) -> dict:
    return {
        "soc_pct": round(vehicle.get(SOC), 1),
        "cable_connected": vehicle.get(CABLE),
        "minutes_to_full": round(vehicle.get(TIME_LEFT) / 60),
    }


if __name__ == "__main__":
    serve(view)
