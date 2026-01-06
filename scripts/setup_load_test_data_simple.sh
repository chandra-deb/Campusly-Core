#!/bin/bash
#
# Simplified Load Test Data Setup
# Uses existing working scripts for student creation and registration
#

set -e

# Configuration
STUDENTS=${1:-150}
API_URL=${2:-"http://localhost:8000/api"}
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo "============================================================"
echo "QR ATTENDANCE LOAD TEST - DATA SETUP (SIMPLIFIED)"
echo "============================================================"
echo "Configuration:"
echo "  Students: $STUDENTS"
echo "  API URL: $API_URL"
echo ""

# Step 1: Create students using existing script
echo "Step 1: Creating $STUDENTS test students..."
docker exec -w /app backend python scripts/create_random_students.py \
    --url "$API_URL" \
    --count "$STUDENTS"

echo ""
echo "✅ Students created"
echo ""

# Step 2: Create organization, activity, session, window using Python helper
echo "Step 2: Creating test activity infrastructure..."
docker exec -w /app backend python scripts/setup_load_test_activity.py

# Extract QR token
QR_TOKEN=$(docker exec -w /app backend python scripts/setup_load_test_activity.py --get-token-only)

if [ -z "$QR_TOKEN" ]; then
    echo "❌ Failed to get QR token"
    exit 1
fi

echo ""
echo "✅ Activity infrastructure created"
echo "   QR Token: $QR_TOKEN"
echo ""

# Step 3: Get activity ID
ACTIVITY_ID=$(docker exec -w /app backend python scripts/setup_load_test_activity.py --get-activity-id)

echo "Step 3: Registering all students for activity $ACTIVITY_ID..."
docker exec -w /app backend python scripts/register_all_students_api.py \
    --api-url "$API_URL" \
    --activity-id "$ACTIVITY_ID" \
    --concurrency 50 \
    --default-password "password123"

echo ""
echo "============================================================"
echo "✅ LOAD TEST DATA SETUP COMPLETE"
echo "============================================================"
echo ""
echo "📊 Test Data Summary:"
echo "   Students: $STUDENTS"
echo "   Activity ID: $ACTIVITY_ID"
echo "   QR Token: $QR_TOKEN"
echo "   Default Password: password123"
echo ""
echo "💡 Save this QR token for load testing!"
echo ""
echo "To run the load test:"
echo "  ./scripts/run_attendance_load_test.sh $STUDENTS"
