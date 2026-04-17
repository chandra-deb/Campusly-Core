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
PASS="${STUDENT_PASS:-StampFlow2026A}"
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

expect_body_contains() {
	local needle="$1"
	local label="$2"
	if [[ "$LAST_BODY" != *"$needle"* ]]; then
		echo "FAILED: ${label} (response does not include: ${needle})" >&2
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
	qr_token="$(json_get_required '.qr_token' 'window qr_token')"
	echo "${window_id}|${qr_token}"
}

add_stamp_rule() {
	local activity_id="$1"
	local token="$2"
	local payload="$3"
	local label="$4"

	api_call POST "/activities/${activity_id}/stamp-rules" "$token" "$payload"
	expect_status "201" "create stamp rule ${label}"
	json_get_required '.id' "stamp rule id (${label})"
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
			"description": "Track for stamp eligibility full-flow test",
			"display_order": 1,
			"requires_approval": false,
			"max_participants": 30,
			"has_waitlist": true,
			"waitlist_max": 30,
			"questionnaire_schema": {
				"title": $name,
				"description": "Simple required answer",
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

urlencode() {
	jq -rn --arg v "$1" '$v|@uri'
}

echo "[1/14] Logging in as president"
PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(json_get_required '.access_token' 'president access token')"

echo "[2/14] Resolving president organization"
api_call GET "/auth/me" "$PRES_TOKEN"
expect_status "200" "get president profile"
ORG_ID="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
if [[ -z "$ORG_ID" ]]; then
	echo "FAILED: president account has no active PRESIDENT org role" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[3/14] Creating one test student"
STUDENT_EMAIL="stamp.flow.student.${TS}@nuist.edu.cn"
STUDENT_NAME="Stamp Flow Student ${TS}"
STUDENT_UNI_ID="STAMPFLOW${TS}"
STUDENT_INFO="$(create_student "$STUDENT_EMAIL" "$STUDENT_NAME" "AI" "$STUDENT_UNI_ID" 2)"
IFS='|' read -r STUDENT_EMAIL STUDENT_UNI_ID STUDENT_TOKEN <<< "$STUDENT_INFO"

echo "[4/14] Creating activity"
ACT_START="$(date -u -d '-1 hour' +%Y-%m-%dT%H:%M:%SZ)"
ACT_END="$(date -u -d '+3 hour' +%Y-%m-%dT%H:%M:%SZ)"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Stamp Eligibility Full Flow ${TS}" \
	--arg description "Full flow test: multiple stamp rules with attendance-based eligibility and no issuance." \
	--arg start_date "$ACT_START" \
	--arg end_date "$ACT_END" \
	'{
		"org_id": $org_id,
		"title": $title,
		"description": $description,
		"type": "WORKSHOP",
		"has_waitlist": true,
		"waitlist_max": 5,
		"start_date": $start_date,
		"end_date": $end_date
	}')"

api_call POST "/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create activity"
ACTIVITY_ID="$(json_get_required '.id' 'activity id')"

echo "[5/14] Creating 1 session"
SESSION_DATE="$(date -u +%Y-%m-%d)"
SESSION_START="$(date -u -d '-40 minutes' +%Y-%m-%dT%H:%M:%SZ)"
SESSION_END="$(date -u -d '+80 minutes' +%Y-%m-%dT%H:%M:%SZ)"
SESSION_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$SESSION_DATE" "$SESSION_START" "$SESSION_END" "Innovation Hall A")"

echo "[6/14] Creating attendance window"
WINDOW_OPEN="$(date -u -d '-20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WINDOW_CLOSE="$(date -u -d '+20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WIN_INFO="$(create_window "$SESSION_ID" "$PRES_TOKEN" "$WINDOW_OPEN" "$WINDOW_CLOSE")"
IFS='|' read -r WINDOW_ID WINDOW_TOKEN <<< "$WIN_INFO"

echo "[7/14] Adding multiple stamp rules while DRAFT"
RULE_ALL_PAYLOAD='{"rule_type":"ALL_SESSIONS","name":"Perfect Attendance","description":"Attend all sessions"}'
RULE_RANGE_A_PAYLOAD='{"rule_type":"SESSION_RANGE","name":"Range Rule A","description":"Attend 1 in session 1","required_sessions":1,"from_session_number":1,"to_session_number":1}'
RULE_RANGE_B_PAYLOAD='{"rule_type":"SESSION_RANGE","name":"Range Rule B","description":"Attend 1 in session 1 (overlap allowed)","required_sessions":1,"from_session_number":1,"to_session_number":1}'
RULE_PER_SESSION_PAYLOAD='{"rule_type":"PER_SESSION","name":"Session Completion","description":"Eligible per completed session"}'

RULE_ALL_ID="$(add_stamp_rule "$ACTIVITY_ID" "$PRES_TOKEN" "$RULE_ALL_PAYLOAD" "all_sessions")"
RULE_RANGE_A_ID="$(add_stamp_rule "$ACTIVITY_ID" "$PRES_TOKEN" "$RULE_RANGE_A_PAYLOAD" "session_range_a")"
RULE_RANGE_B_ID="$(add_stamp_rule "$ACTIVITY_ID" "$PRES_TOKEN" "$RULE_RANGE_B_PAYLOAD" "session_range_b")"
RULE_PER_SESSION_ID="$(add_stamp_rule "$ACTIVITY_ID" "$PRES_TOKEN" "$RULE_PER_SESSION_PAYLOAD" "per_session")"

echo "[8/14] Creating one registration track"
TRACK_QUESTION_ID="why_join"
TRACK_QUESTION_LABEL="Why do you want to join this activity?"
TRACK_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "Main Track" "$TRACK_QUESTION_ID" "$TRACK_QUESTION_LABEL")"

echo "[9/14] Publishing activity"
api_call PATCH "/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish activity"

echo "[10/14] Registering test student"
REGISTER_PAYLOAD="$(jq -nc --argjson track_id "$TRACK_ID" --arg qid "$TRACK_QUESTION_ID" --arg ans "I want to complete attendance and verify stamp eligibility." '{"track_id":$track_id,"answers":{($qid):$ans}}')"
api_call POST "/activities/${ACTIVITY_ID}/register" "$STUDENT_TOKEN" "$REGISTER_PAYLOAD"
expect_status "201" "register student"
REG_STATUS="$(json_get_required '.status' 'registration status')"
if [[ "$REG_STATUS" != "REGISTERED" ]]; then
	echo "FAILED: expected REGISTERED, got ${REG_STATUS}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[11/14] Marking attendance for the student"
ENC_TOKEN="$(urlencode "$WINDOW_TOKEN")"

api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "eligibility check before mark"
ELIG_BEFORE="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$ELIG_BEFORE" != "ready" && "$ELIG_BEFORE" != "completed" ]]; then
	echo "FAILED: unexpected status before mark: ${ELIG_BEFORE}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$ELIG_BEFORE" == "ready" ]]; then
	MARK_PAYLOAD="$(jq -nc --arg token "$WINDOW_TOKEN" '{"token":$token}')"
	api_call POST "/attendance/mark" "$STUDENT_TOKEN" "$MARK_PAYLOAD"
	expect_status "200" "mark attendance"
	expect_body_contains "Attendance marked successfully" "mark attendance message"
fi

api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "eligibility check after mark"
ELIG_AFTER="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$ELIG_AFTER" != "completed" ]]; then
	echo "FAILED: expected completed after mark, got ${ELIG_AFTER}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[12/14] Reading student progress (attendance + stamp eligibility)"
api_call GET "/activities/${ACTIVITY_ID}/progress" "$STUDENT_TOKEN"
expect_status "200" "get student progress"

SUMMARY_TOTAL_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.total_sessions // 0')"
SUMMARY_COMPLETED_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.completed_sessions // 0')"
SUMMARY_TOTAL_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.total_windows // 0')"
SUMMARY_ATTENDED_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.attended_windows // 0')"

HAS_RULES="$(echo "$LAST_BODY" | jq -r '.stamp_status.has_rules // false')"
TOTAL_EARNED="$(echo "$LAST_BODY" | jq -r '.stamp_status.total_stamps_earned // 0')"
TOTAL_PENDING="$(echo "$LAST_BODY" | jq -r '.stamp_status.total_stamps_pending // 0')"
GENERAL_ELIGIBLE_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_status.general_eligible_rule_ids | length')"
GENERAL_ISSUED_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_status.general_issued_rule_ids | length')"
GENERAL_PENDING_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_status.general_pending_rule_ids | length')"
PER_SESSION_PENDING="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_pending // 0')"
RULES_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_status.rules | length')"
EARNED_STAMPS_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_status.earned_stamps | length')"

if [[ "$SUMMARY_TOTAL_SESSIONS" -lt 1 || "$SUMMARY_COMPLETED_SESSIONS" -lt 1 || "$SUMMARY_TOTAL_WINDOWS" -lt 1 || "$SUMMARY_ATTENDED_WINDOWS" -lt 1 ]]; then
	echo "FAILED: attendance summary did not reflect completed attendance" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$HAS_RULES" != "true" || "$RULES_COUNT" -lt 4 ]]; then
	echo "FAILED: expected stamp rules to appear in student progress" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$TOTAL_EARNED" != "0" || "$EARNED_STAMPS_COUNT" != "0" ]]; then
	echo "FAILED: expected 0 earned stamps because issuance is not performed in this flow" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$GENERAL_ELIGIBLE_COUNT" -lt 3 || "$GENERAL_ISSUED_COUNT" != "0" || "$GENERAL_PENDING_COUNT" -lt 3 || "$PER_SESSION_PENDING" -lt 1 || "$TOTAL_PENDING" -lt 4 ]]; then
	echo "FAILED: stamp eligibility counters are lower than expected" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[13/14] Reading organizer stamp eligibility overview"
api_call GET "/activities/${ACTIVITY_ID}/stamp-eligibility" "$PRES_TOKEN"
expect_status "200" "get stamp eligibility overview"

TOTAL_REGISTERED="$(echo "$LAST_BODY" | jq -r '.total_registered // 0')"
ORG_RULES_COUNT="$(echo "$LAST_BODY" | jq -r '.stamp_rules | length')"
ORG_STUDENT_COUNT="$(echo "$LAST_BODY" | jq -r '.students | length')"
ORG_GENERAL_ISSUED="$(echo "$LAST_BODY" | jq -r '.general_stamps_issued // 0')"
ORG_GENERAL_PENDING="$(echo "$LAST_BODY" | jq -r '.general_stamps_pending // 0')"
ORG_PER_SESSION_ISSUED="$(echo "$LAST_BODY" | jq -r '.per_session_stamps_issued // 0')"
ORG_PER_SESSION_PENDING="$(echo "$LAST_BODY" | jq -r '.per_session_stamps_pending // 0')"

if [[ "$TOTAL_REGISTERED" -lt 1 || "$ORG_RULES_COUNT" -lt 4 || "$ORG_STUDENT_COUNT" -lt 1 ]]; then
	echo "FAILED: organizer eligibility overview is missing expected data" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$ORG_GENERAL_ISSUED" != "0" || "$ORG_PER_SESSION_ISSUED" != "0" || "$ORG_GENERAL_PENDING" -lt 3 || "$ORG_PER_SESSION_PENDING" -lt 1 ]]; then
	echo "FAILED: expected pending eligibility but no issued stamps" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[14/14] Building metadata output"
METADATA_FILE="${METADATA_FILE:-/tmp/cams_stamp_full_flow_${TS}.json}"

SUMMARY="$(jq -nc \
	--arg base "${BASE}${API_PREFIX}" \
	--arg president_email "$PRES_EMAIL" \
	--arg student_email "$STUDENT_EMAIL" \
	--arg student_password "$PASS" \
	--arg student_id "$STUDENT_UNI_ID" \
	--argjson org_id "$ORG_ID" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson track_id "$TRACK_ID" \
	--argjson session_id "$SESSION_ID" \
	--argjson window_id "$WINDOW_ID" \
	--argjson rule_all_id "$RULE_ALL_ID" \
	--argjson rule_range_a_id "$RULE_RANGE_A_ID" \
	--argjson rule_range_b_id "$RULE_RANGE_B_ID" \
	--argjson rule_per_session_id "$RULE_PER_SESSION_ID" \
	--arg reg_status "$REG_STATUS" \
	--arg elig_before "$ELIG_BEFORE" \
	--arg elig_after "$ELIG_AFTER" \
	--argjson summary_total_sessions "$SUMMARY_TOTAL_SESSIONS" \
	--argjson summary_completed_sessions "$SUMMARY_COMPLETED_SESSIONS" \
	--argjson summary_total_windows "$SUMMARY_TOTAL_WINDOWS" \
	--argjson summary_attended_windows "$SUMMARY_ATTENDED_WINDOWS" \
	--arg has_rules "$HAS_RULES" \
	--argjson rules_count "$RULES_COUNT" \
	--argjson total_earned "$TOTAL_EARNED" \
	--argjson total_pending "$TOTAL_PENDING" \
	--argjson general_eligible_count "$GENERAL_ELIGIBLE_COUNT" \
	--argjson general_issued_count "$GENERAL_ISSUED_COUNT" \
	--argjson general_pending_count "$GENERAL_PENDING_COUNT" \
	--argjson per_session_pending "$PER_SESSION_PENDING" \
	--argjson earned_stamps_count "$EARNED_STAMPS_COUNT" \
	--argjson organizer_total_registered "$TOTAL_REGISTERED" \
	--argjson organizer_rules_count "$ORG_RULES_COUNT" \
	--argjson organizer_students_count "$ORG_STUDENT_COUNT" \
	--argjson organizer_general_issued "$ORG_GENERAL_ISSUED" \
	--argjson organizer_general_pending "$ORG_GENERAL_PENDING" \
	--argjson organizer_per_session_issued "$ORG_PER_SESSION_ISSUED" \
	--argjson organizer_per_session_pending "$ORG_PER_SESSION_PENDING" \
	'{
		"base_api": $base,
		"president": {
			"email": $president_email
		},
		"test_student": {
			"email": $student_email,
			"password": $student_password,
			"student_id": $student_id
		},
		"activity": {
			"org_id": $org_id,
			"activity_id": $activity_id,
			"track_id": $track_id,
			"session_id": $session_id,
			"window_id": $window_id
		},
		"stamp_rules": {
			"all_sessions_rule_id": $rule_all_id,
			"session_range_rule_1_id": $rule_range_a_id,
			"session_range_rule_2_id": $rule_range_b_id,
			"per_session_rule_id": $rule_per_session_id
		},
		"checks": {
			"registration_status": $reg_status,
			"eligibility_before_mark": $elig_before,
			"eligibility_after_mark": $elig_after,
			"attendance_summary": {
				"total_sessions": $summary_total_sessions,
				"completed_sessions": $summary_completed_sessions,
				"total_windows": $summary_total_windows,
				"attended_windows": $summary_attended_windows
			},
			"student_stamp_status": {
				"has_rules": ($has_rules == "true"),
				"rules_count": $rules_count,
				"total_stamps_earned": $total_earned,
				"total_stamps_pending": $total_pending,
				"general_eligible_count": $general_eligible_count,
				"general_issued_count": $general_issued_count,
				"general_pending_count": $general_pending_count,
				"per_session_pending": $per_session_pending,
				"earned_stamps_count": $earned_stamps_count
			},
			"organizer_eligibility": {
				"total_registered": $organizer_total_registered,
				"rules_count": $organizer_rules_count,
				"students_count": $organizer_students_count,
				"general_stamps_issued": $organizer_general_issued,
				"general_stamps_pending": $organizer_general_pending,
				"per_session_stamps_issued": $organizer_per_session_issued,
				"per_session_stamps_pending": $organizer_per_session_pending
			}
		},
		"notes": {
			"stamp_issuance_performed": false,
			"expectation": "UI should show eligibility and pending stamps, not issued stamps"
		}
	}')"

echo "$SUMMARY" | jq '.' > "$METADATA_FILE"

echo "[15/15] Completed"
echo ""
echo "==== STAMP FLOW TEST SUMMARY ===="
echo "Base API: ${BASE}${API_PREFIX}"
echo "President: ${PRES_EMAIL}"
echo "Test student email: ${STUDENT_EMAIL}"
echo "Test student password: ${PASS}"
echo "Test student id: ${STUDENT_UNI_ID}"
echo "Organization ID: ${ORG_ID}"
echo "Activity ID: ${ACTIVITY_ID}"
echo "Session ID: ${SESSION_ID}"
echo "Window ID: ${WINDOW_ID}"
echo "Rule IDs: all=${RULE_ALL_ID}, range1=${RULE_RANGE_A_ID}, range2=${RULE_RANGE_B_ID}, per_session=${RULE_PER_SESSION_ID}"
echo "Student progress endpoint: ${BASE}${API_PREFIX}/activities/${ACTIVITY_ID}/progress"
echo "Metadata file: ${METADATA_FILE}"
echo "================================="

echo "$SUMMARY"
echo "METADATA_FILE=$METADATA_FILE"
echo "STAMP_FLOW_TEST_SUCCESS"
