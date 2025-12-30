
"""
Lua scripts for Redis atomic operations.
"""

# This script handles the entire registration logic in one atomic step.
# It returns a JSON string representing the result.
ATOMIC_REGISTRATION_SCRIPT = """
-- KEYS[1] = count_key (e.g., cams:activity:101:count)
-- KEYS[2] = receipt_key (e.g., cams:receipt:101:55)
-- KEYS[3] = stream_key (from settings.REDIS_REGISTRATION_STREAM)

-- ARGV[1] = max_participants (limit for REGISTERED status)
-- ARGV[2] = waitlist_limit (max_participants + waitlist_max, or 999999 if unlimited)
-- ARGV[3] = student_id
-- ARGV[4] = activity_id
-- ARGV[5] = receipt_ttl (in seconds)

-- 1. Idempotency Check: Does this user already have a receipt?
local existing = redis.call("GET", KEYS[2])
if existing then
    return existing
end

-- 2. Increment the counter
local ticket = redis.call("INCR", KEYS[1])
local time_arr = redis.call("TIME") -- returns {seconds, microseconds}

-- 3. Determine Status
local max_p = tonumber(ARGV[1])
local wl_limit = tonumber(ARGV[2])
local status = ""

-- Logic for Unlimited (-1)
if max_p == -1 then
    status = "REGISTERED"
elseif ticket <= max_p then
    status = "REGISTERED"
else
    -- Check Waitlist
    if wl_limit == -1 then
        status = "WAITLIST"
    elseif ticket <= wl_limit then
        status = "WAITLIST"
    else
        -- Activity and Waitlist are both full
        redis.call("DECR", KEYS[1])
        return cjson.encode({error = "FULL", message = "Activity and waitlist are full"})
    end
end

-- 4. Prepare Payload
-- Note: status is converted to the enum string expected by the model
local payload_table = {
    status = status,
    ticket_number = ticket,
    registered_at_sec = tonumber(time_arr[1]),
    registered_at_micro = tonumber(time_arr[2]),
    activity_id = tonumber(ARGV[4]),
    student_id = tonumber(ARGV[3])
}
local payload = cjson.encode(payload_table)

-- 5. Write the "Receipt" (for instant GET /status checks)
redis.call("SETEX", KEYS[2], ARGV[5], payload)

-- 6. Push to Stream (for the Background Worker to save to Postgres)
redis.call("XADD", KEYS[3], "*", "payload", payload)

return payload
"""
