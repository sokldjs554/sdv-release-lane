"""The simulated vehicle: physical state on one side, contract-specific signals on the other.

This module is the test oracle. It is written from the VSS documents, not from the
apps, and the repair loop never sees it. `tests/test_vehicle.py` checks every path,
datatype and unit used here against the released VSS files.

Assumption: a provider stops publishing a signal in the release that deprecates it.
"""

from __future__ import annotations

from ..contract import vss


def _v(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def _since(contract: str, version: str) -> bool:
    return _v(contract) >= _v(version)


# Physical units used by scenarios and by the `meaning` of app outputs.
QUANTITIES = ("odometer_km", "trip_km", "service_in_km", "seat_mm", "seat_occupied", "cabin_temp_c", "fan_pct",
              "engine_rpm", "coolant_c", "soc_pct", "cable_connected", "charge_min", "fuel_pct", "range_km",
              "mirror_left_pct", "mirror_up_pct", "speed_kmh")

TANK_LITRES = 48.0


def encode(state: dict, contract: str) -> tuple[dict[str, object], dict[str, object]]:
    """Return (signals to publish, physical values the contract can actually carry)."""
    signals: dict[str, object] = {}
    carried = dict(state)

    def distance(path: str, km: float, quantity: str) -> None:
        if _since(contract, "6.0"):
            signals[path] = round(km * 1000)
            carried[quantity] = signals[path] / 1000
        else:
            signals[path] = float(km)

    distance("Vehicle.TraveledDistance", state["odometer_km"], "odometer_km")
    distance("Vehicle.TripMeterReading", state["trip_km"], "trip_km")
    signals["Vehicle.Service.DistanceToService"] = float(state["service_in_km"])

    driver, passenger = ("DriverSide", "PassengerSide") if _since(contract, "4.0") else ("Pos1", "Pos2")
    signals[f"Vehicle.Cabin.Seat.Row1.{driver}.Position"] = state["seat_mm"]
    signals[f"Vehicle.Cabin.Seat.Row1.{passenger}.Position"] = state["seat_mm"] + 77
    if _since(contract, "6.0"):
        words = {True: "OCCUPIED", False: "EMPTY", None: "UNKNOWN"}
        signals["Vehicle.Cabin.Seat.Row1.DriverSide.OccupancyStatus"] = words[state["seat_occupied"]]
        signals["Vehicle.Cabin.Seat.Row1.PassengerSide.OccupancyStatus"] = words[not state["seat_occupied"]]
    else:
        if state["seat_occupied"] is None:
            carried.pop("seat_occupied")  # a boolean cannot say "unknown": not checked on this contract
        signals[f"Vehicle.Cabin.Seat.Row1.{driver}.IsOccupied"] = bool(state["seat_occupied"])
        signals[f"Vehicle.Cabin.Seat.Row1.{passenger}.IsOccupied"] = not state["seat_occupied"]

    left, right = ("Driver", "Passenger") if _since(contract, "4.0") else ("Left", "Right")
    station = "Vehicle.Cabin.HVAC.Station.Row1."
    temperature = float(state["cabin_temp_c"])
    if not _since(contract, "5.0"):
        temperature = round(temperature)
        carried["cabin_temp_c"] = float(temperature)
    signals[f"{station}{left}.Temperature"] = temperature
    signals[f"{station}{right}.Temperature"] = temperature + 4
    signals[f"{station}{left}.FanSpeed"] = state["fan_pct"]
    signals[f"{station}{right}.FanSpeed"] = 100 - state["fan_pct"]

    engine = "Vehicle.Powertrain.CombustionEngine."
    signals[engine + "Speed"] = float(state["engine_rpm"]) if _since(contract, "6.0") else state["engine_rpm"]
    if _since(contract, "5.0"):
        signals[engine + "EngineCoolant.Temperature"] = float(state["coolant_c"])
        # VSS 6.1 gave the electric motor one branch per axle position.
        motor = "ElectricMotor.Front" if _since(contract, "6.1") else "ElectricMotor"
        signals[f"Vehicle.Powertrain.{motor}.EngineCoolant.Temperature"] = float(state["coolant_c"]) - 31
    else:
        signals["Vehicle.OBD.EngineSpeed"] = float(state["engine_rpm"])
        signals["Vehicle.OBD.CoolantTemperature"] = float(state["coolant_c"])
        signals[engine + "ECT"] = state["coolant_c"]
        
    front = round(state["speed_kmh"] * 80)
    rear = round(front / 2)
    carried["motor_rpm"] = front
    if _since(contract, "6.1"):
        signals["Vehicle.Powertrain.ElectricMotor.Front.Speed"] = float(front)
        signals["Vehicle.Powertrain.ElectricMotor.Rear.Speed"] = float(rear)
    else:
        signals["Vehicle.Powertrain.ElectricMotor.Speed"] = float(front) if _since(contract, "6.0") 
    else front
        
    battery = "Vehicle.Powertrain.TractionBattery."
    signals[battery + "StateOfCharge.Current"] = float(state["soc_pct"])
    signals[battery + "Charging.TimeToComplete"] = state["charge_min"] * 60
    if _since(contract, "5.0"):
        # The cable is in the rear port, so an app that watches one fixed port reports the wrong state.
        port = battery + "Charging.ChargingPort."
        signals[port + "AnyPosition.IsChargingCableConnected"] = state["cable_connected"]
        signals[port + "FrontLeft.IsChargingCableConnected"] = False
        signals[port + "RearRight.IsChargingCableConnected"] = state["cable_connected"]
    else:
        signals[battery + "Charging.IsChargingCableConnected"] = state["cable_connected"]

    fuel = "Vehicle.Powertrain.FuelSystem."
    if _since(contract, "4.0"):
        signals[fuel + "RelativeLevel"] = state["fuel_pct"]
        signals[fuel + "AbsoluteLevel"] = state["fuel_pct"] * TANK_LITRES / 100
    else:
        signals[fuel + "Level"] = state["fuel_pct"]
    signals["Vehicle.Powertrain.Range"] = state["range_km"] * 1000

    side = "DriverSide" if _since(contract, "4.0") else "Left"
    mirror = f"Vehicle.Body.Mirrors.{side}."
    if _since(contract, "6.0"):
        signals[mirror + "Yaw"] = -state["mirror_left_pct"]  # positive yaw looks to the right
    else:
        signals[mirror + "Pan"] = state["mirror_left_pct"]
    signals[mirror + "Tilt"] = state["mirror_up_pct"]
    signals["Vehicle.Speed"] = float(state["speed_kmh"])
    known = vss.load(contract)
    unknown = [p for p in signals if p not in known]
    if unknown:
        raise ValueError(f"VSS {contract} has no {unknown}")
    return signals, carried
