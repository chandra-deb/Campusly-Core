#!/bin/bash
# scripts/load_testing/run_all.sh

# Exit on error
set -e

echo "--- 🔋 CAMS LOAD TESTING PIPELINE ---"

# 0. Configuration
echo ""
read -p "Enter number of concurrent requests (users) [200]: " NUM_USERS
NUM_USERS=${NUM_USERS:-200}

read -p "Enter activity capacity [50]: " CAPACITY
CAPACITY=${CAPACITY:-50}

# 1. Prepare Data
echo ""
echo "Step 1: Preparing $NUM_USERS test users and tokens..."
uv run python scripts/load_testing/prepare_data.py --count $NUM_USERS

# 2. Run Burst Test
echo ""
echo "Step 2: Running high-concurrency burst test ($NUM_USERS reqs -> $CAPACITY spots)..."

# We use 'tee' to show output to user while capturing it to a file
# This allows interaction while still letting us grep for the Activity ID later
# Note: We use python -u (unbuffered) to ensure smooth piping
uv run python -u scripts/load_testing/run_burst.py --requests $NUM_USERS --capacity $CAPACITY | tee burst_output.log

# Capture activity ID from output
ACT_ID=$(grep "✅ Activity created and published: ID" burst_output.log | awk '{print $NF}')

if [ -z "$ACT_ID" ]; then
    echo "❌ Failed to detect Activity ID. Consistency check skipped."
    rm -f burst_output.log
    exit 1
fi

echo ""
echo "Step 3: Waiting for background worker to sync data (10 seconds)..."
sleep 10

# 4. Verify Consistency
echo ""
echo "Step 4: Verifying data integrity in DB..."
uv run python scripts/load_testing/verify_consistency.py $ACT_ID

rm -f burst_output.log
echo ""
echo "--- ✅ LOAD TESTING COMPLETE ---"