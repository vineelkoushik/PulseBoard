from datetime import datetime, timedelta, timezone
import logging
import time
import httpx
from sqlalchemy import or_, select
from app.database import SessionLocal
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app.services.checker import perform_check
from app.services.monitor_state import update_monitor_state
POLL_INTERVAL_SECONDS = 5
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
def check_monitor(monitor: Monitor, db):
    is_success, status_code, response_time_ms, error_message = perform_check(
        url=monitor.url,
        method=monitor.method,
        timeout_seconds=monitor.timeout_seconds,
        expected_status=monitor.expected_status,
    )
    checked_at = datetime.now(timezone.utc)
    result = MonitorResult(
        monitor_id=monitor.id,
        workspace_id=monitor.workspace_id,
        checked_at=checked_at,
        status_code=status_code,
        response_time_ms=response_time_ms,
        is_success=is_success,
        error_message=error_message,
    )
    db.add(result)
    update_monitor_state(monitor, is_success)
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