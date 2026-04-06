#!/bin/bash
# Run N registration evaluation workers in parallel.
# Usage: ./run_evaluation_workers.sh [worker_count]

WORKER_COUNT=${1:-2}

if ! [[ "$WORKER_COUNT" =~ ^[0-9]+$ ]] || [ "$WORKER_COUNT" -lt 1 ]; then
  echo "Invalid worker_count: $WORKER_COUNT"
  echo "Usage: ./run_evaluation_workers.sh [worker_count>=1]"
  exit 1
fi

echo "Starting $WORKER_COUNT evaluation workers..."

PIDS=()
for i in $(seq 1 "$WORKER_COUNT"); do
  python -m app.workers.registration_evaluation_worker &
  pid=$!
  PIDS+=("$pid")
  echo "Started evaluation worker #$i with PID $pid"
done

cleanup() {
  echo "Stopping evaluation workers..."
  for pid in "${PIDS[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  exit 0
}

trap cleanup SIGINT SIGTERM
wait
