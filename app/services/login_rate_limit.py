
import hashlib

from redis.exceptions import RedisError

from app.services.status_cache import redis_client


LOGIN_ATTEMPT_LIMIT = 5
LOGIN_WINDOW_SECONDS = 900


RECORD_FAILURE_SCRIPT = """
local email_count = tonumber(redis.call('GET', KEYS[1]) or '0')
local ip_count = tonumber(redis.call('GET', KEYS[2]) or '0')

if email_count >= tonumber(ARGV[1]) or ip_count >= tonumber(ARGV[1]) then
    return 0
end

local new_email_count = redis.call('INCR', KEYS[1])
if new_email_count == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
end

local new_ip_count = redis.call('INCR', KEYS[2])
if new_ip_count == 1 then
    redis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]))
end

return 1
"""


class LoginRateLimitUnavailable(Exception):
    pass


def _get_login_keys(email: str, ip_address: str) -> tuple[str, str]:
    normalized_email = email.strip().lower()
    email_hash = hashlib.sha256(
        normalized_email.encode("utf-8")
    ).hexdigest()
    ip_hash = hashlib.sha256(
        ip_address.strip().encode("utf-8")
    ).hexdigest()

    return (
        f"login:fail:email:{email_hash}",
        f"login:fail:ip:{ip_hash}",
    )


def _get_retry_after(keys: tuple[str, str]) -> int:
    retry_values = []

    for key in keys:
        ttl = redis_client.ttl(key)
        retry_values.append(ttl if ttl > 0 else LOGIN_WINDOW_SECONDS)

    return max(retry_values)


def get_login_retry_after(
    email: str,
    ip_address: str,
) -> int | None:
    email_key, ip_key = _get_login_keys(email, ip_address)

    try:
        counts = redis_client.mget([email_key, ip_key])

        if any(
            count is not None and int(count) >= LOGIN_ATTEMPT_LIMIT
            for count in counts
        ):
            return _get_retry_after((email_key, ip_key))

        return None
    except (RedisError, ValueError, TypeError) as exc:
        raise LoginRateLimitUnavailable from exc


def record_failed_login(
    email: str,
    ip_address: str,
) -> int | None:
    email_key, ip_key = _get_login_keys(email, ip_address)

    try:
        recorded = redis_client.eval(
            RECORD_FAILURE_SCRIPT,
            2,
            email_key,
            ip_key,
            LOGIN_ATTEMPT_LIMIT,
            LOGIN_WINDOW_SECONDS,
        )

        if recorded:
            return None

        return _get_retry_after((email_key, ip_key))
    except (RedisError, ValueError, TypeError) as exc:
        raise LoginRateLimitUnavailable from exc


def clear_email_failures(email: str) -> None:
    email_key, _ = _get_login_keys(email, "")

    try:
        redis_client.delete(email_key)
    except RedisError as exc:
        raise LoginRateLimitUnavailable from exc
