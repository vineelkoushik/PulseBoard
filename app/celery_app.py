from celery import Celery
from celery.schedules import schedule, crontab
from app.config import settings
celery_app = Celery(
    "pulseboard",
    broker=settings.REDIS_URL,
    include=[
        "app.celery_tasks",
        "app.dispatcher",
        "app.alert_tasks",
    ],
)
celery_app.conf.update(
    task_time_limit=60,
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "dispatch-due-monitors-every-10-seconds": {
            "task": "app.dispatcher.dispatch_due_monitors",
            "schedule": schedule(10.0),
        },
        "cleanup-old-monitor-results-daily": {
            "task": "app.celery_tasks.cleanup_old_monitor_results",
            "schedule": crontab(hour=0, minute=0),
        },
    },
)