"""The decision log: what the agent said, and whether its predictions came true."""

from datetime import UTC, datetime

from psycopg.types.json import Jsonb

RECOMMENDATIONS = ("box_now", "stay_out", "push", "manage_tyres", "defend", "no_action")
PREDICTIONS = ("finishes_ahead", "passes_within", "pits_within")

PREDICTION_SCHEMA = {
    "type": "object",
    "description": "One checkable claim. It is scored automatically once the replay gets there.",
    "properties": {
        "type": {"type": "string", "enum": list(PREDICTIONS)},
        "driver": {"type": "string", "description": "Three-letter code"},
        "other": {
            "type": "string",
            "description": "The other car (finishes_ahead, passes_within)",
        },
        "laps": {"type": "integer", "description": "Window (passes_within, pits_within)"},
        "probability": {"type": "number", "description": "0 to 1 that the claim is true"},
    },
    "required": ["type", "driver", "probability"],
}
CALL_SCHEMA = {
    "type": "object",
    "properties": {
        "driver": {"type": "string", "description": "Our car, three-letter code"},
        "recommendation": {"type": "string", "enum": list(RECOMMENDATIONS)},
        "message": {
            "type": "string",
            "description": "What the engineer would say on the radio. At most 25 words.",
        },
        "confidence": {"type": "number", "description": "0 to 1"},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "description": "Tool the number came from"},
                    "fact": {"type": "string", "description": "The number and what it means"},
                },
                "required": ["tool", "fact"],
            },
        },
        "prediction": PREDICTION_SCHEMA,
    },
    "required": ["driver", "recommendation", "message", "confidence", "evidence"],
}


class BadCall(ValueError):
    """The model's answer does not have the agreed shape."""


def _probability(value, name: str) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise BadCall(f"{name} must be a number from 0 to 1")
    return float(value)


def check(call, codes: dict[str, int]) -> dict:
    """Validate a call from a model. `codes`: driver code -> number."""
    if not isinstance(call, dict):
        raise BadCall("the answer must be a JSON object")

    def driver(value) -> int:
        if not isinstance(value, str) or value.upper() not in codes:
            raise BadCall(f"unknown driver: {value!r}")
        return codes[value.upper()]

    if call.get("recommendation") not in RECOMMENDATIONS:
        raise BadCall(f"recommendation must be one of {', '.join(RECOMMENDATIONS)}")
    message = call.get("message")
    if not isinstance(message, str) or not 0 < len(message) <= 400:
        raise BadCall("message must be a text of at most 400 characters")
    evidence = call.get("evidence")
    if (
        not isinstance(evidence, list)
        or not evidence
        or not all(
            isinstance(e, dict)
            and isinstance(e.get("tool"), str)
            and isinstance(e.get("fact"), str)
            for e in evidence
        )
    ):
        raise BadCall('evidence must be a non-empty list of {"tool", "fact"}')
    result = {
        "driver_number": driver(call.get("driver")),
        "recommendation": call["recommendation"],
        "message": message,
        "confidence": _probability(call.get("confidence"), "confidence"),
        "evidence": [{"tool": e["tool"], "fact": e["fact"]} for e in evidence],
        "prediction": None,
    }
    claim = call.get("prediction")
    if claim is not None:
        if not isinstance(claim, dict) or claim.get("type") not in PREDICTIONS:
            raise BadCall(f"prediction.type must be one of {', '.join(PREDICTIONS)}")
        checked = {
            "type": claim["type"],
            "driver": driver(claim.get("driver")),
            "probability": _probability(claim.get("probability"), "prediction.probability"),
        }
        if claim["type"] != "pits_within":
            checked["other"] = driver(claim.get("other"))
            if checked["other"] == checked["driver"]:
                raise BadCall("prediction needs two different drivers")
        if claim["type"] != "finishes_ahead":
            if type(claim.get("laps")) is not int or not 1 <= claim["laps"] <= 100:
                raise BadCall("prediction.laps must be a whole number from 1 to 100")
            checked["laps"] = claim["laps"]
        result["prediction"] = checked
    return result


def laps_done(conn, session: int, driver: int) -> int:
    return conn.execute(
        "SELECT coalesce(max(lap_number), 0) AS n FROM laps"
        " WHERE session_key = %s AND driver_number = %s",
        [session, driver],
    ).fetchone()["n"]


def save(conn, session: int, clock: float, model: str, call: dict, blind: bool = True) -> int:
    prediction = call["prediction"]
    if prediction:  # the window counts from where that driver is now
        prediction = prediction | {"from_lap": laps_done(conn, session, prediction["driver"])}
    return conn.execute(
        """INSERT INTO agent_calls (session_key, at, lap, driver_number, model, recommendation,
                                    message, confidence, evidence, prediction, blind)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        [
            session,
            datetime.fromtimestamp(clock, UTC),
            laps_done(conn, session, call["driver_number"]),
            call["driver_number"],
            model[:80],
            call["recommendation"],
            call["message"],
            call["confidence"],
            Jsonb(call["evidence"]),
            Jsonb(prediction) if prediction else None,
            blind,
        ],
    ).fetchone()["id"]


def outcome(conn, session: int, claim: dict, finished: bool) -> bool | None:
    """Did the claim come true? None: not decided yet at the replay clock."""
    driver, other = claim["driver"], claim.get("other")
    if claim["type"] == "finishes_ahead":
        if not finished:
            return None
        order = {
            r["driver_number"]: r["position"]
            for r in conn.execute(
                "SELECT driver_number, position FROM timing_tower WHERE session_key = %s",
                [session],
            )
        }
        return (order.get(driver) or 99) < (order.get(other) or 99)
    first, last = claim["from_lap"] + 1, claim["from_lap"] + claim["laps"]
    done = laps_done(conn, session, driver)
    if claim["type"] == "pits_within":
        hit = conn.execute(
            """SELECT 1 FROM pit_stops WHERE session_key = %s AND driver_number = %s
               AND lap_number BETWEEN %s AND %s LIMIT 1""",
            [session, driver, first, last],
        ).fetchone()
        # a stop is recorded at pit exit, so wait for the lap after the window
        return True if hit else False if finished or done > last else None
    hit = conn.execute(
        """SELECT 1 FROM laps l
           CROSS JOIN LATERAL (
               SELECT l.date_start + make_interval(secs => l.lap_duration) AS ended) e
           CROSS JOIN LATERAL (
               SELECT position FROM positions p WHERE p.session_key = l.session_key
                 AND p.driver_number = l.driver_number AND p.ts <= e.ended
               ORDER BY ts DESC LIMIT 1) mine
           CROSS JOIN LATERAL (
               SELECT position FROM positions p WHERE p.session_key = l.session_key
                 AND p.driver_number = %s AND p.ts <= e.ended
               ORDER BY ts DESC LIMIT 1) theirs
           WHERE l.session_key = %s AND l.driver_number = %s AND l.lap_number BETWEEN %s AND %s
             AND l.lap_duration IS NOT NULL AND mine.position < theirs.position LIMIT 1""",
        [other, session, driver, first, last],
    ).fetchone()
    return True if hit else False if finished or done >= last else None


def log(conn, session: int, clock: float, finished: bool) -> list[dict]:
    """Calls made up to the replay clock, newest first, with their score so far."""
    rows = conn.execute(
        """SELECT c.id, extract(epoch FROM c.at)::double precision AS at, c.lap,
                  c.driver_number, d.code AS driver, c.model, c.recommendation, c.message,
                  c.confidence, c.evidence, c.prediction, c.blind
           FROM agent_calls c LEFT JOIN drivers d USING (session_key, driver_number)
           WHERE c.session_key = %s AND c.at <= %s ORDER BY c.at DESC, c.id DESC LIMIT 100""",
        [session, datetime.fromtimestamp(clock, UTC)],
    ).fetchall()
    for row in rows:
        claim = row["prediction"]
        row["came_true"] = outcome(conn, session, claim, finished) if claim else None
    return rows


def brier(pairs: list[tuple[float, bool]]) -> float | None:
    """Mean squared error of probabilities. 0 is perfect; always saying 50% scores 0.25."""
    return sum((p - hit) ** 2 for p, hit in pairs) / len(pairs) if pairs else None
