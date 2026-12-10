
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app.models.incident import Incident
from app.celery_app import celery_app
from app import celery_tasks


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
        celery_tasks,
        "SessionLocal",
        TestingSessionLocal,
    )
    monkeypatch.setattr(
        celery_tasks.send_alert,
        "delay",
        lambda *args, **kwargs: None,
    )

    try:
        with TestingSessionLocal() as db:
            yield db
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def create_monitor(db):
    workspace = Workspace(
        name="Celery Test Workspace",
        slug="celery-test-workspace",
        plan="free",
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)

    monitor = Monitor(
        workspace_id=workspace.id,
        name="Celery Test Monitor",
        url="https://example.com/",
        method="GET",
        interval_seconds=60,
        timeout_seconds=5,
        expected_status=200,
        is_active=True,
        state="unknown",
        consecutive_failures=0,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return workspace, monitor


def test_run_check_executes_in_eager_mode(db_session, monkeypatch):
    workspace, monitor = create_monitor(db_session)

    def fake_perform_check(
        url,
        method,
        timeout_seconds,
        expected_status,
    ):
        return True, 200, 120, None

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        fake_perform_check,
    )

    original_always_eager = celery_app.conf.task_always_eager
    original_eager_propagates = celery_app.conf.task_eager_propagates

    try:
        celery_app.conf.update(
            task_always_eager=True,
            task_eager_propagates=True,
        )

        task_result = celery_tasks.run_check.delay(monitor.id)

        db_session.refresh(monitor)

        result = db_session.scalar(
            select(MonitorResult).where(
                MonitorResult.monitor_id == monitor.id
            )
        )

        assert task_result.successful()
        assert monitor.state == "up"
        assert monitor.consecutive_failures == 0
        assert result is not None
        assert result.workspace_id == workspace.id
        assert result.status_code == 200
        assert result.response_time_ms == 120
        assert result.is_success is True
        assert result.error_message is None

    finally:
        celery_app.conf.update(
            task_always_eager=original_always_eager,
            task_eager_propagates=original_eager_propagates,
        )


def test_celery_task_creates_and_resolves_incident(db_session, monkeypatch):
    workspace, monitor = create_monitor(db_session)

    responses = [
        (False, 503, 100, "Server returned 503"),
        (False, 503, 100, "Server returned 503"),
        (False, 503, 100, "Server returned 503"),
        (True, 200, 90, None),
    ]

    def fake_perform_check(
        url,
        method,
        timeout_seconds,
        expected_status,
    ):
        return responses.pop(0)

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        fake_perform_check,
    )

    original_always_eager = celery_app.conf.task_always_eager
    original_eager_propagates = celery_app.conf.task_eager_propagates

    try:
        celery_app.conf.update(
            task_always_eager=True,
            task_eager_propagates=True,
        )

        celery_tasks.run_check.delay(monitor.id)
        celery_tasks.run_check.delay(monitor.id)

        incidents = db_session.scalars(
            select(Incident).where(
                Incident.monitor_id == monitor.id
            )
        ).all()

        assert len(incidents) == 0

        celery_tasks.run_check.delay(monitor.id)

        db_session.refresh(monitor)

        incidents = db_session.scalars(
            select(Incident).where(
                Incident.monitor_id == monitor.id
            )
        ).all()

        assert monitor.state == "down"
        assert monitor.consecutive_failures == 3
        assert len(incidents) == 1
        assert incidents[0].workspace_id == workspace.id
        assert incidents[0].resolved_at is None
        assert incidents[0].last_error == "Server returned 503"

        celery_tasks.run_check.delay(monitor.id)

        db_session.refresh(monitor)
        db_session.refresh(incidents[0])

        assert monitor.state == "up"
        assert monitor.consecutive_failures == 0
        assert incidents[0].resolved_at is not None

    finally:
        celery_app.conf.update(
            task_always_eager=original_always_eager,
            task_eager_propagates=original_eager_propagates,
        )


def test_run_check_queues_opened_alert_after_commit(db_session, monkeypatch):
    workspace, monitor = create_monitor(db_session)
    monitor.consecutive_failures = 2
    db_session.commit()

    def fake_perform_check(
        url,
        method,
        timeout_seconds,
        expected_status,
    ):
        return False, 503, 100, "Server returned 503"

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        fake_perform_check,
    )

    queued_alerts = []

    def fake_delay(incident_id, event):
        db_session.expire_all()
        incident = db_session.get(Incident, incident_id)
        assert incident is not None
        assert incident.resolved_at is None
        queued_alerts.append((incident_id, event))

    monkeypatch.setattr(
        celery_tasks.send_alert,
        "delay",
        fake_delay,
    )

    celery_tasks.run_check.run(monitor.id)

    assert len(queued_alerts) == 1
    incident_id, event = queued_alerts[0]
    assert event == "opened"

    incident = db_session.get(Incident, incident_id)
    assert incident.workspace_id == workspace.id
    assert incident.resolved_at is None


def test_run_check_queues_resolved_alert_after_commit(db_session, monkeypatch):
    workspace, monitor = create_monitor(db_session)
    monitor.state = "down"
    monitor.consecutive_failures = 3

    incident = Incident(
        workspace_id=workspace.id,
        monitor_id=monitor.id,
        last_error="Server returned 503",
    )
    db_session.add(incident)
    db_session.commit()
    db_session.refresh(incident)

    def fake_perform_check(
        url,
        method,
        timeout_seconds,
        expected_status,
    ):
        return True, 200, 90, None

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        fake_perform_check,
    )

    queued_alerts = []

    def fake_delay(incident_id, event):
        db_session.expire_all()
        saved_incident = db_session.get(Incident, incident_id)
        assert saved_incident is not None
        assert saved_incident.resolved_at is not None
        queued_alerts.append((incident_id, event))

    monkeypatch.setattr(
        celery_tasks.send_alert,
        "delay",
        fake_delay,
    )

    celery_tasks.run_check.run(monitor.id)

    assert queued_alerts == [(incident.id, "resolved")]

    db_session.refresh(monitor)
    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
