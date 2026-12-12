from datetime import datetime, timedelta, timezone
import logging
from sqlalchemy import delete, select
from app.celery_app import celery_app
from app.database import SessionLocal
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app.models.workspace import Workspace
from app.services.checker import perform_check
from app.services.monitor_state import update_monitor_state
from app.services.status_cache import invalidate_status_cache
from app.alert_tasks import send_alert

logger = logging.getLogger(__name__)


@celery_app.task
def run_check(monitor_id: int):
    with SessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        if monitor is None or not monitor.is_active:
            return
        monitor_config = {
            "url": monitor.url,
            "method": monitor.method,
            "timeout_seconds": monitor.timeout_seconds,
            "expected_status": monitor.expected_status,
        }

    is_success, status_code, response_time_ms, error_message = perform_check(
        url=monitor_config["url"],
        method=monitor_config["method"],
        timeout_seconds=monitor_config["timeout_seconds"],
        expected_status=monitor_config["expected_status"],
    )

    alert_event = None
    public_workspace_slug = None

    with SessionLocal() as db:
        monitor = db.scalar(
            select(Monitor)
            .where(Monitor.id == monitor_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if monitor is None or not monitor.is_active:
            return

        if monitor.is_public:
            workspace = db.get(Workspace, monitor.workspace_id)
            if workspace is not None:
                public_workspace_slug = workspace.slug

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

        alert_event = update_monitor_state(
            db,
            monitor,
            is_success,
            error_message,
        )

        db.commit()

        logger.info(
            "Celery check completed: monitor_id=%s state=%s status_code=%s response_time_ms=%s",
            monitor.id,
            monitor.state,
            status_code,
            response_time_ms,
        )

    if public_workspace_slug is not None:
        invalidate_status_cache(public_workspace_slug)

    if alert_event is not None:
        incident_id, event = alert_event
        send_alert.delay(incident_id, event)
        logger.info(
            "Alert queued: incident_id=%s event=%s",
            incident_id,
            event,
        )


@celery_app.task
def cleanup_old_monitor_results():
    cutoff_time = datetime.now(timezone.utc) - timedelta(days=30)
    with SessionLocal() as db:
        result = db.execute(
            delete(MonitorResult).where(
                MonitorResult.checked_at < cutoff_time
            )
        )
        deleted_count = result.rowcount or 0
        db.commit()
        logger.info(
            "Monitoring history cleanup completed: deleted_records=%s cutoff_time=%s",
            deleted_count,
            cutoff_time.isoformat(),
        )
        return deleted_count
