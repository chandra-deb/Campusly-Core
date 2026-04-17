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
PASS="${STUDENT_PASS:-LinuxStamp2026A}"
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

create_student() {
	local email="$1"
	local name="$2"
	local dept="$3"
	local uni_id="$4"
	local year="$5"

	local reg_payload
	reg_payload="$(jq -nc \
		--arg email "$email" \
		--arg password "$PASS" \
		--arg name "$name" \
		--arg sid "$uni_id" \
		--arg dept "$dept" \
		--argjson year "$year" \
		'{"email":$email,"password":$password,"name":$name,"student_id":$sid,"department":$dept,"year":$year}')"

	api_call POST "/auth/register" "" "$reg_payload"
	expect_status "201" "register student"

	local login_payload
	login_payload="$(jq -nc --arg email "$email" --arg password "$PASS" '{"email":$email,"password":$password}')"
	api_call POST "/auth/login" "" "$login_payload"
	expect_status "200" "login student"

	local token
	token="$(json_get_required '.access_token' 'student access token')"
	echo "${email}|${uni_id}|${token}"
}

create_track() {
	local activity_id="$1"
	local token="$2"
	local name="$3"
	local question_id="$4"
	local question_label="$5"

	local payload
	payload="$(jq -nc \
		--arg name "$name" \
		--arg question_id "$question_id" \
		--arg question_label "$question_label" \
		'{
			"name": $name,
			"description": "Advanced Linux Lab track",
			"display_order": 1,
			"requires_approval": false,
			"max_participants": 60,
			"has_waitlist": true,
			"waitlist_max": 60,
			"questionnaire_schema": {
				"title": $name,
				"description": "Short motivation question",
				"questions": [
					{
						"id": $question_id,
						"label": $question_label,
						"type": "text",
						"required": true,
						"min_length": 2,
						"max_length": 120
					}
				]
			}
		}')"

	api_call POST "/activities/${activity_id}/tracks" "$token" "$payload"
	expect_status "201" "create registration track"
	json_get_required '.id' 'track id'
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

create_window() {
	local session_id="$1"
	local token="$2"
	local opens_at="$3"
	local closes_at="$4"

	local payload
	payload="$(jq -nc \
		--arg opens_at "$opens_at" \
		--arg closes_at "$closes_at" \
		'{"is_live":false,"opens_at":$opens_at,"closes_at":$closes_at,"attendance_mode":"STATIC_QR"}')"

	api_call POST "/attendance/sessions/${session_id}/windows" "$token" "$payload"
	expect_status "201" "create attendance window"

	local window_id
	local qr_token
	window_id="$(json_get_required '.id' 'window id')"
	qr_token="$(json_get_required '.qr_token' 'window qr token')"
	echo "${window_id}|${qr_token}"
}

urlencode() {
	jq -rn --arg v "$1" '$v|@uri'
}

echo "[1/13] Logging in as president"
PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(json_get_required '.access_token' 'president access token')"

echo "[2/13] Resolving president organization"
api_call GET "/auth/me" "$PRES_TOKEN"
expect_status "200" "get president profile"
ORG_ID="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
if [[ -z "$ORG_ID" ]]; then
	echo "FAILED: president account has no active PRESIDENT role" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[3/13] Creating student account with real-looking profile"
STUDENT_EMAIL="wang.liyan.ebpf.${TS}@nuist.edu.cn"
STUDENT_NAME="Wang Liyan"
STUDENT_UNI_ID="2026EBPF${TS}"
STUDENT_INFO="$(create_student "$STUDENT_EMAIL" "$STUDENT_NAME" "CST" "$STUDENT_UNI_ID" 2)"
IFS='|' read -r STUDENT_EMAIL STUDENT_UNI_ID STUDENT_TOKEN <<< "$STUDENT_INFO"

echo "[4/13] Creating Advanced Linux training activity"
ACT_START="$(date -u -d '-1 hour' +%Y-%m-%dT%H:%M:%SZ)"
ACT_END="$(date -u -d '+8 day' +%Y-%m-%dT%H:%M:%SZ)"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Advanced Linux eBPF and Kernel Internals ${TS}" \
	--arg description "An intensive deep-dive course focusing on Linux eBPF, network tunneling, process scheduling, and kernel module development." \
	--arg start_date "$ACT_START" \
	--arg end_date "$ACT_END" \
	'{
		"org_id": $org_id,
		"title": $title,
		"description": $description,
		"type": "WORKSHOP",
		"has_waitlist": true,
		"waitlist_max": 20,
		"start_date": $start_date,
		"end_date": $end_date
	}')"

api_call POST "/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create advanced linux training activity"
ACTIVITY_ID="$(json_get_required '.id' 'activity id')"

echo "[5/13] Creating 5 activity sessions"
DAY1_DATE="$(date -u +%Y-%m-%d)"
DAY2_DATE="$(date -u -d '+1 day' +%Y-%m-%d)"
DAY3_DATE="$(date -u -d '+2 day' +%Y-%m-%d)"
DAY4_DATE="$(date -u -d '+3 day' +%Y-%m-%d)"
DAY5_DATE="$(date -u -d '+4 day' +%Y-%m-%d)"

DAY1_START="$(date -u -d '-40 minutes' +%Y-%m-%dT%H:%M:%SZ)"
DAY1_END="$(date -u -d '+80 minutes' +%Y-%m-%dT%H:%M:%SZ)"
DAY2_START="${DAY2_DATE}T09:00:00Z"
DAY2_END="${DAY2_DATE}T11:00:00Z"
DAY3_START="${DAY3_DATE}T09:00:00Z"
DAY3_END="${DAY3_DATE}T11:00:00Z"
DAY4_START="${DAY4_DATE}T09:00:00Z"
DAY4_END="${DAY4_DATE}T11:00:00Z"
DAY5_START="${DAY5_DATE}T09:00:00Z"
DAY5_END="${DAY5_DATE}T11:00:00Z"

SESSION_1_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY1_DATE" "$DAY1_START" "$DAY1_END" "Kernel Lab Server Room")"
SESSION_2_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY2_DATE" "$DAY2_START" "$DAY2_END" "Kernel Lab Server Room")"
SESSION_3_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY3_DATE" "$DAY3_START" "$DAY3_END" "Kernel Lab Server Room")"
SESSION_4_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY4_DATE" "$DAY4_START" "$DAY4_END" "Kernel Lab Server Room")"
SESSION_5_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY5_DATE" "$DAY5_START" "$DAY5_END" "Kernel Lab Server Room")"

echo "[6/13] Adding 3 Stamp Rules (PER_SESSION, SESSION_RANGE, ALL_SESSIONS)"
RULE_PER_PAYLOAD='{"rule_type":"PER_SESSION","name":"Daily C Hacker Stamp","description":"One stamp per attended kernel session"}'
RULE_RANGE_PAYLOAD='{"rule_type":"SESSION_RANGE","name":"eBPF Core Completion","description":"Attend at least 3 out of 5 sessions","required_sessions":3,"from_session_number":1,"to_session_number":5}'
RULE_ALL_PAYLOAD='{"rule_type":"ALL_SESSIONS","name":"Kernel Master Architect","description":"Complete all 5 sessions perfectly"}'

api_call POST "/activities/${ACTIVITY_ID}/stamp-rules" "$PRES_TOKEN" "$RULE_PER_PAYLOAD"
expect_status "201" "create per-session rule"
RULE_PER_ID="$(json_get_required '.id' 'per-session rule id')"

api_call POST "/activities/${ACTIVITY_ID}/stamp-rules" "$PRES_TOKEN" "$RULE_RANGE_PAYLOAD"
expect_status "201" "create range rule"
RULE_RANGE_ID="$(json_get_required '.id' 'range rule id')"

api_call POST "/activities/${ACTIVITY_ID}/stamp-rules" "$PRES_TOKEN" "$RULE_ALL_PAYLOAD"
expect_status "201" "create all-sessions rule"
RULE_ALL_ID="$(json_get_required '.id' 'all-sessions rule id')"

echo "[7/13] Creating participant track"
TRACK_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "eBPF Enthusiast Track" "ebpf_goal" "What eBPF feature excites you the most?")"

echo "[8/13] Publishing activity"
api_call PATCH "/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish activity"

echo "[9/13] Registering student to the activity"
REGISTER_PAYLOAD="$(jq -nc --argjson track_id "$TRACK_ID" --arg qid "ebpf_goal" --arg ans "XDP high-performance packet processing." '{"track_id":$track_id,"answers":{($qid):$ans}}')"
api_call POST "/activities/${ACTIVITY_ID}/register" "$STUDENT_TOKEN" "$REGISTER_PAYLOAD"
expect_status "201" "register student"
REG_STATUS="$(json_get_required '.status' 'registration status')"
if [[ "$REG_STATUS" != "REGISTERED" ]]; then
	echo "FAILED: expected REGISTERED, got ${REG_STATUS}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[10/13] Creating and using day-1 attendance window"
WIN_OPEN="$(date -u -d '-20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WIN_CLOSE="$(date -u -d '+20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WIN_INFO="$(create_window "$SESSION_1_ID" "$PRES_TOKEN" "$WIN_OPEN" "$WIN_CLOSE")"
IFS='|' read -r WINDOW_1_ID WINDOW_1_TOKEN <<< "$WIN_INFO"

ENC_TOKEN="$(urlencode "$WINDOW_1_TOKEN")"
api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "check attendance eligibility"
STATUS_BEFORE="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$STATUS_BEFORE" != "ready" && "$STATUS_BEFORE" != "completed" ]]; then
	echo "FAILED: unexpected status before attendance mark: ${STATUS_BEFORE}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$STATUS_BEFORE" == "ready" ]]; then
	MARK_PAYLOAD="$(jq -nc --arg token "$WINDOW_1_TOKEN" '{"token":$token}')"
	api_call POST "/attendance/mark" "$STUDENT_TOKEN" "$MARK_PAYLOAD"
	expect_status "200" "mark day-1 attendance"
fi

api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "check attendance status after mark"
STATUS_AFTER="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$STATUS_AFTER" != "completed" ]]; then
	echo "FAILED: expected completed after attendance mark, got ${STATUS_AFTER}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[11/13] Verifying day-1 per-session stamp outcome in progress"
api_call GET "/activities/${ACTIVITY_ID}/progress" "$STUDENT_TOKEN"
expect_status "200" "get student progress"

TOTAL_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.total_sessions // 0')"
COMPLETED_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.completed_sessions // 0')"
TOTAL_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.total_windows // 0')"
ATTENDED_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.attended_windows // 0')"
PER_PENDING="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_pending // 0')"
PER_ISSUED="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_issued // 0')"
TOTAL_EARNED="$(echo "$LAST_BODY" | jq -r '.stamp_status.total_stamps_earned // 0')"
ELIGIBLE_SESSIONS="$(echo "$LAST_BODY" | jq -c '[.stamp_status.rules[] | select(.rule_type=="PER_SESSION")][0].eligible_session_numbers // []')"

if [[ "$TOTAL_SESSIONS" -ne 5 ]]; then
	echo "FAILED: expected 5 total sessions, got ${TOTAL_SESSIONS}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$COMPLETED_SESSIONS" -lt 1 || "$TOTAL_WINDOWS" -lt 1 || "$ATTENDED_WINDOWS" -lt 1 ]]; then
	echo "FAILED: day-1 attendance summary is not reflected" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$PER_PENDING" -lt 1 || "$PER_ISSUED" -ne 0 || "$TOTAL_EARNED" -ne 0 ]]; then
	echo "FAILED: expected per-session pending>=1 and no issued/earned stamps" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$ELIGIBLE_SESSIONS" != *"1"* ]]; then
	echo "FAILED: expected eligible_session_numbers to include day-1 session number" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[12/13] Building metadata"
METADATA_FILE="${METADATA_FILE:-/tmp/cams_linux_ebpf_training_day1_stamp_${TS}.json}"
SUMMARY="$(jq -nc \
	--arg base "${BASE}${API_PREFIX}" \
	--arg president_email "$PRES_EMAIL" \
	--arg student_email "$STUDENT_EMAIL" \
	--arg student_password "$PASS" \
	--arg student_id "$STUDENT_UNI_ID" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson track_id "$TRACK_ID" \
	--argjson session_1_id "$SESSION_1_ID" \
	--argjson session_2_id "$SESSION_2_ID" \
	--argjson session_3_id "$SESSION_3_ID" \
	--argjson session_4_id "$SESSION_4_ID" \
	--argjson session_5_id "$SESSION_5_ID" \
	--argjson window_1_id "$WINDOW_1_ID" \
	--argjson per_rule_id "$RULE_PER_ID" \
	--argjson range_rule_id "$RULE_RANGE_ID" \
	--argjson all_rule_id "$RULE_ALL_ID" \
	--arg reg_status "$REG_STATUS" \
	--arg status_before "$STATUS_BEFORE" \
	--arg status_after "$STATUS_AFTER" \
	--argjson total_sessions "$TOTAL_SESSIONS" \
	--argjson completed_sessions "$COMPLETED_SESSIONS" \
	--argjson per_pending "$PER_PENDING" \
	--argjson per_issued "$PER_ISSUED" \
	--argjson total_earned "$TOTAL_EARNED" \
	--argjson eligible_sessions "$ELIGIBLE_SESSIONS" \
	'{
		"base_api": $base,
		"president": {"email": $president_email},
		"test_student": {
			"email": $student_email,
			"password": $student_password,
			"student_id": $student_id,
			"name": "Wang Liyan"
		},
		"activity": {
			"title": "Advanced Linux eBPF and Kernel Internals",
			"activity_id": $activity_id,
			"track_id": $track_id,
			"session_ids": [$session_1_id, $session_2_id, $session_3_id, $session_4_id, $session_5_id],
			"day1_window_id": $window_1_id
		},
		"rules": {
			"per_session_rule_id": $per_rule_id,
			"range_rule_id": $range_rule_id,
			"all_sessions_rule_id": $all_rule_id
		},
		"checks": {
			"registration_status": $reg_status,
			"attendance_check_before": $status_before,
			"attendance_check_after": $status_after,
			"summary_total_sessions": $total_sessions,
			"summary_completed_sessions": $completed_sessions,
			"per_session_stamps_pending": $per_pending,
			"per_session_stamps_issued": $per_issued,
			"total_stamps_earned": $total_earned,
			"eligible_session_numbers": $eligible_sessions
		},
		"note": "Current API exposes eligibility/pending for stamps; issuance is not performed in this flow."
	}')"

echo "$SUMMARY" | jq '.' > "$METADATA_FILE"

echo "[13/13] Completed"
echo ""
echo "==== ADVANCED LINUX TRAINING DAY-1 STAMP FLOW SUMMARY ===="
echo "Activity: Advanced Linux eBPF and Kernel Internals"
echo "Activity ID: ${ACTIVITY_ID}"
echo "Sessions (5): ${SESSION_1_ID}, ${SESSION_2_ID}, ${SESSION_3_ID}, ${SESSION_4_ID}, ${SESSION_5_ID}"
echo "Test student: ${STUDENT_NAME} (${STUDENT_EMAIL})"
echo "Password: ${PASS}"
echo "Progress endpoint: ${BASE}${API_PREFIX}/activities/${ACTIVITY_ID}/progress"
echo "Metadata file: ${METADATA_FILE}"
echo "=================================================="

echo "$SUMMARY"
echo "METADATA_FILE=$METADATA_FILE"
echo "ADVANCED_LINUX_TRAINING_DAY1_STAMP_FLOW_SUCCESS"
