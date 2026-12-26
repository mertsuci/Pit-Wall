"""Pit-wall arithmetic. Pure functions over data up to the replay clock; no prediction model.

These are the numbers an agent must call rather than work out itself.
"""

import math
from statistics import median

PACE_LAPS = 5
# A lap this much slower than the driver's median is traffic, a safety car or a mistake
SLOW_LAP = 1.07
DEFAULT_PIT_LOSS = 24.0  # seconds; used until a stop has been observed in this race


def clean_laps(laps: list[dict], pit_laps: set[int]) -> list[tuple[int, float]]:
    """(lap number, seconds) for laps that show real pace.

    `laps`: rows with lap_number, lap_duration, is_pit_out_lap. `pit_laps`: in-laps.
    """
    candidates = [
        (row["lap_number"], row["lap_duration"])
        for row in sorted(laps, key=lambda r: r["lap_number"])
        if row["lap_duration"]
        and row["lap_number"] > 1  # standing start
        and not row["is_pit_out_lap"]
        and row["lap_number"] not in pit_laps
        and row["lap_number"] - 1 not in pit_laps
    ]
    if not candidates:
        return []
    limit = median(t for _, t in candidates) * SLOW_LAP
    return [(n, t) for n, t in candidates if t <= limit]


def pace(laps: list[dict], pit_laps: set[int], window: int = PACE_LAPS) -> float | None:
    """Median of the last `window` clean laps."""
    recent = [t for _, t in clean_laps(laps, pit_laps)[-window:]]
    return median(recent) if recent else None


def pit_loss(laps_by_driver: dict[int, list[dict]], pits: dict[int, set[int]]) -> float | None:
    """Time a stop costs: in-lap + out-lap minus two normal laps, median over observed stops."""
    losses = []
    for driver, pit_laps in pits.items():
        laps = laps_by_driver.get(driver, [])
        times = {row["lap_number"]: row["lap_duration"] for row in laps}
        for in_lap in pit_laps:
            normal = pace([r for r in laps if r["lap_number"] < in_lap], pit_laps)
            if normal and times.get(in_lap) and times.get(in_lap + 1):
                loss = times[in_lap] + times[in_lap + 1] - 2 * normal
                if 10 <= loss <= 45:  # outside this it was not an ordinary stop
                    losses.append(loss)
    return median(losses) if losses else None


def rejoin(driver: int, gaps: dict[int, float | None], loss: float) -> dict | None:
    """Where `driver` would come out after stopping now.

    `gaps`: seconds behind the leader for running cars; None for lapped cars. Assumes the other
    cars keep their gaps and do not stop. A safety car would change the loss.
    """
    own = gaps.get(driver)
    if own is None:
        return None
    after = own + loss
    others = {d: g for d, g in gaps.items() if d != driver and g is not None}
    ahead = [(g, d) for d, g in others.items() if g <= after]
    behind = [(g, d) for d, g in others.items() if g > after]
    return {
        "position": len(ahead) + 1,
        "gap_after": after,
        "ahead": {"driver": max(ahead)[1], "seconds": after - max(ahead)[0]} if ahead else None,
        "behind": {"driver": min(behind)[1], "seconds": min(behind)[0] - after} if behind else None,
    }


def laps_to_catch(gap: float, chaser_pace: float, target_pace: float, laps_left: int) -> dict:
    """Laps until the chaser closes `gap` seconds if both keep their recent pace."""
    closing = target_pace - chaser_pace  # seconds gained per lap
    laps = math.ceil(gap / closing) if closing > 0.01 else None
    return {
        "gap": gap,
        "closing_per_lap": closing,
        "laps": laps,
        "catches": laps is not None and laps <= laps_left,
        "laps_left": laps_left,
        # What the chaser needs to gain every lap to arrive by the flag
        "needed_per_lap": gap / laps_left if laps_left > 0 else None,
    }


def delta_by_distance(a: list[tuple[float, float]], b: list[tuple[float, float]], step: float = 25):
    """Time of lap b minus lap a at equal distance. Inputs: (distance_m, seconds), increasing."""

    def time_at(trace, distance, i):
        while i < len(trace) - 2 and trace[i + 1][0] < distance:
            i += 1
        (d0, t0), (d1, t1) = trace[i], trace[i + 1]
        return (t0 + (t1 - t0) * (distance - d0) / (d1 - d0) if d1 > d0 else t0), i

    if len(a) < 2 or len(b) < 2:
        return []
    a, b = [(0.0, 0.0), *a], [(0.0, 0.0), *b]
    end = min(a[-1][0], b[-1][0])
    result, i, j = [], 0, 0
    for n in range(int(end // step) + 1):
        distance = n * step
        ta, i = time_at(a, distance, i)
        tb, j = time_at(b, distance, j)
        result.append((distance, tb - ta))
    return result
