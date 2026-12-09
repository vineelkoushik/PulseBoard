from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.incident import Incident
from app.models.monitor import Monitor
FAILURE_THRESHOLD = 3
def update_monitor_state(
    db: Session,
    monitor: Monitor,
    is_success: bool,
    error_message: str | None,
) -> None:
    open_incident = None
    if is_success:
        monitor.state = "up"
        monitor.consecutive_failures = 0
        open_incident = db.scalar(
            select(Incident)
            .where(
                Incident.monitor_id == monitor.id,
                Incident.resolved_at.is_(None),
            )
            .with_for_update()
        )
        if open_incident is not None:
            open_incident.resolved_at = datetime.now(timezone.utc)
        return
    monitor.consecutive_failures += 1
    if monitor.consecutive_failures >= FAILURE_THRESHOLD:
        monitor.state = "down"
        open_incident = db.scalar(
            select(Incident)
            .where(
                Incident.monitor_id == monitor.id,
                Incident.resolved_at.is_(None),
            )
            .with_for_update()
        )
        if open_incident is None:
            db.add(
                Incident(
                    workspace_id=monitor.workspace_id,
                    monitor_id=monitor.id,
                    last_error=error_message,
                )
            )
        else:
            open_incident.last_error = error_message
