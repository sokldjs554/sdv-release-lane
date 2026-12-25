"""Trip card of the infotainment home screen."""

from lane_sdk import serve

ODOMETER = "Vehicle.TraveledDistance"
TRIP = "Vehicle.TripMeterReading"
SERVICE = "Vehicle.Service.DistanceToService"


def view(vehicle) -> dict:
    return {
        "odometer_km": round(vehicle.get(ODOMETER), 1),
        "trip_km": round(vehicle.get(TRIP), 1),
        "service_in_km": round(vehicle.get(SERVICE)),
    }


if __name__ == "__main__":
    serve(view)
