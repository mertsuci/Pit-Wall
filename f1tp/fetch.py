"""Download one race from the OpenF1 API into DATA_DIR/<session>/. Data stays on your machine.

OpenF1 data is CC BY-NC-SA 4.0 (https://openf1.org). This project is not affiliated with Formula 1.
"""

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from f1tp import config

API = "https://api.openf1.org/v1"


def get(endpoint: str, retries: int = 7, **params) -> list[dict]:
    url = f"{API}/{endpoint}?{urllib.parse.urlencode(params)}"
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=120) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            # 429 = rate limit, 5xx = transient
            if exc.code != 429 and exc.code < 500 or attempt == retries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries - 1:
                raise
        time.sleep(2**attempt)
    raise AssertionError("unreachable")


SESSION_ENDPOINTS = ("intervals", "position", "pit", "stints", "race_control", "weather")


def download(out: Path, name: str, endpoint: str, **params) -> None:
    path = out / f"{name}.json"
    if path.exists():
        print(f"cached  {path}")
        return
    rows = get(endpoint, **params)
    if not rows:
        raise SystemExit(f"OpenF1 returned no data for {name}")
    # Write then rename, so an interrupted download is never taken as cached
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows))
    tmp.replace(path)
    print(f"fetched {path} ({len(rows)} rows)")
    time.sleep(2)  # stay under the free-tier rate limit (30 requests a minute)


def fetch(session_key: int, drivers: list[int] | None, data_dir: Path) -> None:
    out = data_dir / str(session_key)
    out.mkdir(parents=True, exist_ok=True)
    if drivers is None:
        download(out, "drivers", "drivers", session_key=session_key)
        drivers = [d["driver_number"] for d in json.loads((out / "drivers.json").read_text())]
    for number in drivers:
        for endpoint in ("drivers", "laps", "car_data", "location"):
            params = {"session_key": session_key, "driver_number": number}
            download(out, f"{endpoint}_{number}", endpoint, **params)
    for endpoint in SESSION_ENDPOINTS:
        download(out, endpoint, endpoint, session_key=session_key)


def parse_drivers(value: str) -> list[int] | None:
    """Comma-separated driver numbers, or "all" (None)."""
    return None if value == "all" else [int(v) for v in value.split(",")]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=int, default=9590, help="OpenF1 session_key")
    parser.add_argument("--drivers", type=parse_drivers, default=[16, 81])
    args = parser.parse_args()
    fetch(args.session, args.drivers, Path(config.DATA_DIR))


if __name__ == "__main__":
    main()
