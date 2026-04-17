#!/usr/bin/env bash
set -euo pipefail

RAW_BASE="${BASE_URL:-https://dev.nuistcams.me/api}"
BASE="${RAW_BASE%/}"
API_PREFIX="${API_PREFIX:-/api}"
if [[ "$BASE" == */api ]]; then
	BASE="${BASE%/api}"
	API_PREFIX="/api"
fi

TS="$(date +%s)"
PRES_EMAIL="${PRESIDENT_EMAIL:-202353080101@nuist.edu.cn}"
PRES_PASS="${PRESIDENT_PASSWORD:-unknown123}"

LAST_STATUS=""
LAST_BODY=""

api_call() {
	local method="$1"
	local path="$2"
	local token="${3:-}"
	local data="${4:-}"

	local -a args
	args=(
		-sS
		-w $'\nHTTP_STATUS:%{http_code}'
		-X "$method"
		"${BASE}${API_PREFIX}${path}"
		-H "Content-Type: application/json"
	)

	if [[ -n "$token" ]]; then
		args+=( -H "Authorization: Bearer ${token}" )
	fi
	if [[ -n "$data" ]]; then
		args+=( -d "$data" )
	fi

	local response
	response="$(curl "${args[@]}")"
	LAST_STATUS="${response##*HTTP_STATUS:}"
	LAST_BODY="${response%HTTP_STATUS:*}"
	LAST_BODY="${LAST_BODY%$'\n'}"
}

expect_status() {
	local expected="$1"
	local label="$2"
	if [[ "$LAST_STATUS" != "$expected" ]]; then
		echo "FAILED: ${label} (expected HTTP ${expected}, got ${LAST_STATUS})" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi
}

json_get_required() {
	local expr="$1"
	local label="$2"
	local value
	value="$(echo "$LAST_BODY" | jq -r "$expr")"
	if [[ -z "$value" || "$value" == "null" ]]; then
		echo "FAILED: missing ${label}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi
	echo "$value"
}

create_session() {
	local activity_id="$1"
	local token="$2"
	local session_date="$3"
	local start_time="$4"
	local end_time="$5"
	local location="$6"

	local payload
	payload="$(jq -nc \
		--arg session_date "$session_date" \
		--arg start_time "$start_time" \
		--arg end_time "$end_time" \
		--arg location "$location" \
		'{"session_date":$session_date,"start_time":$start_time,"end_time":$end_time,"location":$location}')"

	api_call POST "/activities/${activity_id}/sessions" "$token" "$payload"
	expect_status "201" "create session"
	json_get_required '.id' 'session id'
}

echo "[1/4] Logging in as president"
PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(json_get_required '.access_token' 'president access token')"

echo "[2/4] Resolving president organization"
api_call GET "/auth/me" "$PRES_TOKEN"
expect_status "200" "get president profile"
ORG_ID="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
if [[ -z "$ORG_ID" ]]; then
	echo "FAILED: president account has no active PRESIDENT role" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[3/4] Creating Draft Activity"
ACT_START="$(date -u -d '+5 day' +%Y-%m-%dT%H:%M:%SZ)"
ACT_END="$(date -u -d '+10 day' +%Y-%m-%dT%H:%M:%SZ)"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Advanced Linux Training (Draft) ${TS}" \
	--arg description "A placeholder seminar currently in the planning phase. Will be published later." \
	--arg start_date "$ACT_START" \
	--arg end_date "$ACT_END" \
	'{
		"org_id": $org_id,
		"title": $title,
		"description": $description,
		"type": "SEMINAR",
		"has_waitlist": false,
		"start_date": $start_date,
		"end_date": $end_date
	}')"

api_call POST "/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create draft activity"
ACTIVITY_ID="$(json_get_required '.id' 'activity id')"

echo "[4/4] Creating 5 activity sessions"
DAY1_DATE="$(date -u -d '+5 day' +%Y-%m-%d)"
DAY2_DATE="$(date -u -d '+6 day' +%Y-%m-%d)"
DAY3_DATE="$(date -u -d '+7 day' +%Y-%m-%d)"
DAY4_DATE="$(date -u -d '+8 day' +%Y-%m-%d)"
DAY5_DATE="$(date -u -d '+9 day' +%Y-%m-%d)"

DAY1_START="${DAY1_DATE}T14:00:00Z"
DAY1_END="${DAY1_DATE}T16:00:00Z"
DAY2_START="${DAY2_DATE}T14:00:00Z"
DAY2_END="${DAY2_DATE}T16:00:00Z"
DAY3_START="${DAY3_DATE}T14:00:00Z"
DAY3_END="${DAY3_DATE}T16:00:00Z"
DAY4_START="${DAY4_DATE}T14:00:00Z"
DAY4_END="${DAY4_DATE}T16:00:00Z"
DAY5_START="${DAY5_DATE}T14:00:00Z"
DAY5_END="${DAY5_DATE}T16:00:00Z"

SESSION_1_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY1_DATE" "$DAY1_START" "$DAY1_END" "TBD Room")"
SESSION_2_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY2_DATE" "$DAY2_START" "$DAY2_END" "TBD Room")"
SESSION_3_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY3_DATE" "$DAY3_START" "$DAY3_END" "TBD Room")"
SESSION_4_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY4_DATE" "$DAY4_START" "$DAY4_END" "TBD Room")"
SESSION_5_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY5_DATE" "$DAY5_START" "$DAY5_END" "TBD Room")"

echo ""
echo "==== DRAFT ACTIVITY CREATION SUMMARY ===="
echo "Activity: Advanced Linux Training (Draft) ${TS}"
echo "Activity ID: ${ACTIVITY_ID}"
echo "Status: DRAFT (Not published)"
echo "Sessions (5): ${SESSION_1_ID}, ${SESSION_2_ID}, ${SESSION_3_ID}, ${SESSION_4_ID}, ${SESSION_5_ID}"
echo "========================================="
echo "DRAFT_ACTIVITY_FLOW_SUCCESS"
