
"""
Lua scripts for Redis atomic operations.
"""

# This script handles the entire registration logic in one atomic step.
# It returns a JSON string representing the result.
ATOMIC_REGISTRATION_SCRIPT = """
-- KEYS[1] = count_key (e.g., activity:{id}:count)
-- KEYS[2] = participants_key (e.g., activity:{id}:participants)
-- KEYS[3] = stream_key (from settings.REDIS_REGISTRATION_STREAM)
-- KEYS[4] = ticket_seq_key (e.g., activity:{id}:ticket_seq)
-- KEYS[5..#KEYS] = optional sibling participants_key(s) for multi-role clusters

-- ARGV[1] = max_participants (limit for REGISTERED status)
-- ARGV[2] = waitlist_limit (max_participants + waitlist_max, or -1 if unlimited)
-- ARGV[3] = student_id
-- ARGV[4] = activity_id
-- ARGV[5] = expiry_ttl (not used for HSET, but kept for compatibility)
-- ARGV[6] = has_waitlist (1 if enabled, 0 if disabled)
-- ARGV[7..10] = priority activity, major match, level match, validated member invite
-- ARGV[11..12] = registration close/open Unix timestamps (0 = unset)

-- 1. Idempotency Check: Is this student already in the participants hash?
local existing = redis.call("HGET", KEYS[2], ARGV[3])
if existing then
    return existing
end

-- 1b. Cross-Role Exclusivity Check across sibling participants hashes (KEYS[5..#KEYS])
for i = 5, #KEYS do
    local sib_raw = redis.call("HGET", KEYS[i], ARGV[3])
    if sib_raw then
        local sib = cjson.decode(sib_raw)
        if sib.status == "REGISTERED" or sib.status == "WAITLIST" or sib.status == "PENDING_PRIORITY" then
            return cjson.encode({
                error = "ALREADY_IN_OTHER_ROLE",
                message = "You already hold an active role in this event.",
                active_activity_id = sib.activity_id
            })
        end
        if sib.status == "CANCELLED" and sib.cancelled_by ~= nil and sib.cancelled_by ~= cjson.null and sib.cancelled_by ~= "" then
            return cjson.encode({
                error = "CANCELLED_FROM_EVENT",
                message = "Your registration for this event was cancelled by an organizer."
            })
        end
    end
end

local time_arr = redis.call("TIME")
local now = tonumber(time_arr[1]) + tonumber(time_arr[2]) / 1000000
local close_at = tonumber(ARGV[11]) or 0
local open_at = tonumber(ARGV[12]) or 0
if close_at > 0 and now >= close_at then
    return cjson.encode({error = "CLOSED", message = "Registration has closed."})
end
if open_at > 0 and now < open_at then
    return cjson.encode({error = "NOT_OPEN", message = "Registration has not opened yet."})
end

-- 2. Check Capacity & Determine Status
local current = redis.call("INCR", KEYS[1])
local max_p = tonumber(ARGV[1])
local wl_limit = tonumber(ARGV[2])
local has_waitlist = tonumber(ARGV[6]) == 1
local status = ""

-- Logic for Status
if tonumber(ARGV[7]) == 1 then
    status = "PENDING_PRIORITY"
elseif max_p == -1 or current <= max_p then
    status = "REGISTERED"
elseif has_waitlist and (wl_limit == -1 or current <= wl_limit) then
    status = "WAITLIST"
else
    -- Activity is full (and waitlist is disabled or full)
    redis.call("DECR", KEYS[1])
    return cjson.encode({error = "FULL", message = "Activity is full"})
end

-- 3. Issue Monotonic Ticket Number
local ticket = redis.call("INCR", KEYS[4])

-- 4. Prepare Payload
local payload_table = {
    status = status,
    ticket_number = ticket,
    registered_at_sec = tonumber(time_arr[1]),
    registered_at_micro = tonumber(time_arr[2]),
    activity_id = tonumber(ARGV[4]),
    student_id = tonumber(ARGV[3]),
    is_priority = tonumber(ARGV[8]) == 1,
    is_level_priority = tonumber(ARGV[9]) == 1,
    used_member_invite = tonumber(ARGV[10]) == 1
}
local payload = cjson.encode(payload_table)

-- 5. Record Participant & Push to Stream
redis.call("HSET", KEYS[2], ARGV[3], payload)
redis.call("XADD", KEYS[3], "*", "payload", payload)

return payload
"""
