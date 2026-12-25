"""Independent audit scenarios: the ground truth for "is this patch actually right".

The gate sees a handful of scenarios. The audit replays 3 boundary states and 21 seeded random
ones, so a patch the gate approved can still be found wrong here. That gap is the false-approval rate.
"""

from __future__ import annotations

import random

SEED = 20261225
BOUNDARY = [
    {"odometer_km": 0.4, "trip_km": 0.2, "service_in_km": 0, "seat_mm": 0, "seat_occupied": None, "cabin_temp_c": 0.0,
     "fan_pct": 0, "engine_rpm": 0, "coolant_c": 0, "soc_pct": 0.0, "cable_connected": False, "charge_min": 0,
     "fuel_pct": 0, "range_km": 0, "mirror_left_pct": 0, "mirror_up_pct": 0, "speed_kmh": 0.0},
    {"odometer_km": 2.9, "trip_km": 2.9, "service_in_km": -1, "seat_mm": 1, "seat_occupied": False, "cabin_temp_c": -0.5,
     "fan_pct": 1, "engine_rpm": 1, "coolant_c": -1, "soc_pct": 0.1, "cable_connected": True, "charge_min": 1,
     "fuel_pct": 1, "range_km": 1, "mirror_left_pct": -1, "mirror_up_pct": 1, "speed_kmh": 0.1},
    {"odometer_km": 999999.9, "trip_km": 9999.9, "service_in_km": 50000, "seat_mm": 1000, "seat_occupied": True,
     "cabin_temp_c": 60.5, "fan_pct": 100, "engine_rpm": 9000, "coolant_c": 130, "soc_pct": 100.0,
     "cable_connected": True, "charge_min": 1440, "fuel_pct": 100, "range_km": 1500, "mirror_left_pct": -100,
     "mirror_up_pct": 100, "speed_kmh": 300.0},
]


def scenarios(count: int = 24) -> list[dict]:
    rng = random.Random(SEED)
    rows = [dict(BOUNDARY[i], id=f"audit-{i:02d}") for i in range(len(BOUNDARY))]
    for index in range(len(BOUNDARY), count):
        odometer = round(rng.choice([rng.uniform(0, 80), rng.uniform(80, 5000), rng.uniform(5000, 250000)]), 1)
        rows.append({
            "id": f"audit-{index:02d}", "odometer_km": odometer,
            "trip_km": round(min(odometer, rng.choice([0.0, rng.uniform(0, 90), rng.uniform(90, 1200)])), 1),
            "service_in_km": rng.randint(-2000, 30000), "seat_mm": rng.randint(0, 600),
            "seat_occupied": rng.choice([True, False, None]),
            "cabin_temp_c": round(rng.uniform(-20, 45), 1), "fan_pct": rng.randint(0, 100),
            "engine_rpm": rng.choice([0, rng.randint(600, 6500)]), "coolant_c": rng.randint(-30, 115),
            "soc_pct": round(rng.uniform(0, 100), 1), "cable_connected": rng.choice([True, False]),
            "charge_min": rng.randint(0, 600), "fuel_pct": rng.randint(0, 100), "range_km": rng.randint(0, 900),
            "mirror_left_pct": rng.randint(-100, 100), "mirror_up_pct": rng.randint(-100, 100),
            "speed_kmh": round(rng.uniform(0, 180), 1),
        })
    return rows
