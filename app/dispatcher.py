
from datetime import datetime, timedelta, timezone
import logging
from sqlalchemy import or_, select
from app.celery_app import celery_app
from app.database import SessionLocal
from app.models.monitor import Monitor
from app.celery_tasks import run_check

logger = logging.getLogger(__name__)

BATCH_SIZE = 100


@celery_app.task
def dispatch_due_monitors():
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)

        monitors = db.scalars(
            select(Monitor)
            .where(
                Monitor.is_active.is_(True),
                or_(
                    Monitor.next_check_at.is_(None),
                    Monitor.next_check_at <= now,
                ),
            )
            .order_by(Monitor.next_check_at.asc().nullsfirst())
            .limit(BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).all()

        monitor_ids = []

        for monitor in monitors:
            monitor.next_check_at = now + timedelta(
                seconds=monitor.interval_seconds
            )
            monitor_ids.append(monitor.id)

        db.commit()

    for monitor_id in monitor_ids:
        run_check.delay(monitor_id)

    logger.info(
        "Dispatched %s due monitors",
        len(monitor_ids),
    )

    return monitor_ids
