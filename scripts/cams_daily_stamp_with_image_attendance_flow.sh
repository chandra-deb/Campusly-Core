#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

RAW_BASE="${BASE_URL:-https://dev.nuistcams.me/api}"
BASE="${RAW_BASE%/}"
API_PREFIX="${API_PREFIX:-/api}"
if [[ "$BASE" == */api ]]; then
	BASE="${BASE%/api}"
	API_PREFIX="/api"
fi

TS="$(date +%s)"
PASS="${STUDENT_PASS:-DailyStamp2026A}"
PRES_EMAIL="${PRESIDENT_EMAIL:-202353080101@nuist.edu.cn}"
PRES_PASS="${PRESIDENT_PASSWORD:-unknown123}"
STAMP_IMAGE_PATH="${STAMP_IMAGE_PATH:-${REPO_ROOT}/data/Screenshot_2026-04-18_22-57-59.png}"
STAMP_IMAGE_ASSET_ID="${STAMP_IMAGE_ASSET_ID:-}"

LAST_STATUS=""
LAST_BODY=""

require_command() {
	local cmd="$1"
	if ! command -v "$cmd" >/dev/null 2>&1; then
		echo "FAILED: required command not found: ${cmd}" >&2
		exit 1
	fi
}

require_file() {
	local path="$1"
	if [[ ! -f "$path" ]]; then
		echo "FAILED: required file not found: ${path}" >&2
		exit 1
	fi
}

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

upload_file_to_presigned_url() {
	local upload_url="$1"
	local file_path="$2"
	local content_type="$3"

	local response
	response="$(curl \
		-sS \
		-o /dev/null \
		-w 'HTTP_STATUS:%{http_code}' \
		-X PUT \
		-H "Content-Type: ${content_type}" \
		--upload-file "$file_path" \
		"$upload_url")"

	local status="${response##*HTTP_STATUS:}"
	if [[ ! "$status" =~ ^2[0-9][0-9]$ ]]; then
		echo "FAILED: upload image to presigned url (got HTTP ${status})" >&2
		exit 1
	fi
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
			"description": "Daily attendance track with image-based stamp rule",
			"display_order": 1,
			"requires_approval": false,
			"max_participants": 80,
			"has_waitlist": true,
			"waitlist_max": 40,
			"questionnaire_schema": {
				"title": $name,
				"description": "Short required answer",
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

create_image_asset() {
	local token="$1"
	local org_id="$2"
	local activity_id="$3"
	local image_path="$4"

	local filename
	local mime_type
	local file_size
	filename="$(basename "$image_path")"
	mime_type="$(file --brief --mime-type "$image_path")"
	file_size="$(stat -c '%s' "$image_path")"

	if [[ "$mime_type" != image/* ]]; then
		echo "FAILED: stamp image must be an image file, got ${mime_type}" >&2
		exit 1
	fi

	local payload
	payload="$(jq -nc \
		--arg filename "$filename" \
		--arg content_type "$mime_type" \
		--argjson file_size_bytes "$file_size" \
		--argjson organization_id "$org_id" \
		--argjson activity_id "$activity_id" \
		'{
			"filename": $filename,
			"content_type": $content_type,
			"file_size_bytes": $file_size_bytes,
			"organization_id": $organization_id,
			"activity_id": $activity_id
		}')"

	api_call POST "/media/presigned-url" "$token" "$payload"
	if [[ "$LAST_STATUS" == "503" ]]; then
		echo "FAILED: media upload service is disabled on this server." >&2
		echo "Response: ${LAST_BODY}" >&2
		echo "Hint: enable R2 media uploads on the target server, or rerun with STAMP_IMAGE_ASSET_ID set to an existing READY image asset id." >&2
		exit 1
	fi
	expect_status "201" "request image upload url"

	local asset_id
	local upload_url
	local public_url
	asset_id="$(json_get_required '.asset_id' 'media asset id')"
	upload_url="$(json_get_required '.upload_url' 'media upload url')"
	public_url="$(json_get_required '.public_url' 'media public url')"

	upload_file_to_presigned_url "$upload_url" "$image_path" "$mime_type"

	api_call PATCH "/media/${asset_id}/confirm" "$token"
	expect_status "200" "confirm uploaded image asset"

	local confirmed_status
	confirmed_status="$(json_get_required '.status' 'confirmed media status')"
	if [[ "$confirmed_status" != "READY" ]]; then
		echo "FAILED: expected confirmed media status READY, got ${confirmed_status}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi

	echo "${asset_id}|${public_url}|${mime_type}|${file_size}"
}

urlencode() {
	jq -rn --arg v "$1" '$v|@uri'
}

require_command curl
require_command jq
require_command file
if [[ -z "$STAMP_IMAGE_ASSET_ID" ]]; then
	require_file "$STAMP_IMAGE_PATH"
fi

echo "[1/15] Logging in as president"
PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(json_get_required '.access_token' 'president access token')"

echo "[2/15] Resolving president organization"
api_call GET "/auth/me" "$PRES_TOKEN"
expect_status "200" "get president profile"
ORG_ID="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
if [[ -z "$ORG_ID" ]]; then
	echo "FAILED: president account has no active PRESIDENT role" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[3/15] Creating student account"
STUDENT_EMAIL="smart.world.student.${TS}@nuist.edu.cn"
STUDENT_NAME="Li Xinyue"
STUDENT_UNI_ID="2026STAMP${TS}"
STUDENT_INFO="$(create_student "$STUDENT_EMAIL" "$STUDENT_NAME" "CST" "$STUDENT_UNI_ID" 2)"
IFS='|' read -r STUDENT_EMAIL STUDENT_UNI_ID STUDENT_TOKEN <<< "$STUDENT_INFO"

echo "[4/15] Creating multi-day activity"
ACT_START="$(date -u -d '-1 hour' +%Y-%m-%dT%H:%M:%SZ)"
ACT_END="$(date -u -d '+8 day' +%Y-%m-%dT%H:%M:%SZ)"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Smarter World Daily Attendance Journey ${TS}" \
	--arg description "Multi-day activity using one image-backed daily stamp rule. Each attended day contributes one stamp." \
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
	expect_status "201" "create activity"
	ACTIVITY_ID="$(json_get_required '.id' 'activity id')"

echo "[5/15] Preparing stamp image asset"
if [[ -n "$STAMP_IMAGE_ASSET_ID" ]]; then
	STAMP_ASSET_ID="$STAMP_IMAGE_ASSET_ID"
	STAMP_PUBLIC_URL=""
	STAMP_MIME_TYPE=""
	STAMP_FILE_SIZE=0
	echo "Using existing READY asset id: ${STAMP_ASSET_ID}"
else
	STAMP_ASSET_INFO="$(create_image_asset "$PRES_TOKEN" "$ORG_ID" "$ACTIVITY_ID" "$STAMP_IMAGE_PATH")"
	IFS='|' read -r STAMP_ASSET_ID STAMP_PUBLIC_URL STAMP_MIME_TYPE STAMP_FILE_SIZE <<< "$STAMP_ASSET_INFO"
fi

echo "[6/15] Creating 5 daily sessions"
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

SESSION_1_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY1_DATE" "$DAY1_START" "$DAY1_END" "Innovation Hall A")"
SESSION_2_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY2_DATE" "$DAY2_START" "$DAY2_END" "Innovation Hall A")"
SESSION_3_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY3_DATE" "$DAY3_START" "$DAY3_END" "Innovation Hall A")"
SESSION_4_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY4_DATE" "$DAY4_START" "$DAY4_END" "Innovation Hall A")"
SESSION_5_ID="$(create_session "$ACTIVITY_ID" "$PRES_TOKEN" "$DAY5_DATE" "$DAY5_START" "$DAY5_END" "Innovation Hall A")"

echo "[7/15] Adding image-backed daily stamp rule"
STAMP_RULE_PAYLOAD="$(jq -nc \
	--arg stamp_image_asset_id "$STAMP_ASSET_ID" \
	'{
		"rule_type": "PER_SESSION",
		"name": "Smarter World Daily Stamp",
		"description": "Earn one stamp for each activity day you complete.",
		"stamp_image_asset_id": $stamp_image_asset_id
	}')"

api_call POST "/activities/${ACTIVITY_ID}/stamp-rules" "$PRES_TOKEN" "$STAMP_RULE_PAYLOAD"
expect_status "201" "create daily per-session stamp rule"
STAMP_RULE_ID="$(json_get_required '.id' 'stamp rule id')"
RULE_IMAGE_ASSET_ID="$(json_get_required '.stamp_image_asset_id' 'rule image asset id')"
RULE_IMAGE_URL="$(json_get_required '.stamp_image_url' 'rule image url')"

if [[ "$RULE_IMAGE_ASSET_ID" != "$STAMP_ASSET_ID" ]]; then
	echo "FAILED: created rule image asset id mismatch" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[8/15] Verifying activity detail exposes the stamp image"
api_call GET "/activities/${ACTIVITY_ID}" "$PRES_TOKEN"
expect_status "200" "get activity detail"
DETAIL_RULE_IMAGE_ASSET_ID="$(echo "$LAST_BODY" | jq -r '.stamp_rules[0].stamp_image_asset_id // empty')"
DETAIL_RULE_IMAGE_URL="$(echo "$LAST_BODY" | jq -r '.stamp_rules[0].stamp_image_url // empty')"
if [[ "$DETAIL_RULE_IMAGE_ASSET_ID" != "$STAMP_ASSET_ID" ]]; then
	echo "FAILED: activity detail does not expose the uploaded stamp image correctly" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ -n "$STAMP_PUBLIC_URL" && "$DETAIL_RULE_IMAGE_URL" != "$STAMP_PUBLIC_URL" ]]; then
	echo "FAILED: activity detail image url does not match the uploaded asset url" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ -z "$STAMP_PUBLIC_URL" ]]; then
	STAMP_PUBLIC_URL="$DETAIL_RULE_IMAGE_URL"
fi

echo "[9/15] Creating participant track"
TRACK_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "Smarter World Cohort" "world_goal" "What do you want to learn from this activity?")"

echo "[10/15] Publishing activity"
api_call PATCH "/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish activity"

echo "[11/15] Registering the student"
REGISTER_PAYLOAD="$(jq -nc \
	--argjson track_id "$TRACK_ID" \
	--arg qid "world_goal" \
	--arg ans "I want to complete every day and collect the daily stamp." \
	'{"track_id":$track_id,"answers":{($qid):$ans}}')"
api_call POST "/activities/${ACTIVITY_ID}/register" "$STUDENT_TOKEN" "$REGISTER_PAYLOAD"
expect_status "201" "register student"
REG_STATUS="$(json_get_required '.status' 'registration status')"
if [[ "$REG_STATUS" != "REGISTERED" ]]; then
	echo "FAILED: expected REGISTERED, got ${REG_STATUS}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[12/15] Creating day-1 attendance window"
WIN_OPEN="$(date -u -d '-20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WIN_CLOSE="$(date -u -d '+20 minutes' +%Y-%m-%dT%H:%M:%SZ)"
WIN_INFO="$(create_window "$SESSION_1_ID" "$PRES_TOKEN" "$WIN_OPEN" "$WIN_CLOSE")"
IFS='|' read -r WINDOW_1_ID WINDOW_1_TOKEN <<< "$WIN_INFO"

echo "[13/15] Marking attendance for the student"
ENC_TOKEN="$(urlencode "$WINDOW_1_TOKEN")"
api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "check attendance eligibility"
STATUS_BEFORE="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$STATUS_BEFORE" != "ready" && "$STATUS_BEFORE" != "completed" ]]; then
	echo "FAILED: unexpected pre-mark attendance status: ${STATUS_BEFORE}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

if [[ "$STATUS_BEFORE" == "ready" ]]; then
	MARK_PAYLOAD="$(jq -nc --arg token "$WINDOW_1_TOKEN" '{"token":$token}')"
	api_call POST "/attendance/mark" "$STUDENT_TOKEN" "$MARK_PAYLOAD"
	expect_status "200" "mark attendance"
fi

api_call GET "/attendance/check?token=${ENC_TOKEN}" "$STUDENT_TOKEN"
expect_status "200" "check attendance after mark"
STATUS_AFTER="$(echo "$LAST_BODY" | jq -r '.status')"
if [[ "$STATUS_AFTER" != "completed" ]]; then
	echo "FAILED: expected completed after attendance mark, got ${STATUS_AFTER}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[14/15] Verifying student progress shows day-1 stamp eligibility with image"
api_call GET "/activities/${ACTIVITY_ID}/progress" "$STUDENT_TOKEN"
expect_status "200" "get attendance progress"

TOTAL_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.total_sessions // 0')"
COMPLETED_SESSIONS="$(echo "$LAST_BODY" | jq -r '.summary.completed_sessions // 0')"
TOTAL_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.total_windows // 0')"
ATTENDED_WINDOWS="$(echo "$LAST_BODY" | jq -r '.summary.attended_windows // 0')"
PER_ELIGIBLE="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_eligible // 0')"
PER_PENDING="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_pending // 0')"
PER_ISSUED="$(echo "$LAST_BODY" | jq -r '.stamp_status.per_session_stamps_issued // 0')"
PROGRESS_RULE_IMAGE_ASSET_ID="$(echo "$LAST_BODY" | jq -r '[.stamp_status.rules[] | select(.rule_type=="PER_SESSION")][0].stamp_image_asset_id // empty')"
PROGRESS_RULE_IMAGE_URL="$(echo "$LAST_BODY" | jq -r '[.stamp_status.rules[] | select(.rule_type=="PER_SESSION")][0].stamp_image_url // empty')"
ELIGIBLE_SESSIONS="$(echo "$LAST_BODY" | jq -c '[.stamp_status.rules[] | select(.rule_type=="PER_SESSION")][0].eligible_session_numbers // []')"

if [[ "$TOTAL_SESSIONS" -ne 5 ]]; then
	echo "FAILED: expected 5 total sessions, got ${TOTAL_SESSIONS}" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$COMPLETED_SESSIONS" -lt 1 || "$TOTAL_WINDOWS" -lt 1 || "$ATTENDED_WINDOWS" -lt 1 ]]; then
	echo "FAILED: attendance summary did not reflect the day-1 scan" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$PER_ELIGIBLE" -lt 1 || "$PER_PENDING" -lt 1 || "$PER_ISSUED" -ne 0 ]]; then
	echo "FAILED: expected at least one eligible and pending per-session stamp with zero issued" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$PROGRESS_RULE_IMAGE_ASSET_ID" != "$STAMP_ASSET_ID" ]]; then
	echo "FAILED: progress endpoint does not expose the rule image correctly" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$PROGRESS_RULE_IMAGE_URL" != "$STAMP_PUBLIC_URL" ]]; then
	echo "FAILED: progress endpoint image url does not match the activity detail image url" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi
if [[ "$ELIGIBLE_SESSIONS" != *"1"* ]]; then
	echo "FAILED: expected eligible_session_numbers to include session 1" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[15/15] Writing metadata"
METADATA_FILE="${METADATA_FILE:-/tmp/cams_daily_stamp_with_image_${TS}.json}"
SUMMARY="$(jq -nc \
	--arg base "${BASE}${API_PREFIX}" \
	--arg image_path "$STAMP_IMAGE_PATH" \
	--arg image_mime_type "$STAMP_MIME_TYPE" \
	--argjson image_file_size "$STAMP_FILE_SIZE" \
	--arg president_email "$PRES_EMAIL" \
	--arg student_email "$STUDENT_EMAIL" \
	--arg student_password "$PASS" \
	--arg student_id "$STUDENT_UNI_ID" \
	--arg student_name "$STUDENT_NAME" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson track_id "$TRACK_ID" \
	--argjson session_1_id "$SESSION_1_ID" \
	--argjson session_2_id "$SESSION_2_ID" \
	--argjson session_3_id "$SESSION_3_ID" \
	--argjson session_4_id "$SESSION_4_ID" \
	--argjson session_5_id "$SESSION_5_ID" \
	--argjson window_1_id "$WINDOW_1_ID" \
	--arg stamp_asset_id "$STAMP_ASSET_ID" \
	--arg stamp_public_url "$STAMP_PUBLIC_URL" \
	--argjson stamp_rule_id "$STAMP_RULE_ID" \
	--arg reg_status "$REG_STATUS" \
	--arg status_before "$STATUS_BEFORE" \
	--arg status_after "$STATUS_AFTER" \
	--argjson total_sessions "$TOTAL_SESSIONS" \
	--argjson completed_sessions "$COMPLETED_SESSIONS" \
	--argjson per_eligible "$PER_ELIGIBLE" \
	--argjson per_pending "$PER_PENDING" \
	--argjson per_issued "$PER_ISSUED" \
	--argjson eligible_sessions "$ELIGIBLE_SESSIONS" \
	'{
		"base_api": $base,
		"president": {"email": $president_email},
		"stamp_image": {
			"path": $image_path,
			"mime_type": $image_mime_type,
			"file_size_bytes": $image_file_size,
			"asset_id": $stamp_asset_id,
			"public_url": $stamp_public_url
		},
		"test_student": {
			"email": $student_email,
			"password": $student_password,
			"student_id": $student_id,
			"name": $student_name
		},
		"activity": {
			"title": "Smarter World Daily Attendance Journey",
			"activity_id": $activity_id,
			"track_id": $track_id,
			"session_ids": [$session_1_id, $session_2_id, $session_3_id, $session_4_id, $session_5_id],
			"day1_window_id": $window_1_id
		},
		"rule": {
			"stamp_rule_id": $stamp_rule_id,
			"rule_type": "PER_SESSION",
			"name": "Smarter World Daily Stamp"
		},
		"checks": {
			"registration_status": $reg_status,
			"attendance_check_before": $status_before,
			"attendance_check_after": $status_after,
			"summary_total_sessions": $total_sessions,
			"summary_completed_sessions": $completed_sessions,
			"per_session_stamps_eligible": $per_eligible,
			"per_session_stamps_pending": $per_pending,
			"per_session_stamps_issued": $per_issued,
			"eligible_session_numbers": $eligible_sessions
		},
		"note": "This flow verifies image-backed PER_SESSION stamp eligibility after the student completes day 1 attendance."
	}')"

echo "$SUMMARY" | jq '.' > "$METADATA_FILE"

echo ""
echo "==== DAILY STAMP WITH IMAGE FLOW SUMMARY ===="
echo "Activity ID: ${ACTIVITY_ID}"
echo "Stamp Rule ID: ${STAMP_RULE_ID}"
echo "Stamp Asset ID: ${STAMP_ASSET_ID}"
echo "Stamp Image URL: ${STAMP_PUBLIC_URL}"
echo "Student: ${STUDENT_NAME} (${STUDENT_EMAIL})"
echo "Password: ${PASS}"
echo "Progress endpoint: ${BASE}${API_PREFIX}/activities/${ACTIVITY_ID}/progress"
echo "Metadata file: ${METADATA_FILE}"
echo "============================================"
echo ""
echo "$SUMMARY"
echo "METADATA_FILE=$METADATA_FILE"
echo "DAILY_STAMP_WITH_IMAGE_ATTENDANCE_FLOW_SUCCESS"
