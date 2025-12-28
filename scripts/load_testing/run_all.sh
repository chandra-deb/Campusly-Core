#!/bin/bash
# scripts/load_testing/run_all.sh

# Exit on error
set -e

echo "--- 🔋 CAMS LOAD TESTING PIPELINE ---"

# 1. Prepare Data
echo "Step 1: Preparing test users and tokens..."
uv run python scripts/load_testing/prepare_data.py

# 2. Run Burst Test
echo ""
echo "Step 2: Running high-concurrency burst test..."

# We use 'tee' to show output to user while capturing it to a file
# This allows interaction while still letting us grep for the Activity ID later
uv run python scripts/load_testing/run_burst.py | tee burst_output.log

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