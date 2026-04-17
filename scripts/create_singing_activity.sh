#!/usr/bin/env bash
set -euo pipefail

RAW_BASE="${BASE_URL:-https://dev.nuistcams.me/api}"
BASE="${RAW_BASE%/}"
API_PREFIX="${API_PREFIX:-/api}"
if [[ "$BASE" == */api ]]; then
	BASE="${BASE%/api}"
	API_PREFIX="/api"
fi

PRES_EMAIL="${PRESIDENT_EMAIL:-202353080101@nuist.edu.cn}"
PRES_PASS="${PRESIDENT_PASSWORD:-unknown123}"
TS="$(date +%s)"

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

echo "[1/6] Logging in as president"
LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(echo "$LAST_BODY" | jq -r '.access_token')"
if [[ -z "$PRES_TOKEN" || "$PRES_TOKEN" == "null" ]]; then
	echo "FAILED: missing president access token" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[2/6] Resolving president organization"
api_call GET "/auth/me" "$PRES_TOKEN"
expect_status "200" "get president profile"
ORG_ID="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
if [[ -z "$ORG_ID" ]]; then
	echo "FAILED: president account has no active PRESIDENT organization role" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[3/6] Creating singing activity"
SESSION_DATE="$(date -u -d '+5 day' +%Y-%m-%d)"
START_TIME="${SESSION_DATE}T18:00:00Z"
END_TIME="${SESSION_DATE}T21:00:00Z"
REG_OPEN="$(date -u -d '-30 minutes' +%Y-%m-%dT%H:%M:%SZ)"
REG_CLOSE="${SESSION_DATE}T16:00:00Z"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Campus Singing Night 2026 - Live Stage ${TS}" \
	--arg description "A live campus singing event featuring student performers and a large audience section. Participants can showcase vocal talent across languages and styles." \
	--arg registration_open "$REG_OPEN" \
	--arg registration_close "$REG_CLOSE" \
	--arg start_date "$START_TIME" \
	--arg end_date "$END_TIME" \
	'{
		"org_id": $org_id,
		"title": $title,
		"description": $description,
		"type": "WORKSHOP",
		"has_waitlist": true,
		"waitlist_max": 30,
		"registration_open": $registration_open,
		"registration_close": $registration_close,
		"start_date": $start_date,
		"end_date": $end_date
	}')"

api_call POST "/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create singing activity"
ACTIVITY_ID="$(echo "$LAST_BODY" | jq -r '.id')"
if [[ -z "$ACTIVITY_ID" || "$ACTIVITY_ID" == "null" ]]; then
	echo "FAILED: missing activity id" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[4/6] Creating session"
SESSION_PAYLOAD="$(jq -nc --arg session_date "$SESSION_DATE" --arg start_time "$START_TIME" --arg end_time "$END_TIME" --arg location "University Arts Hall" '{"session_date":$session_date,"start_time":$start_time,"end_time":$end_time,"location":$location}')"
api_call POST "/activities/${ACTIVITY_ID}/sessions" "$PRES_TOKEN" "$SESSION_PAYLOAD"
expect_status "201" "create singing session"
SESSION_ID="$(echo "$LAST_BODY" | jq -r '.id')"

echo "[5/6] Creating two tracks"
AUDIENCE_TRACK_PAYLOAD="$(jq -nc \
	'{
		"name": "Audience",
		"description": "General audience seats for students who want to watch and support performers.",
		"display_order": 1,
		"requires_approval": false,
		"max_participants": 50,
		"has_waitlist": true,
		"waitlist_max": 20,
		"questionnaire_schema": {
			"title": "Audience Registration",
			"description": "Optional audience preferences",
			"questions": [
				{
					"id": "audience_note",
					"label": "Any accessibility or seating note?",
					"type": "text",
					"required": false,
					"min_length": 0,
					"max_length": 120
				}
			]
		}
	}')"

api_call POST "/activities/${ACTIVITY_ID}/tracks" "$PRES_TOKEN" "$AUDIENCE_TRACK_PAYLOAD"
expect_status "201" "create audience track"
AUDIENCE_TRACK_ID="$(echo "$LAST_BODY" | jq -r '.id')"

PARTICIPANT_TRACK_PAYLOAD="$(jq -nc \
	'{
		"name": "Participants",
		"description": "Student singers performing on stage.",
		"display_order": 2,
		"requires_approval": true,
		"max_participants": 15,
		"has_waitlist": true,
		"waitlist_max": 25,
		"questionnaire_schema": {
			"title": "Participant Singing Questionnaire",
			"description": "Short form to evaluate singing readiness and stage planning.",
			"questions": [
				{
					"id": "singing_experience",
					"label": "Describe your singing experience (training, performances, or competitions).",
					"type": "text",
					"required": true,
					"min_length": 10,
					"max_length": 400
				},
				{
					"id": "song_choice",
					"label": "What song do you want to sing?",
					"type": "text",
					"required": true,
					"min_length": 2,
					"max_length": 160
				},
				{
					"id": "song_language",
					"label": "What is the song language?",
					"type": "single_choice",
					"required": true,
					"options": ["Chinese", "English", "Japanese", "Korean", "Other"]
				}
			]
		}
	}')"

api_call POST "/activities/${ACTIVITY_ID}/tracks" "$PRES_TOKEN" "$PARTICIPANT_TRACK_PAYLOAD"
expect_status "201" "create participant track"
PARTICIPANT_TRACK_ID="$(echo "$LAST_BODY" | jq -r '.id')"

echo "[6/6] Publishing singing activity"
api_call PATCH "/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish singing activity"

SUMMARY="$(jq -nc \
	--arg api "${BASE}${API_PREFIX}" \
	--arg president_email "$PRES_EMAIL" \
	--argjson org_id "$ORG_ID" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson session_id "$SESSION_ID" \
	--argjson audience_track_id "$AUDIENCE_TRACK_ID" \
	--argjson participant_track_id "$PARTICIPANT_TRACK_ID" \
	'{
		"target_api": $api,
		"president_email": $president_email,
		"organization_id": $org_id,
		"activity": {
			"id": $activity_id,
			"name": "Campus Singing Night",
			"published": true,
			"session_id": $session_id
		},
		"tracks": [
			{
				"id": $audience_track_id,
				"name": "Audience",
				"max_participants": 50
			},
			{
				"id": $participant_track_id,
				"name": "Participants",
				"max_participants": 15,
				"questionnaire_fields": [
					"singing_experience",
					"song_choice",
					"song_language"
				]
			}
		]
	}')"

echo ""
echo "SINGING_ACTIVITY_CREATED"
echo "$SUMMARY" | jq '.'