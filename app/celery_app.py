from celery import Celery
from app.config import settings
celery_app = Celery(
    "pulseboard",
    broker=settings.REDIS_URL,
    include=["app.celery_tasks"],
)
celery_app.conf.update(
    task_time_limit=60,
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
)
