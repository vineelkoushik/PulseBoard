
from celery import Celery
from celery.schedules import schedule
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
    },
)
