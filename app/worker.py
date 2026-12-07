from datetime import datetime, timedelta, timezone
import logging
import time
import httpx
from sqlalchemy import or_, select
from app.database import SessionLocal
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult

POLL_INTERVAL_SECONDS = 5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

def check_monitor(monitor: Monitor, db):
    started_at = time.perf_counter()
    status_code = None
    error_message = None

    try:
        with httpx.Client(
            timeout=monitor.timeout_seconds,
            follow_redirects=True,
        ) as client:
            response = client.request(
                monitor.method,
                monitor.url,
            )
        status_code = response.status_code
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = status_code == monitor.expected_status

        if not is_success:
            error_message = (
                f"Expected HTTP {monitor.expected_status}, "
                f"received {status_code}"
            )

    except httpx.TimeoutException:
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = False
        error_message = (
            f"Request timed out after {monitor.timeout_seconds} seconds"
        )

    except httpx.RequestError as exc:
        response_time_ms = round(
            (time.perf_counter() - started_at) * 1000
        )
        is_success = False
        error_message = str(exc)[:1000]

    checked_at = datetime.now(timezone.utc)

    result = MonitorResult(
        monitor_id=monitor.id,
        checked_at=checked_at,
        status_code=status_code,
        response_time_ms=response_time_ms,
        is_success=is_success,
        error_message=error_message,
    )

    db.add(result)

    monitor.state = "up" if is_success else "down"
    monitor.consecutive_failures = (
        0 if is_success else monitor.consecutive_failures + 1
    )
    monitor.next_check_at = checked_at + timedelta(
        seconds=monitor.interval_seconds
    )

    db.commit()

    logging.info(
        "monitor_id=%s state=%s status_code=%s response_time_ms=%s",
        monitor.id,
        monitor.state,
        status_code,
        response_time_ms,
    )

def run_worker():
    logging.info("PulseBoard monitoring worker started")

    while True:
        try:
            with SessionLocal() as db:
                now = datetime.now(timezone.utc)
                monitor_ids = db.scalars(
                    select(Monitor.id)
                    .where(
                        Monitor.is_active.is_(True),
                        or_(
                            Monitor.next_check_at.is_(None),
                            Monitor.next_check_at <= now,
                        ),
                    )
                    .order_by(Monitor.next_check_at.asc().nullsfirst())
                ).all()

            for monitor_id in monitor_ids:
                try:
                    with SessionLocal() as db:
                        monitor = db.get(Monitor, monitor_id)

                        if monitor is None or not monitor.is_active:
                            continue

                        check_monitor(monitor, db)

                except Exception:
                    logging.exception(
                        "Failed to process monitor_id=%s",
                        monitor_id,
                    )

        except Exception:
            logging.exception("Monitoring worker polling cycle failed")

        time.sleep(POLL_INTERVAL_SECONDS)

if __name__ == "__main__":
    run_worker()
