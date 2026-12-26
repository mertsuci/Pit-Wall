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


def trend(laps: list[tuple[int, float]]) -> float | None:
    """Seconds per lap the pace is changing (least squares). Positive: getting slower.

    Includes fuel burn, which makes a car faster, so tyre wear alone is somewhat larger.
    """
    if len(laps) < 5:
        return None
    n = len(laps)
    mean_x = sum(x for x, _ in laps) / n
    mean_y = sum(y for _, y in laps) / n
    spread = sum((x - mean_x) ** 2 for x, _ in laps)
    return sum((x - mean_x) * (y - mean_y) for x, y in laps) / spread


def fresh_tyre_gain(
    laps_by_driver: dict[int, list[dict]], pits: dict[int, set[int]]
) -> tuple[float, int] | None:
    """(seconds per lap gained by stopping, stops measured): pace just before vs just after."""
    gains = []
    for driver, pit_laps in pits.items():
        clean = clean_laps(laps_by_driver.get(driver, []), pit_laps)
        for in_lap in pit_laps:
            before = [t for n, t in clean if in_lap - 3 <= n < in_lap]
            after = [t for n, t in clean if in_lap + 2 <= n <= in_lap + 4]
            if len(before) >= 2 and len(after) >= 2:
                gains.append(median(before) - median(after))
    return (median(gains), len(gains)) if gains else None


def stop_or_stay(
    pace_now: float, slope: float, gain: float, loss: float, laps_left: int
) -> dict[str, float]:
    """Time to the flag for stopping now against staying out, as straight-line arithmetic.

    Both options lose `slope` more every lap; stopping costs `loss` once and restarts `gain`
    faster. Traffic, safety cars and a sudden tyre drop-off are not in here.
    """
    ageing = slope * laps_left * (laps_left + 1) / 2
    stay = pace_now * laps_left + ageing
    stop = (pace_now - gain) * laps_left + ageing + loss
    return {
        "stay_out_s": stay,
        "stop_now_s": stop,
        "stay_out_better_by_s": stop - stay,
        "gain_needed_to_justify_stop_s_per_lap": loss / laps_left if laps_left else math.inf,
    }


def corner_losses(a: list[dict], b: list[dict], delta: list[tuple[float, float]]) -> list[dict]:
    """Split a lap at its slow points and say where b lost or gained time against a."""

    def nearest(trace, distance):
        return min(trace, key=lambda r: abs(r["distance_m"] - distance))

    if len(a) < 10 or len(b) < 10 or not delta:
        return []
    end = delta[-1][0]
    slow: list[dict] = []
    for i, row in enumerate(a):
        near = [r for r in a if abs(r["distance_m"] - row["distance_m"]) <= 150]
        lowest = row["speed"] == min(r["speed"] for r in near)
        dropped = max(r["speed"] for r in near) - row["speed"] >= 25
        far = not slow or row["distance_m"] - slow[-1]["distance_m"] > 150
        if 0 < i < len(a) - 1 and row["distance_m"] < end and lowest and dropped and far:
            slow.append(row)
    points = [r["distance_m"] for r in slow]
    edges = [0.0, *((x + y) / 2 for x, y in zip(points, points[1:], strict=False)), end]
    at = dict(delta)
    step = delta[1][0] - delta[0][0] if len(delta) > 1 else 1

    def value(distance):
        return at.get(round(distance / step) * step, delta[-1][1])

    result = []
    for n, (apex, start, stop) in enumerate(zip(slow, edges, edges[1:], strict=False), 1):
        window = [r for r in b if abs(r["distance_m"] - apex["distance_m"]) <= 100]
        result.append(
            {
                "slow_point": n,
                "at_m": round(apex["distance_m"]),
                "min_speed_a": apex["speed"],
                "min_speed_b": min((r["speed"] for r in window), default=None)
                or nearest(b, apex["distance_m"])["speed"],
                "b_lost_s": round(value(stop) - value(start), 3),
            }
        )
    return result
