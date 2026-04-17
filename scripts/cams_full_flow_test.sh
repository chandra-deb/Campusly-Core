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
PASS="${STUDENT_PASS:-CampusFlow2026A}"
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
	expect_status "201" "register student ${email}"

	local login_payload
	login_payload="$(jq -nc --arg email "$email" --arg password "$PASS" '{"email":$email,"password":$password}')"
	api_call POST "/auth/login" "" "$login_payload"
	expect_status "200" "login student ${email}"

	local token
	token="$(echo "$LAST_BODY" | jq -r '.access_token')"
	if [[ -z "$token" || "$token" == "null" ]]; then
		echo "FAILED: missing access token for student ${email}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi

	echo "${email}|${uni_id}|${token}"
}

get_president_org_id() {
	local token="$1"

	api_call GET "/auth/me" "$token"
	expect_status "200" "get president profile"

	local org_id
	org_id="$(echo "$LAST_BODY" | jq -r '[.organization_roles[] | select(.is_active == true and .role == "PRESIDENT")][0].org_id // empty')"
	if [[ -z "$org_id" ]]; then
		echo "FAILED: president account has no active PRESIDENT organization role" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi

	echo "$org_id"
}

create_track() {
	local activity_id="$1"
	local token="$2"
	local name="$3"
	local description="$4"
	local max_participants="$5"
	local waitlist_max="$6"
	local display_order="$7"
	local qid="$8"
	local qlabel="$9"
	local requires_approval="${10:-false}"

	local payload
	payload="$(jq -nc \
		--arg name "$name" \
		--arg description "$description" \
		--argjson max_participants "$max_participants" \
		--argjson waitlist_max "$waitlist_max" \
		--argjson display_order "$display_order" \
		--argjson requires_approval "$requires_approval" \
		--arg qid "$qid" \
		--arg qlabel "$qlabel" \
		'{
			"name": $name,
			"description": $description,
			"display_order": $display_order,
			"requires_approval": $requires_approval,
			"max_participants": $max_participants,
			"has_waitlist": true,
			"waitlist_max": $waitlist_max,
			"questionnaire_schema": {
				"title": $name,
				"description": "Simple questionnaire",
				"questions": [
					{
						"id": $qid,
						"label": $qlabel,
						"type": "text",
						"required": true,
						"min_length": 2,
						"max_length": 120
					}
				]
			}
		}')"

	api_call POST "/activities/${activity_id}/tracks" "$token" "$payload"
	expect_status "201" "create track ${name}"

	local track_id
	track_id="$(echo "$LAST_BODY" | jq -r '.id')"
	if [[ -z "$track_id" || "$track_id" == "null" ]]; then
		echo "FAILED: missing track id for ${name}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi
	echo "$track_id"
}

register_for_track() {
	local activity_id="$1"
	local token="$2"
	local track_id="$3"
	local question_id="$4"
	local answer_text="$5"
	local label="$6"

	local payload
	payload="$(jq -nc \
		--argjson track_id "$track_id" \
		--arg qid "$question_id" \
		--arg ans "$answer_text" \
		'{"track_id":$track_id,"answers":{($qid):$ans}}')"

	api_call POST "/activities/${activity_id}/register" "$token" "$payload"
	expect_status "201" "register ${label}"

	local status
	status="$(echo "$LAST_BODY" | jq -r '.status')"
	if [[ -z "$status" || "$status" == "null" ]]; then
		echo "FAILED: missing registration status for ${label}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi
	echo "$status"
}

register_for_track_expect_error() {
	local activity_id="$1"
	local token="$2"
	local track_id="$3"
	local question_id="$4"
	local answer_text="$5"
	local label="$6"
	local expected_http="$7"
	local expected_message_substring="$8"

	local payload
	payload="$(jq -nc \
		--argjson track_id "$track_id" \
		--arg qid "$question_id" \
		--arg ans "$answer_text" \
		'{"track_id":$track_id,"answers":{($qid):$ans}}')"

	api_call POST "/activities/${activity_id}/register" "$token" "$payload"
	expect_status "$expected_http" "register ${label} expected error"
	expect_body_contains "$expected_message_substring" "register ${label} expected message"
}

count_registered() {
	local count=0
	local s
	for s in "$@"; do
		if [[ "$s" == "REGISTERED" ]]; then
			count=$((count + 1))
		fi
	done
	echo "$count"
}

count_waitlist_like() {
	local count=0
	local s
	for s in "$@"; do
		if [[ "$s" == "WAITLIST" || "$s" == "WAITING" ]]; then
			count=$((count + 1))
		fi
	done
	echo "$count"
}

echo "[1/13] Logging in with real president account"
PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PRES_PASS" '{"email":$email,"password":$password}')"
api_call POST "/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "login president"
PRES_TOKEN="$(echo "$LAST_BODY" | jq -r '.access_token')"
if [[ -z "$PRES_TOKEN" || "$PRES_TOKEN" == "null" ]]; then
	echo "FAILED: missing access token for president login" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[2/13] Resolving organization from president profile"
ORG_ID="$(get_president_org_id "$PRES_TOKEN")"
PRES_UNI_ID="$(echo "$LAST_BODY" | jq -r '.student_profile.student_id // "UNKNOWN"')"

echo "[3/13] Creating realistic student accounts for registration load and approval queue"
declare -a REG_EMAILS REG_UNI_IDS REG_TOKENS
declare -a STUDENT_NAMES=(
	"Li Wei"
	"Chen Yutong"
	"Wang Haoran"
	"Zhao Xinyi"
	"Liu Minghao"
	"Sun Jiayi"
	"Wu Zixuan"
	"Xu Yichen"
)
declare -a STUDENT_DEPTS=("CST" "AI" "IET" "EIE" "CST" "AI" "IET" "OTHERS")
declare -a STUDENT_YEARS=(2 3 2 4 1 3 2 4)
declare -a EXTRA_STUDENT_NAMES=(
	"Zhang Yifan"
	"Zhou Jingyi"
	"Gao Rui"
	"He Zihan"
	"Ma Tianyu"
	"Lin Yuxi"
	"Deng Haoyu"
	"Qian Zimo"
	"Cao Xinran"
	"Tang Yichen"
	"Peng Jiayi"
	"Xie Haotian"
	"Shen Yutong"
	"Guo Zixuan"
)
declare -a EXTRA_STUDENT_DEPTS=("CST" "AI" "IET" "EIE" "OTHERS" "OTHERS" "OTHERS" "OTHERS" "OTHERS" "CST" "AI" "IET" "EIE" "OTHERS")
declare -a EXTRA_STUDENT_YEARS=(1 2 3 4 2 3 1 4 2 3 1 4 2 3)

for i in 1 2 3 4 5 6 7 8; do
	idx=$((i - 1))
	SID="2026$((53080000 + i))"
	EMAIL_LOCAL="$(echo "${STUDENT_NAMES[$idx]}" | tr '[:upper:]' '[:lower:]' | tr ' ' '.')"
	EMAIL="${EMAIL_LOCAL}.${TS}@nuist.edu.cn"
	INFO="$(create_student "$EMAIL" "${STUDENT_NAMES[$idx]}" "${STUDENT_DEPTS[$idx]}" "$SID" "${STUDENT_YEARS[$idx]}")"
	IFS='|' read -r E U T <<< "$INFO"
	REG_EMAILS+=("$E")
	REG_UNI_IDS+=("$U")
	REG_TOKENS+=("$T")
done

for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14; do
	idx=$((i - 1))
	SID="2026$((53081000 + i))"
	EMAIL_LOCAL="$(echo "${EXTRA_STUDENT_NAMES[$idx]}" | tr '[:upper:]' '[:lower:]' | tr ' ' '.')"
	EMAIL="${EMAIL_LOCAL}.${TS}@nuist.edu.cn"
	INFO="$(create_student "$EMAIL" "${EXTRA_STUDENT_NAMES[$idx]}" "${EXTRA_STUDENT_DEPTS[$idx]}" "$SID" "${EXTRA_STUDENT_YEARS[$idx]}")"
	IFS='|' read -r E U T <<< "$INFO"
	REG_EMAILS+=("$E")
	REG_UNI_IDS+=("$U")
	REG_TOKENS+=("$T")
done

echo "[4/13] Creating realistic activity as president"
SESSION_DATE="$(date -u -d '+2 day' +%Y-%m-%d)"
SESSION_START="${SESSION_DATE}T09:00:00Z"
SESSION_END="${SESSION_DATE}T11:00:00Z"
REG_OPEN="$(date -u -d '-1 hour' +%Y-%m-%dT%H:%M:%SZ)"
REG_CLOSE="${SESSION_DATE}T08:00:00Z"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "AI Literacy Bootcamp 2026 Cohort ${TS}" \
	--arg description "Hands-on campus bootcamp focused on responsible AI usage, prompt engineering basics, and mini project pitching. Includes observer, participant, and selective reviewer tracks for realistic admissions flow testing." \
	--arg registration_open "$REG_OPEN" \
	--arg registration_close "$REG_CLOSE" \
	--arg start_date "$SESSION_START" \
	--arg end_date "$SESSION_END" \
	'{
		"org_id": $org_id,
		"title": $title,
		"description": $description,
		"type": "WORKSHOP",
		"has_waitlist": true,
		"waitlist_max": 10,
		"registration_open": $registration_open,
		"registration_close": $registration_close,
		"start_date": $start_date,
		"end_date": $end_date
	}')"

api_call POST "/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create activity"
ACTIVITY_ID="$(echo "$LAST_BODY" | jq -r '.id')"

echo "[5/13] Adding activity session"
SESSION_PAYLOAD="$(jq -nc --arg session_date "$SESSION_DATE" --arg start_time "$SESSION_START" --arg end_time "$SESSION_END" --arg location "Innovation Center Hall B" '{"session_date":$session_date,"start_time":$start_time,"end_time":$end_time,"location":$location}')"
api_call POST "/activities/${ACTIVITY_ID}/sessions" "$PRES_TOKEN" "$SESSION_PAYLOAD"
expect_status "201" "create session"
SESSION_ID="$(echo "$LAST_BODY" | jq -r '.id')"

echo "[6/13] Creating attendance window with time constraints"
WINDOW_OPEN="${SESSION_DATE}T09:15:00Z"
WINDOW_CLOSE="${SESSION_DATE}T09:30:00Z"
WINDOW_PAYLOAD="$(jq -nc --arg opens_at "$WINDOW_OPEN" --arg closes_at "$WINDOW_CLOSE" '{"is_live":false,"opens_at":$opens_at,"closes_at":$closes_at,"attendance_mode":"STATIC_QR"}')"
api_call POST "/attendance/sessions/${SESSION_ID}/windows" "$PRES_TOKEN" "$WINDOW_PAYLOAD"
expect_status "201" "create attendance window"
WINDOW_ID="$(echo "$LAST_BODY" | jq -r '.id')"

echo "[7/13] Creating tracks with realistic questionnaires"
TRACK_A_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "Observer Seat" "For students who want to attend talks and panel sessions only." 1 1 1 "observer_goal" "What concrete learning outcome do you expect from attending as an observer?" false)"
TRACK_B_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "Project Builder" "For students joining practical activities and mini team exercises." 2 2 2 "builder_background" "Describe one project, course, or practical experience that shows your readiness for hands-on participation." false)"
TRACK_C_ID="$(create_track "$ACTIVITY_ID" "$PRES_TOKEN" "Reviewer Candidate" "For students applying to assist review and feedback sessions; manual approval required." 20 20 3 "reviewer_motivation" "Why should we select you as a reviewer candidate for this bootcamp?" true)"

echo "[8/13] Publishing activity"
api_call PATCH "/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish activity"

echo "[9/13] Registering students to validate full/waitlist/approval behavior"
A1_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[0]}" "$TRACK_A_ID" "observer_goal" "I want to benchmark my current AI fundamentals and document three practical ideas to apply in my next semester project." "observer-1")"
A2_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[1]}" "$TRACK_A_ID" "observer_goal" "I am preparing for internship interviews and want structured notes from real demo sessions and Q&A discussions." "observer-2")"
register_for_track_expect_error "$ACTIVITY_ID" "${REG_TOKENS[2]}" "$TRACK_A_ID" "observer_goal" "I can still join even if seats are full." "observer-3" "400" "waitlist is also full"
A3_FULL_ERROR_HTTP="$LAST_STATUS"
A3_FULL_ERROR_BODY="$LAST_BODY"

B1_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[3]}" "$TRACK_B_ID" "builder_background" "I built a campus event check-in prototype with FastAPI and want to improve architecture and API validation patterns." "builder-1")"
B2_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[4]}" "$TRACK_B_ID" "builder_background" "I completed an NLP mini-course and can contribute in data prep, prompt testing, and QA reporting tasks." "builder-2")"
B3_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[5]}" "$TRACK_B_ID" "builder_background" "I am currently learning backend testing and would like to support demo integration if promoted from waitlist." "builder-3")"
B4_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[6]}" "$TRACK_B_ID" "builder_background" "I have previous hackathon teamwork experience and can join quickly if additional seats become available." "builder-4")"

C1_STATUS="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[7]}" "$TRACK_C_ID" "reviewer_motivation" "I regularly review peers' project demos, provide actionable feedback, and can help maintain fair and consistent evaluation quality." "reviewer-candidate-1")"

declare -a APPROVAL_EXTRA_ANSWERS=(
	"I have served as a class representative and can provide structured, fair feedback to project teams during demo sessions."
	"My strength is analyzing presentation clarity and giving concrete improvement points that teams can apply immediately."
	"I want to support review operations and ensure each team receives balanced comments on technical depth and usability."
	"I have prior judging experience in student competitions and can keep evaluation criteria consistent under time pressure."
	"I am detail-oriented and can help track rubric-based scoring while identifying common implementation risks."
	"I enjoy mentoring peers and can contribute practical suggestions on API quality, testing, and documentation."
	"I can assist coordinators by reviewing submissions quickly and highlighting high-impact issues in a constructive tone."
	"I have experience coordinating team demos and can help maintain fairness when multiple groups present back-to-back."
	"I am comfortable with backend architecture reviews and can provide actionable comments on database and service design."
	"I can support the committee by identifying strong project narratives and clear evidence of technical ownership."
	"I want to strengthen my reviewing skills and can contribute disciplined, evidence-based observations for each team."
	"I can help evaluate practical feasibility, especially around deployment readiness, reliability, and maintainability."
	"I am used to giving concise feedback summaries and can help organizers communicate decisions transparently."
	"I have collaborated in peer-review circles and can contribute calm, objective assessments across different project types."
)

declare -a APPROVAL_EXTRA_STATUSES
for i in 0 1 2 3 4 5 6 7 8 9 10 11 12 13; do
	student_idx=$((8 + i))
	status="$(register_for_track "$ACTIVITY_ID" "${REG_TOKENS[$student_idx]}" "$TRACK_C_ID" "reviewer_motivation" "${APPROVAL_EXTRA_ANSWERS[$i]}" "reviewer-candidate-$((i + 2))")"
	APPROVAL_EXTRA_STATUSES+=("$status")
done

A_REG_COUNT="$(count_registered "$A1_STATUS" "$A2_STATUS")"
A_WAIT_COUNT="$(count_waitlist_like "$A1_STATUS" "$A2_STATUS")"
B_REG_COUNT="$(count_registered "$B1_STATUS" "$B2_STATUS" "$B3_STATUS" "$B4_STATUS")"
B_WAIT_COUNT="$(count_waitlist_like "$B1_STATUS" "$B2_STATUS" "$B3_STATUS" "$B4_STATUS")"

if [[ "$A_REG_COUNT" != "1" || "$A_WAIT_COUNT" != "1" ]]; then
	echo "FAILED: audience track counts mismatch (registered=${A_REG_COUNT}, waitlist=${A_WAIT_COUNT})" >&2
	exit 1
fi
if [[ "$B_REG_COUNT" != "2" || "$B_WAIT_COUNT" != "2" ]]; then
	echo "FAILED: participant track counts mismatch (registered=${B_REG_COUNT}, waitlist=${B_WAIT_COUNT})" >&2
	exit 1
fi
if [[ "$C1_STATUS" != "PENDING_APPROVAL" ]]; then
	echo "FAILED: approval track should return PENDING_APPROVAL (got ${C1_STATUS})" >&2
	exit 1
fi

echo "[10/13] Verifying pending queue for approval track"
api_call GET "/activities/${ACTIVITY_ID}/registrations/pending?track_id=${TRACK_C_ID}" "$PRES_TOKEN"
expect_status "200" "list pending registrations for approval track"
C_PENDING_COUNT="$(echo "$LAST_BODY" | jq -r '.total_pending // 0')"
if [[ "$C_PENDING_COUNT" -lt 15 ]]; then
	echo "FAILED: expected at least 15 pending applications in approval track" >&2
	echo "Response: $LAST_BODY" >&2
	exit 1
fi

echo "[11/13] Withdrawing one registered participant and checking promotion"
api_call POST "/activities/${ACTIVITY_ID}/withdraw" "${REG_TOKENS[3]}"
expect_status "200" "withdraw participant-1"
WITHDRAW_REGISTRATION_ID="$(echo "$LAST_BODY" | jq -r '.registration_id // 0')"
if [[ "$WITHDRAW_REGISTRATION_ID" -le 0 ]]; then
	echo "FAILED: withdraw should return a positive registration_id" >&2
	echo "Response: $LAST_BODY" >&2
	exit 1
fi

api_call GET "/activities/${ACTIVITY_ID}/registrations" "$PRES_TOKEN"
expect_status "200" "list registrations after withdrawal"

B_REG_AFTER_WITHDRAW="$(echo "$LAST_BODY" | jq -r --argjson tid "$TRACK_B_ID" '[.registrations[] | select(.track_id == $tid and .status == "REGISTERED")] | length')"
TOTAL_REGISTERED_AFTER_WITHDRAW="$(echo "$LAST_BODY" | jq -r '.registered_count // 0')"
TOTAL_WAITLIST_AFTER_WITHDRAW="$(echo "$LAST_BODY" | jq -r '.waitlist_count // 0')"

# Verify promotion by checking a promoted student's personal state.
api_call GET "/activities/${ACTIVITY_ID}/for-student" "${REG_TOKENS[5]}"
expect_status "200" "get participant-3 status after withdrawal"
B3_STATE_AFTER_WITHDRAW="$(echo "$LAST_BODY" | jq -r '.registration_status.user_state // "UNKNOWN"')"

if [[ "$B_REG_AFTER_WITHDRAW" != "2" || "$TOTAL_REGISTERED_AFTER_WITHDRAW" != "3" || "$TOTAL_WAITLIST_AFTER_WITHDRAW" != "2" || "$B3_STATE_AFTER_WITHDRAW" != "REGISTERED" ]]; then
	echo "FAILED: post-withdraw checks mismatch (participant_registered=${B_REG_AFTER_WITHDRAW}, overall_registered=${TOTAL_REGISTERED_AFTER_WITHDRAW}, overall_waitlist=${TOTAL_WAITLIST_AFTER_WITHDRAW}, participant_3_state=${B3_STATE_AFTER_WITHDRAW})" >&2
	exit 1
fi

echo "[12/13] Ensuring withdrawn student cannot re-register"
register_for_track_expect_error "$ACTIVITY_ID" "${REG_TOKENS[3]}" "$TRACK_B_ID" "builder_background" "Trying to re-register after withdrawal." "builder-1-reregister" "400" "previously withdrew"
REREG_ERROR_HTTP="$LAST_STATUS"
REREG_ERROR_BODY="$LAST_BODY"

echo "[13/13] Fetching organizer registrations view and building summary"
api_call GET "/activities/${ACTIVITY_ID}/registrations" "$PRES_TOKEN"
expect_status "200" "list activity registrations"
TOTAL_REGISTERED="$(echo "$LAST_BODY" | jq -r '.registered_count // 0')"
TOTAL_WAITLIST="$(echo "$LAST_BODY" | jq -r '.waitlist_count // 0')"

SUMMARY="$(jq -nc \
	--arg base "${BASE}${API_PREFIX}" \
	--arg president_email "$PRES_EMAIL" \
	--arg president_student_id "$PRES_UNI_ID" \
	--argjson organization_id "$ORG_ID" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson session_id "$SESSION_ID" \
	--argjson window_id "$WINDOW_ID" \
	--argjson audience_track_id "$TRACK_A_ID" \
	--argjson participant_track_id "$TRACK_B_ID" \
	--argjson approval_track_id "$TRACK_C_ID" \
	--arg a1 "$A1_STATUS" \
	--arg a2 "$A2_STATUS" \
	--arg b1 "$B1_STATUS" \
	--arg b2 "$B2_STATUS" \
	--arg b3 "$B3_STATUS" \
	--arg b4 "$B4_STATUS" \
	--arg c1 "$C1_STATUS" \
	--arg a3_error_http "$A3_FULL_ERROR_HTTP" \
	--arg a3_error_body "$A3_FULL_ERROR_BODY" \
	--arg rereg_error_http "$REREG_ERROR_HTTP" \
	--arg rereg_error_body "$REREG_ERROR_BODY" \
	--arg b3_state_after_withdraw "$B3_STATE_AFTER_WITHDRAW" \
	--argjson withdraw_registration_id "$WITHDRAW_REGISTRATION_ID" \
	--argjson audience_registered "$A_REG_COUNT" \
	--argjson audience_waitlist "$A_WAIT_COUNT" \
	--argjson participant_registered "$B_REG_COUNT" \
	--argjson participant_waitlist "$B_WAIT_COUNT" \
	--argjson participant_registered_after_withdraw "$B_REG_AFTER_WITHDRAW" \
	--argjson total_registered_after_withdraw "$TOTAL_REGISTERED_AFTER_WITHDRAW" \
	--argjson total_waitlist_after_withdraw "$TOTAL_WAITLIST_AFTER_WITHDRAW" \
	--argjson approval_pending "$C_PENDING_COUNT" \
	--argjson approval_pending_target 15 \
	--argjson total_registered "$TOTAL_REGISTERED" \
	--argjson total_waitlist "$TOTAL_WAITLIST" \
	'{
		"target_api": $base,
		"executor": {
			"role": "PRESIDENT",
			"email": $president_email
		},
		"president": {
			"email": $president_email,
			"student_id": $president_student_id
		},
		"organization": {
			"id": $organization_id
		},
		"activity": {
			"id": $activity_id,
			"session_id": $session_id,
			"attendance_window_id": $window_id,
			"published": true
		},
		"tracks": [
			{
				"id": $audience_track_id,
				"name": "Audience Track",
				"registration_statuses": [$a1, $a2],
				"registered_count": $audience_registered,
				"waitlist_count": $audience_waitlist
			},
			{
				"id": $participant_track_id,
				"name": "Participant Track",
				"registration_statuses": [$b1, $b2, $b3, $b4],
				"registered_count": $participant_registered,
				"waitlist_count": $participant_waitlist
			},
			{
				"id": $approval_track_id,
				"name": "Approval Track",
				"registration_statuses": [$c1],
				"pending_count": $approval_pending
			}
		],
		"audience_waitlist_full_attempt": {
			"http_status": $a3_error_http,
			"response": $a3_error_body
		},
		"withdrawal": {
			"registration_id": $withdraw_registration_id,
			"participant_track_registered_after_withdraw": $participant_registered_after_withdraw,
			"overall_registered_after_withdraw": $total_registered_after_withdraw,
			"overall_waitlist_after_withdraw": $total_waitlist_after_withdraw,
			"participant_3_state_after_withdraw": $b3_state_after_withdraw,
			"reregister_attempt": {
				"http_status": $rereg_error_http,
				"response": $rereg_error_body
			}
		},
		"overall_totals": {
			"registered_count": $total_registered,
			"waitlist_count": $total_waitlist
		},
		"checks": {
			"audience_1_registered_1_waitlist": ($audience_registered == 1 and $audience_waitlist == 1),
			"audience_waitlist_full_returns_error": ($a3_error_http == "400" and ($a3_error_body | test("waitlist is also full"))),
			"participant_2_registered_2_waitlist": ($participant_registered == 2 and $participant_waitlist == 2),
			"withdraw_promotes_waitlist_in_track": ($participant_registered_after_withdraw == 2 and $total_registered_after_withdraw == 3 and $total_waitlist_after_withdraw == 2 and $b3_state_after_withdraw == "REGISTERED"),
			"withdrawn_user_cannot_reregister": ($rereg_error_http == "400" and ($rereg_error_body | test("previously withdrew"))),
			"approval_track_returns_pending": ($c1 == "PENDING_APPROVAL"),
			"approval_track_has_at_least_15_pending": ($approval_pending >= $approval_pending_target),
			"track_payload_path_used_not_atomic": ($c1 == "PENDING_APPROVAL")
		}
	}')"

METADATA_FILE="${METADATA_FILE:-/tmp/cams_full_flow_metadata_${TS}.json}"
echo "$SUMMARY" | jq '.' > "$METADATA_FILE"

echo ""
echo "==== FLOW TEST QUICK SUMMARY ===="
echo "Target API: ${BASE}${API_PREFIX}"
echo "President email: $PRES_EMAIL"
echo "President student_id: $PRES_UNI_ID"
echo "Shared password (generated student accounts): $PASS"
echo "Organization ID: $ORG_ID"
echo "Activity ID: $ACTIVITY_ID"
echo "Session ID: $SESSION_ID"
echo "Attendance Window ID: $WINDOW_ID"
echo "Track IDs:"
echo "  - Audience Track: id=$TRACK_A_ID, requires_approval=false, max_participants=1, waitlist_max=1"
echo "  - Participant Track: id=$TRACK_B_ID, requires_approval=false, max_participants=2, waitlist_max=2"
echo "  - Approval Track: id=$TRACK_C_ID, requires_approval=true, max_participants=20, waitlist_max=20"
echo "Pending approvals in Approval Track: $C_PENDING_COUNT"
echo "Final totals: registered=$TOTAL_REGISTERED, waitlist=$TOTAL_WAITLIST"
echo "Metadata file: $METADATA_FILE"
echo "==============================="

echo "$SUMMARY"
echo "METADATA_FILE=$METADATA_FILE"
echo "FLOW_TEST_SUCCESS"
