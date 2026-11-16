"""Shared, per-account candidate-search limits across activities/API workers."""
import logging
import time
from redis.exceptions import RedisError
from app.core.config import settings
from app.exceptions import RateLimitError, ServiceUnavailableError

logger = logging.getLogger(__name__)
SEARCH_LIMIT_SCRIPT = '''
local short = redis.call('INCR', KEYS[1])
if short == 1 then redis.call('EXPIRE', KEYS[1], 60) end
local long = redis.call('INCR', KEYS[2])
if long == 1 then redis.call('EXPIRE', KEYS[2], 3600) end
if long > tonumber(ARGV[2]) then return 3600 end
if short > tonumber(ARGV[1]) then return 60 end
return 0
'''


async def limit_candidate_search(cache, actor_user_id, *, clock=time.time):
    now = int(clock())
    try:
        retry = int(await cache.eval(SEARCH_LIMIT_SCRIPT, 2,
            f'team-candidate-search:{actor_user_id}:minute:{now // 60}',
            f'team-candidate-search:{actor_user_id}:hour:{now // 3600}',
            settings.TEAM_CANDIDATE_SEARCH_PER_MINUTE, settings.TEAM_CANDIDATE_SEARCH_PER_HOUR))
    except (RedisError, AttributeError, TypeError, ValueError):
        logger.exception('Team candidate rate limiter unavailable')
        raise ServiceUnavailableError('Student search is temporarily unavailable. Please retry shortly.',
            details={'code': 'TEAM_SEARCH_UNAVAILABLE', 'retriable': True}) from None
    if retry:
        raise RateLimitError('Too many student searches. Please try again later.',
            details={'code': 'TEAM_SEARCH_RATE_LIMITED', 'retry_after': retry})
