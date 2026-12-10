
import logging
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models.alert_channel import AlertChannel
from app.models.alert_log import AlertLog
from app.models.incident import Incident
from app.models.monitor import Monitor

logger = logging.getLogger(__name__)

ALLOWED_WEBHOOK_HOSTS = {"discord.com", "discordapp.com"}


def validate_webhook_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in ALLOWED_WEBHOOK_HOSTS
        and parsed.port in (None, 443)
        and parsed.username is None
        and parsed.password is None
    )


def format_duration(started_at: datetime, resolved_at: datetime) -> str:
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    if resolved_at.tzinfo is None:
        resolved_at = resolved_at.replace(tzinfo=timezone.utc)

    total_seconds = max(
        0,
        int((resolved_at - started_at).total_seconds()),
    )
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)

    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")

    return " ".join(parts)


def build_alert_message(
    incident: Incident,
    monitor: Monitor,
    event: str,
) -> str:
    if event == "opened":
        return (
            f"🔴 **DOWN: {monitor.name}**\n"
            f"URL: {monitor.url}\n"
            f"Error: {incident.last_error or 'Unknown error'}\n"
            f"Incident ID: {incident.id}\n"
            f"Started: {incident.started_at.isoformat()}"
        )

    if event == "resolved":
        resolved_at = incident.resolved_at or datetime.now(timezone.utc)
        duration = format_duration(
            incident.started_at,
            resolved_at,
        )
        return (
            f"🟢 **RECOVERED: {monitor.name}**\n"
            f"URL: {monitor.url}\n"
            f"Outage duration: {duration}\n"
            f"Incident ID: {incident.id}\n"
            f"Recovered: {resolved_at.isoformat()}"
        )

    raise ValueError("Event must be 'opened' or 'resolved'")


@celery_app.task(
    bind=True,
    name="app.alert_tasks.send_alert",
    max_retries=5,
)
def send_alert(self, incident_id: int, event: str):
    retry_error = None

    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)

        if incident is None:
            logger.warning("Incident %s not found", incident_id)
            return

        monitor = db.get(Monitor, incident.monitor_id)

        if monitor is None:
            logger.warning(
                "Monitor for incident %s not found",
                incident_id,
            )
            return

        if event not in {"opened", "resolved"}:
            raise ValueError("Invalid alert event")

        channels = db.scalars(
            select(AlertChannel).where(
                AlertChannel.workspace_id == incident.workspace_id,
                AlertChannel.channel_type == "webhook",
            )
        ).all()

        message = build_alert_message(
            incident,
            monitor,
            event,
        )

        for channel in channels:
            already_sent = db.scalar(
                select(AlertLog.id).where(
                    AlertLog.incident_id == incident.id,
                    AlertLog.alert_channel_id == channel.id,
                    AlertLog.event == event,
                    AlertLog.status == "success",
                ).limit(1)
            )

            if already_sent is not None:
                logger.info(
                    "Skipping duplicate alert: incident=%s channel=%s event=%s",
                    incident.id,
                    channel.id,
                    event,
                )
                continue

            if not validate_webhook_url(channel.target_url):
                db.add(
                    AlertLog(
                        incident_id=incident.id,
                        alert_channel_id=channel.id,
                        event=event,
                        status="failed",
                        error_message="Webhook URL is not an allowed Discord HTTPS URL",
                    )
                )
                db.commit()
                continue

            try:
                response = httpx.post(
                    channel.target_url,
                    json={"content": message},
                    timeout=5.0,
                    follow_redirects=False,
                )

                if response.is_success:
                    db.add(
                        AlertLog(
                            incident_id=incident.id,
                            alert_channel_id=channel.id,
                            event=event,
                            status="success",
                        )
                    )
                    db.commit()

                    logger.info(
                        "Alert delivered: incident=%s channel=%s event=%s",
                        incident.id,
                        channel.id,
                        event,
                    )
                else:
                    should_retry = (
                        response.status_code == 429
                        or response.status_code >= 500
                    )

                    error_message = (
                        f"Discord returned HTTP {response.status_code}"
                    )

                    db.add(
                        AlertLog(
                            incident_id=incident.id,
                            alert_channel_id=channel.id,
                            event=event,
                            status="failed",
                            error_message=error_message,
                        )
                    )
                    db.commit()

                    if should_retry and retry_error is None:
                        retry_error = RuntimeError(error_message)

            except httpx.RequestError as exc:
                error_message = (
                    f"Webhook request failed: {type(exc).__name__}"
                )

                db.add(
                    AlertLog(
                        incident_id=incident.id,
                        alert_channel_id=channel.id,
                        event=event,
                        status="failed",
                        error_message=error_message,
                    )
                )
                db.commit()

                if retry_error is None:
                    retry_error = RuntimeError(error_message)

        if retry_error is not None:
            countdown = min(
                2 ** (self.request.retries + 1),
                60,
            )
            raise self.retry(
                exc=retry_error,
                countdown=countdown,
            )

    return {"status": "completed", "incident_id": incident_id}
