#!/usr/bin/env bash
# Start a preview server, run the read-only posture report, and screenshot
# the Cybersecurity page into .scratch/posture.png. Stops the server after.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-5057}"

bash scripts/serve-preview.sh "$PORT" > .scratch/preview-posture.log 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT

echo "Waiting for server on $PORT"
for _ in $(seq 1 40); do
  curl -s "http://127.0.0.1:$PORT/api/posture/report" >/dev/null && break
  sleep 0.5
done

echo "Running posture report"
curl -s -X POST "http://127.0.0.1:$PORT/api/posture/scan" >/dev/null
for _ in $(seq 1 240); do
  curl -s "http://127.0.0.1:$PORT/api/posture/report" | grep -q '"status":"complete"' && break
  sleep 0.5
done

BUDGET_MS=6000 bash scripts/screenshot-page.sh "http://127.0.0.1:$PORT/app/cybersecurity" posture 1400,2600
echo "Done"
