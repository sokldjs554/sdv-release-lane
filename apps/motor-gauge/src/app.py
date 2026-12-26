"""Motor tachometer of the instrument cluster."""

from lane_sdk import serve

MOTOR = "Vehicle.Powertrain.ElectricMotor.Speed"


def view(vehicle) -> dict:
    return {"motor_rpm": round(vehicle.get(MOTOR))}


if __name__ == "__main__":
    serve(view)
