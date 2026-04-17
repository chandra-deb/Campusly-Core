#!/usr/bin/env bash
set -euo pipefail

BASE="${BASE_URL:-http://localhost:8000}"
TS="$(date +%s)"
PASS="StrongPass123A"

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
		"${BASE}${path}"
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
	local label="$1"
	local dept="$2"
	local uni_id="$3"

	local email="social.${label}.${TS}@nuist.edu.cn"
	local name="Social ${label} ${TS}"

	local reg_payload
	reg_payload="$(jq -nc \
		--arg email "$email" \
		--arg password "$PASS" \
		--arg name "$name" \
		--arg sid "$uni_id" \
		--arg dept "$dept" \
		'{"email":$email,"password":$password,"name":$name,"student_id":$sid,"department":$dept,"year":2}')"

	api_call POST "/api/auth/register" "" "$reg_payload"
	expect_status "201" "register student ${label}"

	local login_payload
	login_payload="$(jq -nc --arg email "$email" --arg password "$PASS" '{"email":$email,"password":$password}')"
	api_call POST "/api/auth/login" "" "$login_payload"
	expect_status "200" "login student ${label}"

	local token
	token="$(echo "$LAST_BODY" | jq -r '.access_token')"
	if [[ -z "$token" || "$token" == "null" ]]; then
		echo "FAILED: missing access token for student ${label}" >&2
		echo "Response: ${LAST_BODY}" >&2
		exit 1
	fi

	echo "${email}|${uni_id}|${token}"
}

long_text() {
	local prefix="$1"
	jq -nc --arg p "$prefix" '$p + " " + ("Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 8)'
}

echo "[1/17] Creating admin account"
ADMIN_EMAIL="social.admin.${TS}@nuist.edu.cn"
ADMIN_NAME="Social Admin ${TS}"
ADMIN_REG_PAYLOAD="$(jq -nc --arg email "$ADMIN_EMAIL" --arg password "$PASS" --arg name "$ADMIN_NAME" '{"email":$email,"password":$password,"name":$name}')"
api_call POST "/api/auth/register/admin" "" "$ADMIN_REG_PAYLOAD"
expect_status "201" "register admin"

ADMIN_LOGIN_PAYLOAD="$(jq -nc --arg email "$ADMIN_EMAIL" --arg password "$PASS" '{"email":$email,"password":$password}')"
api_call POST "/api/auth/login" "" "$ADMIN_LOGIN_PAYLOAD"
expect_status "200" "login admin"
ADMIN_TOKEN="$(echo "$LAST_BODY" | jq -r '.access_token')"

echo "[2/17] Creating president and students"
PRES_UNI_ID="STUSOCIALP${TS}"
AUTHOR_UNI_ID="STUSOCIALA${TS}"
LIKER_UNI_ID="STUSOCIALL${TS}"
VIEWER_UNI_ID="STUSOCIALV${TS}"

PRES_INFO="$(create_student "president" "AI" "$PRES_UNI_ID")"
AUTHOR_INFO="$(create_student "author" "CST" "$AUTHOR_UNI_ID")"
LIKER_INFO="$(create_student "liker" "IET" "$LIKER_UNI_ID")"
VIEWER_INFO="$(create_student "viewer" "EIE" "$VIEWER_UNI_ID")"

IFS='|' read -r PRES_EMAIL PRES_UNI_ID PRES_TOKEN <<< "$PRES_INFO"
IFS='|' read -r AUTHOR_EMAIL AUTHOR_UNI_ID AUTHOR_TOKEN <<< "$AUTHOR_INFO"
IFS='|' read -r LIKER_EMAIL LIKER_UNI_ID LIKER_TOKEN <<< "$LIKER_INFO"
IFS='|' read -r VIEWER_EMAIL VIEWER_UNI_ID VIEWER_TOKEN <<< "$VIEWER_INFO"

echo "[3/17] Creating organization and assigning president"
ORG_PAYLOAD="$(jq -nc --arg name "Social Org ${TS}" --arg description "Organization for social posts flow test ${TS}" '{"name":$name,"description":$description}')"
api_call POST "/api/admin/organizations" "$ADMIN_TOKEN" "$ORG_PAYLOAD"
expect_status "201" "create organization"
ORG_ID="$(echo "$LAST_BODY" | jq -r '.id')"

ASSIGN_PAYLOAD="$(jq -nc --arg student_id "$PRES_UNI_ID" '{"student_id":$student_id}')"
api_call POST "/api/admin/organizations/${ORG_ID}/president" "$ADMIN_TOKEN" "$ASSIGN_PAYLOAD"
expect_status "200" "assign president"

PRES_LOGIN_PAYLOAD="$(jq -nc --arg email "$PRES_EMAIL" --arg password "$PASS" '{"email":$email,"password":$password}')"
api_call POST "/api/auth/login" "" "$PRES_LOGIN_PAYLOAD"
expect_status "200" "re-login president after assignment"
PRES_TOKEN="$(echo "$LAST_BODY" | jq -r '.access_token')"

echo "[4/17] Creating and publishing activity for tagging"
SESSION_DATE="$(date -u -d '+3 day' +%Y-%m-%d)"
SESSION_START="${SESSION_DATE}T09:00:00Z"
SESSION_END="${SESSION_DATE}T11:00:00Z"
REG_OPEN="$(date -u -d '-2 hour' +%Y-%m-%dT%H:%M:%SZ)"
REG_CLOSE="${SESSION_DATE}T08:00:00Z"

ACTIVITY_PAYLOAD="$(jq -nc \
	--argjson org_id "$ORG_ID" \
	--arg title "Social Flow Activity ${TS}" \
	--arg description "Activity for post tagging test" \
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

api_call POST "/api/activities" "$PRES_TOKEN" "$ACTIVITY_PAYLOAD"
expect_status "201" "create activity"
ACTIVITY_ID="$(echo "$LAST_BODY" | jq -r '.id')"

SESSION_PAYLOAD="$(jq -nc --arg session_date "$SESSION_DATE" --arg start_time "$SESSION_START" --arg end_time "$SESSION_END" --arg location "Social Hall" '{"session_date":$session_date,"start_time":$start_time,"end_time":$end_time,"location":$location}')"
api_call POST "/api/activities/${ACTIVITY_ID}/sessions" "$PRES_TOKEN" "$SESSION_PAYLOAD"
expect_status "201" "create activity session"

api_call PATCH "/api/activities/${ACTIVITY_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish activity"

echo "[5/17] Registering author student to activity for tagging eligibility"
api_call POST "/api/activities/${ACTIVITY_ID}/register" "$AUTHOR_TOKEN"
expect_status "201" "register author student to activity"

echo "[6/17] Creating student blog post (draft)"
BLOG_CONTENT="$(long_text "Student blog post content for social flow test")"
BLOG_CREATE_PAYLOAD="$(jq -nc --arg title "Student Blog ${TS}" --arg summary "Initial student blog summary" --arg content "$BLOG_CONTENT" '{"post_type":"BLOG","title":$title,"summary":$summary,"content":$content}')"
api_call POST "/api/posts" "$AUTHOR_TOKEN" "$BLOG_CREATE_PAYLOAD"
expect_status "201" "create student blog post"
STUDENT_POST_ID="$(echo "$LAST_BODY" | jq -r '.id')"

if [[ -z "$STUDENT_POST_ID" || "$STUDENT_POST_ID" == "null" ]]; then
	echo "FAILED: missing student post id" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[7/17] Verifying draft read restriction for another student"
api_call GET "/api/posts/${STUDENT_POST_ID}" "$VIEWER_TOKEN"
expect_status "403" "viewer cannot read another user's draft post"

echo "[8/17] Updating and publishing student post"
BLOG_UPDATE_CONTENT="$(long_text "Updated student blog content for social flow")"
BLOG_UPDATE_PAYLOAD="$(jq -nc --arg title "Student Blog Updated ${TS}" --arg summary "Updated summary" --arg content "$BLOG_UPDATE_CONTENT" '{"title":$title,"summary":$summary,"content":$content}')"
api_call PATCH "/api/posts/${STUDENT_POST_ID}" "$AUTHOR_TOKEN" "$BLOG_UPDATE_PAYLOAD"
expect_status "200" "update student post"

api_call POST "/api/posts/${STUDENT_POST_ID}/publish" "$AUTHOR_TOKEN"
expect_status "200" "publish student post"

echo "[9/17] Tagging student post with activity"
TAG_PAYLOAD="$(jq -nc --argjson activity_id "$ACTIVITY_ID" '{"activity_id":$activity_id}')"
api_call POST "/api/posts/${STUDENT_POST_ID}/activity-tags" "$AUTHOR_TOKEN" "$TAG_PAYLOAD"
expect_status "204" "add activity tag to student post"

echo "[10/17] Validating activity feed includes tagged student post"
api_call GET "/api/activities/${ACTIVITY_ID}/posts" "$AUTHOR_TOKEN"
expect_status "200" "list posts by activity"
TAGGED_FOUND="$(echo "$LAST_BODY" | jq -r --argjson pid "$STUDENT_POST_ID" '[.items[] | select(.id == $pid)] | length')"
if [[ "$TAGGED_FOUND" -lt 1 ]]; then
	echo "FAILED: activity feed does not include student tagged post" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[11/17] Like/unlike flow by another student"
api_call POST "/api/posts/${STUDENT_POST_ID}/likes" "$LIKER_TOKEN"
expect_status "200" "like student post"
LIKE_AFTER_LIKE="$(echo "$LAST_BODY" | jq -r '.like_count')"

api_call GET "/api/posts/${STUDENT_POST_ID}" "$LIKER_TOKEN"
expect_status "200" "get student post after like"
LIKED_BY_ME="$(echo "$LAST_BODY" | jq -r '.liked_by_me')"
if [[ "$LIKED_BY_ME" != "true" ]]; then
	echo "FAILED: liked_by_me should be true for liker" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

api_call DELETE "/api/posts/${STUDENT_POST_ID}/likes/me" "$LIKER_TOKEN"
expect_status "200" "unlike student post"
LIKE_AFTER_UNLIKE="$(echo "$LAST_BODY" | jq -r '.like_count')"

echo "[12/17] Removing activity tag from student post"
api_call DELETE "/api/posts/${STUDENT_POST_ID}/activity-tags/${ACTIVITY_ID}" "$AUTHOR_TOKEN"
expect_status "204" "remove activity tag"

echo "[13/17] Validating non-president cannot create org post"
ORG_POST_CONTENT="$(long_text "Official notice content from organization")"
ORG_POST_CREATE_PAYLOAD="$(jq -nc --arg title "Org Notice ${TS}" --arg summary "Official notice summary" --arg content "$ORG_POST_CONTENT" '{"post_type":"NOTICE","title":$title,"summary":$summary,"content":$content}')"
api_call POST "/api/organizations/${ORG_ID}/posts" "$AUTHOR_TOKEN" "$ORG_POST_CREATE_PAYLOAD"
expect_status "403" "student cannot create organization post"
NON_PRESIDENT_CREATE_ERROR="$LAST_BODY"

echo "[14/17] Creating org post as president"
api_call POST "/api/organizations/${ORG_ID}/posts" "$PRES_TOKEN" "$ORG_POST_CREATE_PAYLOAD"
expect_status "201" "president creates organization post"
ORG_POST_ID="$(echo "$LAST_BODY" | jq -r '.id')"

if [[ -z "$ORG_POST_ID" || "$ORG_POST_ID" == "null" ]]; then
	echo "FAILED: missing organization post id" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

echo "[15/17] Updating, publishing and archiving org post"
ORG_POST_UPDATE_CONTENT="$(long_text "Updated official notice content")"
ORG_POST_UPDATE_PAYLOAD="$(jq -nc --arg title "Org Notice Updated ${TS}" --arg summary "Updated official summary" --arg content "$ORG_POST_UPDATE_CONTENT" '{"title":$title,"summary":$summary,"content":$content}')"
api_call PATCH "/api/posts/${ORG_POST_ID}" "$PRES_TOKEN" "$ORG_POST_UPDATE_PAYLOAD"
expect_status "200" "update org post"

api_call POST "/api/posts/${ORG_POST_ID}/publish" "$PRES_TOKEN"
expect_status "200" "publish org post"

api_call GET "/api/organizations/${ORG_ID}/posts" "$VIEWER_TOKEN"
expect_status "200" "list organization posts"
ORG_POST_FOUND="$(echo "$LAST_BODY" | jq -r --argjson pid "$ORG_POST_ID" '[.items[] | select(.id == $pid and .status == "PUBLISHED")] | length')"
if [[ "$ORG_POST_FOUND" -lt 1 ]]; then
	echo "FAILED: organization feed missing published org post" >&2
	echo "Response: ${LAST_BODY}" >&2
	exit 1
fi

api_call POST "/api/posts/${ORG_POST_ID}/likes" "$VIEWER_TOKEN"
expect_status "200" "viewer likes org post"
ORG_LIKE_COUNT="$(echo "$LAST_BODY" | jq -r '.like_count')"

api_call POST "/api/posts/${ORG_POST_ID}/archive" "$PRES_TOKEN"
expect_status "200" "archive org post"
ORG_POST_STATUS_AFTER_ARCHIVE="$(echo "$LAST_BODY" | jq -r '.status')"

echo "[16/17] Build summary metadata"
SUMMARY="$(jq -nc \
	--arg admin_email "$ADMIN_EMAIL" \
	--arg president_email "$PRES_EMAIL" \
	--arg author_email "$AUTHOR_EMAIL" \
	--arg liker_email "$LIKER_EMAIL" \
	--arg viewer_email "$VIEWER_EMAIL" \
	--arg password "$PASS" \
	--argjson org_id "$ORG_ID" \
	--argjson activity_id "$ACTIVITY_ID" \
	--argjson student_post_id "$STUDENT_POST_ID" \
	--argjson org_post_id "$ORG_POST_ID" \
	--argjson like_after_like "$LIKE_AFTER_LIKE" \
	--argjson like_after_unlike "$LIKE_AFTER_UNLIKE" \
	--arg non_president_error "$NON_PRESIDENT_CREATE_ERROR" \
	--argjson org_like_count "$ORG_LIKE_COUNT" \
	--arg org_post_status_after_archive "$ORG_POST_STATUS_AFTER_ARCHIVE" \
	'{
		"logins": {
			"admin": {"email": $admin_email, "password": $password},
			"president": {"email": $president_email, "password": $password},
			"student_author": {"email": $author_email, "password": $password},
			"student_liker": {"email": $liker_email, "password": $password},
			"student_viewer": {"email": $viewer_email, "password": $password}
		},
		"entities": {
			"organization_id": $org_id,
			"activity_id": $activity_id,
			"student_post_id": $student_post_id,
			"organization_post_id": $org_post_id
		},
		"checks": {
			"draft_hidden_from_other_student": true,
			"student_post_tagged_then_untagged": true,
			"student_like_unlike_count_changes": ($like_after_like >= 1 and $like_after_unlike >= 0),
			"non_president_cannot_create_org_post": ($non_president_error | test("president"; "i")),
			"org_post_liked": ($org_like_count >= 1),
			"org_post_archived": ($org_post_status_after_archive == "ARCHIVED")
		}
	}')"

METADATA_FILE="${METADATA_FILE:-/tmp/cams_post_social_flow_metadata_${TS}.json}"
echo "$SUMMARY" | jq '.' > "$METADATA_FILE"

echo "[17/17] Done"
echo ""
echo "==== POST SOCIAL FLOW QUICK SUMMARY ===="
echo "Base URL: $BASE"
echo "Generated password (all users): $PASS"
echo ""
echo "Login credentials:"
echo "  - Admin: $ADMIN_EMAIL"
echo "  - President: $PRES_EMAIL"
echo "  - Student Author: $AUTHOR_EMAIL"
echo "  - Student Liker: $LIKER_EMAIL"
echo "  - Student Viewer: $VIEWER_EMAIL"
echo ""
echo "Entity IDs:"
echo "  - Organization ID: $ORG_ID"
echo "  - Activity ID: $ACTIVITY_ID"
echo "  - Student Post ID: $STUDENT_POST_ID"
echo "  - Organization Post ID: $ORG_POST_ID"
echo ""
echo "Metadata file: $METADATA_FILE"
echo "========================================"

echo "$SUMMARY"
echo "METADATA_FILE=$METADATA_FILE"
echo "POST_SOCIAL_FLOW_TEST_SUCCESS"
