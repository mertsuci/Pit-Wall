#!/usr/bin/env bash
set -euo pipefail
session=$1 drivers=$2
counts() {
  docker compose exec -T db psql -U f1 -d f1 -tAc \
    "SELECT (SELECT count(*) FROM car_data WHERE session_key=$session) || ' ' ||
            (SELECT count(*) FROM laps WHERE session_key=$session)"
}
run() {
  docker compose run --rm replay python -m f1tp.replay --session "$session" --drivers "$drivers"
  docker compose run --rm status
}
run; first=$(counts)
run; second=$(counts)
echo "after 1st replay (car_data laps): $first"
echo "after 2nd replay (car_data laps): $second"
[[ "$first" == "$second" && "$first" != "0 0" ]] && echo "PASS" || { echo "FAIL"; exit 1; }
