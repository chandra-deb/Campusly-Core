"""Shared, per-account candidate-search limits across activities/API workers.

Sliding windows keep the budget honest across window boundaries and report the
actual number of seconds until a slot frees (rather than a fixed 60/3600).
"""
import logging
import time
from uuid import uuid4

from redis.exceptions import RedisError
from app.core.config import settings
from app.exceptions import RateLimitError, ServiceUnavailableError

logger = logging.getLogger(__name__)

# ARGV: now(epoch sec), limit, window(sec), unique member, record(0/1).
# Rejected requests are never recorded, so they cannot consume the other budget.
SEARCH_LIMIT_SCRIPT = '''
local now = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local window = tonumber(ARGV[3])
local member = ARGV[4]
local record = tonumber(ARGV[5])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
if redis.call('ZCARD', KEYS[1]) >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry = math.ceil(window - (now - tonumber(oldest[2])))
  if retry < 1 then retry = 1 end
  return retry
end
if record == 1 then
  redis.call('ZADD', KEYS[1], now, member)
  redis.call('PEXPIRE', KEYS[1], window * 1000 + 1000)
end
return 0
'''


async def limit_candidate_search(cache, actor_user_id, *, clock=time.time):
    now = int(clock())
    member = f'{actor_user_id}:{now}:{uuid4().hex}'
    minute_key = f'team-candidate-search:{actor_user_id}:minute'
    hour_key = f'team-candidate-search:{actor_user_id}:hour'

    async def check(key, limit, window, record):
        return int(await cache.eval(SEARCH_LIMIT_SCRIPT, 1, key,
            now, limit, window, member, record))

    try:
        # Check the coarse budget first without recording, so a rejection does
        # not consume a minute slot.
        retry = await check(hour_key, settings.TEAM_CANDIDATE_SEARCH_PER_HOUR, 3600, 0)
        if retry:
            raise RateLimitError('Too many student searches. Please try again later.',
                details={'code': 'TEAM_SEARCH_RATE_LIMITED', 'retry_after': retry})
        retry = await check(minute_key, settings.TEAM_CANDIDATE_SEARCH_PER_MINUTE, 60, 1)
        if retry:
            raise RateLimitError('Too many student searches. Please try again later.',
                details={'code': 'TEAM_SEARCH_RATE_LIMITED', 'retry_after': retry})
        await check(hour_key, settings.TEAM_CANDIDATE_SEARCH_PER_HOUR, 3600, 1)
    except (RedisError, AttributeError, TypeError, ValueError):
        logger.exception('Team candidate rate limiter unavailable')
        raise ServiceUnavailableError('Student search is temporarily unavailable. Please retry shortly.',
            details={'code': 'TEAM_SEARCH_UNAVAILABLE', 'retriable': True}) from None
