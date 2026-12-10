import time
import httpx
from app.services.url_security import (
    UnsafeURLError,
    validate_monitor_url,
)
def perform_check(
    url: str,
    method: str,
    timeout_seconds: int,
    expected_status: int,
) -> tuple[bool, int | None, int, str | None]:
    started_at = time.perf_counter()
    status_code = None
    error_message = None
    try:
        validate_monitor_url(url)
        with httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
        ) as client:
            response = client.request(method, url)
        status_code = response.status_code
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = status_code == expected_status
        if not is_success:
            error_message = (
                f"Expected HTTP {expected_status}, "
                f"received {status_code}"
            )
    except UnsafeURLError as exc:
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = False
        error_message = str(exc)
    except httpx.TimeoutException:
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = False
        error_message = (
            f"Request timed out after {timeout_seconds} seconds"
        )
    except httpx.RequestError as exc:
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = False
        error_message = str(exc)[:1000]
    return (
        is_success,
        status_code,
        response_time_ms,
        error_message,
    )
