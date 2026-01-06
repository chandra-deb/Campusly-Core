#!/bin/bash
#
# QR Attendance Load Test Runner
# Orchestrates: data setup → monitoring → load test → results
#

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
STUDENTS=${1:-150}  # Default 150 students
API_URL=${2:-"http://localhost:8000/api"}
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo -e "${BLUE}============================================================${NC}"
echo -e "${BLUE}QR ATTENDANCE LOAD TEST RUNNER${NC}"
echo -e "${BLUE}============================================================${NC}"
echo ""
echo "Configuration:"
echo "  Students: $STUDENTS"
echo "  API URL: $API_URL"
echo ""

# Check if server is running
echo -e "${YELLOW}Checking if API server is running...${NC}"
if ! curl -s "${API_URL%/api}/health" > /dev/null 2>&1; then
    echo -e "${RED}❌ API server is not responding at $API_URL${NC}"
    echo "Please start the server first:"
    echo "  docker-compose up backend"
    echo "  OR"
    echo "  python main.py"
    exit 1
fi
echo -e "${GREEN}✅ API server is running${NC}"
echo ""

# Step 1: Setup test data
echo -e "${BLUE}============================================================${NC}"
echo -e "${BLUE}STEP 1: Setting up test data${NC}"
echo -e "${BLUE}============================================================${NC}"
cd "$PROJECT_ROOT"

docker exec -w /app backend python scripts/setup_load_test_data.py --students $STUDENTS | tee /tmp/load_test_setup.log

# Extract QR token from setup output
QR_TOKEN=$(grep "QR Token:" /tmp/load_test_setup.log | awk '{print $3}')

if [ -z "$QR_TOKEN" ]; then
    echo -e "${RED}❌ Failed to extract QR token from setup${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}✅ Test data setup complete${NC}"
echo -e "   QR Token: ${YELLOW}$QR_TOKEN${NC}"
echo ""

# Step 2: Start connection monitoring in background
echo -e "${BLUE}============================================================${NC}"
echo -e "${BLUE}STEP 2: Starting database connection monitor${NC}"
echo -e "${BLUE}============================================================${NC}"

# Create log file
MONITOR_LOG="/tmp/load_test_monitor_$$.log"
docker exec -w /app backend python scripts/monitor_db_connections.py > "$MONITOR_LOG" 2>&1 &
MONITOR_PID=$!

echo -e "${GREEN}✅ Monitor started (PID: $MONITOR_PID)${NC}"
echo -e "   Logs: $MONITOR_LOG"
echo ""

# Trap to ensure monitor is killed on exit
trap "echo ''; echo 'Stopping monitor...'; kill $MONITOR_PID 2>/dev/null || true; echo '✅ Monitor stopped'" EXIT

# Give monitor time to start
sleep 2

# Step 3: Run load test
echo -e "${BLUE}============================================================${NC}"
echo -e "${BLUE}STEP 3: Running QR attendance load test${NC}"
echo -e "${BLUE}============================================================${NC}"
echo ""
echo -e "${YELLOW}⏳ Starting load test with $STUDENTS students...${NC}"
echo ""

docker exec -w /app backend python scripts/load_test_qr_attendance.py \
    --url "$API_URL" \
    --qr-token "$QR_TOKEN" \
    --students "$STUDENTS" \
    --concurrent 50 \
    --email-pattern "loadtest_{n}@university.edu" \
    --password "password123"

LOAD_TEST_EXIT_CODE=$?

# Step 4: Analysis and cleanup
echo ""
echo -e "${BLUE}============================================================${NC}"
echo -e "${BLUE}STEP 4: Post-test analysis${NC}"
echo -e "${BLUE}============================================================${NC}"
echo ""

# Stop monitor
kill $MONITOR_PID 2>/dev/null || true
echo -e "${GREEN}✅ Monitor stopped${NC}"

# Show monitor summary (last few entries)
echo ""
echo -e "${YELLOW}Database Connection Monitor Summary:${NC}"
echo -e "${YELLOW}(Last snapshot during test)${NC}"
tail -20 "$MONITOR_LOG"

# Check if results file exists
RESULTS_FILE="$SCRIPT_DIR/load_test_results.json"
if [ -f "$RESULTS_FILE" ]; then
    echo ""
    echo -e "${GREEN}✅ Results saved to: $RESULTS_FILE${NC}"
    
    # Extract key metrics using Python
    python3 << EOF
import json
import sys

try:
    with open('$RESULTS_FILE') as f:
        data = json.load(f)
    
    burst = data.get('burst_test', {})
    
    print("\n${BLUE}============================================================${NC}")
    print("${GREEN}📊 QUICK SUMMARY${NC}")
    print("${BLUE}============================================================${NC}")
    print(f"Total Requests:  {burst.get('total_requests', 0)}")
    print(f"Successful:      {burst.get('successful', 0)}")
    print(f"Failed:          {burst.get('failed', 0)}")
    print(f"Success Rate:    {burst.get('success_rate', 0):.1f}%")
    print(f"Avg Response:    {burst.get('avg_response_time', 0):.2f}ms")
    print("${BLUE}============================================================${NC}")
except Exception as e:
    print(f"${RED}Error reading results: {e}${NC}", file=sys.stderr)
EOF
fi

echo ""

# Final verdict
if [ $LOAD_TEST_EXIT_CODE -eq 0 ]; then
    echo -e "${GREEN}✅ Load test completed successfully!${NC}"
    echo ""
    echo -e "${BLUE}Next steps:${NC}"
    echo "  1. Review results: $RESULTS_FILE"
    echo "  2. Check monitor logs: $MONITOR_LOG"
    echo "  3. Analyze database performance"
    echo ""
    exit 0
else
    echo -e "${RED}❌ Load test failed with exit code $LOAD_TEST_EXIT_CODE${NC}"
    echo ""
    echo "Check the logs above for errors"
    exit $LOAD_TEST_EXIT_CODE
fi
