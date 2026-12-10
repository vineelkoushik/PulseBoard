
from datetime import datetime, timedelta, timezone
import pytest
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.incident import Incident
from app.models.alert_channel import AlertChannel
from app.models.alert_log import AlertLog
from app import alert_tasks


class RetryRequested(Exception):
    def __init__(self, countdown):
        self.countdown = countdown


@pytest.fixture
def db_session(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    monkeypatch.setattr(
        alert_tasks,
        "SessionLocal",
        TestingSessionLocal,
    )

    try:
        with TestingSessionLocal() as db:
            yield db
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def create_alert_data(db, resolved=False):
    workspace = Workspace(
        name="Alert Test Workspace",
        slug="alert-test-workspace",
        plan="free",
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)

    monitor = Monitor(
        workspace_id=workspace.id,
        name="Example Website",
        url="https://example.com/",
        method="GET",
        interval_seconds=60,
        timeout_seconds=5,
        expected_status=200,
        is_active=True,
        state="up" if resolved else "down",
        consecutive_failures=0 if resolved else 3,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)

    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    resolved_at = datetime.now(timezone.utc) if resolved else None

    incident = Incident(
        workspace_id=workspace.id,
        monitor_id=monitor.id,
        started_at=started_at,
        resolved_at=resolved_at,
        last_error="Server returned 503",
    )
    db.add(incident)

    channel = AlertChannel(
        workspace_id=workspace.id,
        channel_type="webhook",
        target_url="https://discord.com/api/webhooks/123/test-token",
    )
    db.add(channel)
    db.commit()
    db.refresh(incident)
    db.refresh(channel)

    return incident, monitor, channel


def mock_successful_post(monkeypatch, captured):
    def fake_post(url, json, timeout, follow_redirects):
        captured.append({
            "url": url,
            "json": json,
            "timeout": timeout,
            "follow_redirects": follow_redirects,
        })
        request = httpx.Request("POST", url)
        return httpx.Response(204, request=request)

    monkeypatch.setattr(alert_tasks.httpx, "post", fake_post)


def mock_retry(monkeypatch):
    calls = []

    def fake_retry(exc=None, countdown=None, **kwargs):
        calls.append({
            "error": exc,
            "countdown": countdown,
        })
        raise RetryRequested(countdown)

    monkeypatch.setattr(
        alert_tasks.send_alert,
        "retry",
        fake_retry,
    )
    return calls


def test_send_alert_delivers_down_notification(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)
    captured = []
    mock_successful_post(monkeypatch, captured)

    result = alert_tasks.send_alert.run(incident.id, "opened")

    assert result["status"] == "completed"
    assert len(captured) == 1
    assert captured[0]["url"] == channel.target_url
    assert captured[0]["timeout"] == 5.0
    assert captured[0]["follow_redirects"] is False

    message = captured[0]["json"]["content"]
    assert "DOWN" in message
    assert monitor.name in message
    assert monitor.url in message
    assert "Server returned 503" in message
    assert str(incident.id) in message

    log = db_session.scalar(
        select(AlertLog).where(
            AlertLog.incident_id == incident.id,
            AlertLog.alert_channel_id == channel.id,
            AlertLog.event == "opened",
        )
    )

    assert log is not None
    assert log.status == "success"
    assert log.error_message is None


def test_send_alert_delivers_recovered_notification(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(
        db_session,
        resolved=True,
    )
    captured = []
    mock_successful_post(monkeypatch, captured)

    result = alert_tasks.send_alert.run(incident.id, "resolved")

    assert result["status"] == "completed"
    assert len(captured) == 1

    message = captured[0]["json"]["content"]
    assert "RECOVERED" in message
    assert monitor.name in message
    assert monitor.url in message
    assert "Outage duration:" in message
    assert str(incident.id) in message

    log = db_session.scalar(
        select(AlertLog).where(
            AlertLog.incident_id == incident.id,
            AlertLog.alert_channel_id == channel.id,
            AlertLog.event == "resolved",
        )
    )

    assert log is not None
    assert log.status == "success"


def test_send_alert_skips_duplicate_notification(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)

    db_session.add(
        AlertLog(
            incident_id=incident.id,
            alert_channel_id=channel.id,
            event="opened",
            status="success",
        )
    )
    db_session.commit()

    def unexpected_post(*args, **kwargs):
        pytest.fail("Duplicate notification should not be sent")

    monkeypatch.setattr(
        alert_tasks.httpx,
        "post",
        unexpected_post,
    )

    result = alert_tasks.send_alert.run(incident.id, "opened")

    assert result["status"] == "completed"

    logs = db_session.scalars(
        select(AlertLog).where(
            AlertLog.incident_id == incident.id,
            AlertLog.alert_channel_id == channel.id,
            AlertLog.event == "opened",
        )
    ).all()

    assert len(logs) == 1
    assert logs[0].status == "success"


def test_send_alert_retries_on_http_500(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)
    request = httpx.Request("POST", channel.target_url)

    def fake_post(*args, **kwargs):
        return httpx.Response(500, request=request)

    monkeypatch.setattr(alert_tasks.httpx, "post", fake_post)
    retry_calls = mock_retry(monkeypatch)

    with pytest.raises(RetryRequested) as error:
        alert_tasks.send_alert.run(incident.id, "opened")

    assert error.value.countdown == 2
    assert len(retry_calls) == 1

    log = db_session.scalar(select(AlertLog))
    assert log.status == "failed"
    assert "HTTP 500" in log.error_message


def test_send_alert_retries_on_network_error(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)
    request = httpx.Request("POST", channel.target_url)

    def fake_post(*args, **kwargs):
        raise httpx.ConnectError(
            "Connection failed",
            request=request,
        )

    monkeypatch.setattr(alert_tasks.httpx, "post", fake_post)
    retry_calls = mock_retry(monkeypatch)

    with pytest.raises(RetryRequested) as error:
        alert_tasks.send_alert.run(incident.id, "opened")

    assert error.value.countdown == 2
    assert len(retry_calls) == 1

    log = db_session.scalar(select(AlertLog))
    assert log.status == "failed"
    assert "ConnectError" in log.error_message


def test_send_alert_logs_http_400_without_retry(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)
    request = httpx.Request("POST", channel.target_url)

    def fake_post(*args, **kwargs):
        return httpx.Response(400, request=request)

    monkeypatch.setattr(alert_tasks.httpx, "post", fake_post)

    def unexpected_retry(*args, **kwargs):
        pytest.fail("HTTP 400 should not trigger a retry")

    monkeypatch.setattr(
        alert_tasks.send_alert,
        "retry",
        unexpected_retry,
    )

    result = alert_tasks.send_alert.run(incident.id, "opened")

    assert result["status"] == "completed"

    log = db_session.scalar(select(AlertLog))
    assert log.status == "failed"
    assert "HTTP 400" in log.error_message


def test_send_alert_rejects_unapproved_webhook(db_session, monkeypatch):
    incident, monitor, channel = create_alert_data(db_session)
    channel.target_url = "https://evil.example/webhook"
    db_session.commit()

    def unexpected_post(*args, **kwargs):
        pytest.fail("Unapproved webhook URL must not receive a request")

    monkeypatch.setattr(
        alert_tasks.httpx,
        "post",
        unexpected_post,
    )

    result = alert_tasks.send_alert.run(incident.id, "opened")

    assert result["status"] == "completed"

    log = db_session.scalar(select(AlertLog))
    assert log.status == "failed"
    assert "not an allowed Discord HTTPS URL" in log.error_message


@pytest.mark.parametrize(
    ("retry_count", "expected_countdown"),
    [
        (0, 2),
        (1, 4),
        (2, 8),
        (3, 16),
        (4, 32),
    ],
)
def test_send_alert_exponential_backoff(
    db_session,
    monkeypatch,
    retry_count,
    expected_countdown,
):
    incident, monitor, channel = create_alert_data(db_session)
    request = httpx.Request("POST", channel.target_url)

    def fake_post(*args, **kwargs):
        return httpx.Response(500, request=request)

    monkeypatch.setattr(alert_tasks.httpx, "post", fake_post)
    mock_retry(monkeypatch)

    alert_tasks.send_alert.push_request(retries=retry_count)

    try:
        with pytest.raises(RetryRequested) as error:
            alert_tasks.send_alert.run(incident.id, "opened")

        assert error.value.countdown == expected_countdown
    finally:
        alert_tasks.send_alert.pop_request()


def test_send_alert_has_five_max_retries():
    assert alert_tasks.send_alert.max_retries == 5
