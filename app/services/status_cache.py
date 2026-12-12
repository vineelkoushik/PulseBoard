import json
from redis import Redis
from redis.exceptions import RedisError
from app.config import settings

redis_client = Redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,
)
CACHE_TTL_SECONDS = 30


def get_cached_status(slug: str) -> dict | None:
    cache_key = f"public_status:{slug}"
    try:
        cached_data = redis_client.get(cache_key)
        if cached_data is None:
            return None
        payload = json.loads(cached_data)
        return payload if isinstance(payload, dict) else None
    except (RedisError, ValueError, TypeError):
        return None


def set_cached_status(slug: str, payload: dict) -> None:
    cache_key = f"public_status:{slug}"
    try:
        redis_client.setex(
            cache_key,
            CACHE_TTL_SECONDS,
            json.dumps(payload),
        )
    except (RedisError, ValueError, TypeError):
        pass


def invalidate_status_cache(slug: str) -> None:
    cache_key = f"public_status:{slug}"
    try:
        redis_client.delete(cache_key)
    except RedisError:
        pass
