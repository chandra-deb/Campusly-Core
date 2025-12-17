#!/bin/bash
# Run 4 registration workers in parallel for maximum throughput

echo "🚀 Starting 4 registration workers..."

# Start workers in background
python -m app.workers.registration_worker &
WORKER1=$!

python -m app.workers.registration_worker &
WORKER2=$!

python -m app.workers.registration_worker &
WORKER3=$!

python -m app.workers.registration_worker &
WORKER4=$!

echo "✅ Started 4 workers: $WORKER1, $WORKER2, $WORKER3, $WORKER4"
echo "Press Ctrl+C to stop all workers"

# Wait for Ctrl+C
trap "kill $WORKER1 $WORKER2 $WORKER3 $WORKER4; exit" SIGINT SIGTERM

wait
