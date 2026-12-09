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

    try:
        with TestingSessionLocal() as db:
            yield db
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def celery_eager_mode():
    original_always_eager = celery_app.conf.task_always_eager
    original_eager_propagates = celery_app.conf.task_eager_propagates

    celery_app.conf.update(
        task_always_eager=True,
        task_eager_propagates=True,
    )

    yield

    celery_app.conf.update(
        task_always_eager=original_always_eager,
        task_eager_propagates=original_eager_propagates,
    )


def create_monitor(db, state="unknown", consecutive_failures=0):
    workspace = Workspace(
        name="Test Workspace",
        slug="test-workspace",
        plan="free",
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)

    monitor = Monitor(
        workspace_id=workspace.id,
        name="Test Monitor",
        url="https://example.com/",
        method="GET",
        interval_seconds=60,
        timeout_seconds=5,
        expected_status=200,
        is_active=True,
        state=state,
        consecutive_failures=consecutive_failures,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)

    return monitor


def mock_perform_check(
    monkeypatch,
    is_success=True,
    status_code=200,
    response_time_ms=120,
    error_message=None,
):
    def fake_perform_check(url, method, timeout_seconds, expected_status):
        return is_success, status_code, response_time_ms, error_message

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        fake_perform_check,
    )


def run_check(monitor):
    celery_tasks.run_check.delay(monitor.id)


def get_latest_result(db, monitor_id):
    return db.scalar(
        select(MonitorResult)
        .where(MonitorResult.monitor_id == monitor_id)
        .order_by(MonitorResult.id.desc())
    )


def get_incidents(db, monitor_id):
    return db.scalars(
        select(Incident)
        .where(Incident.monitor_id == monitor_id)
        .order_by(Incident.id)
    ).all()


def test_successful_monitor_check(db_session, celery_eager_mode, monkeypatch):
    monitor = create_monitor(db_session)
    mock_perform_check(monkeypatch)

    run_check(monitor)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
    assert result.status_code == 200
    assert result.is_success is True
    assert result.error_message is None
    assert result.response_time_ms == 120


def test_unexpected_status_code(db_session, celery_eager_mode, monkeypatch):
    monitor = create_monitor(db_session)
    mock_perform_check(
        monkeypatch,
        is_success=False,
        status_code=503,
        error_message="Expected HTTP 200, received 503",
    )

    run_check(monitor)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "unknown"
    assert monitor.consecutive_failures == 1
    assert result.status_code == 503
    assert result.is_success is False
    assert "Expected HTTP 200, received 503" in result.error_message


def test_connection_failure(db_session, celery_eager_mode, monkeypatch):
    monitor = create_monitor(db_session)
    mock_perform_check(
        monkeypatch,
        is_success=False,
        status_code=None,
        error_message="Connection refused",
    )

    run_check(monitor)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "unknown"
    assert monitor.consecutive_failures == 1
    assert result.status_code is None
    assert result.is_success is False
    assert "Connection refused" in result.error_message
    assert result.response_time_ms == 120


def test_monitor_goes_down_after_three_failures(
    db_session,
    celery_eager_mode,
    monkeypatch,
):
    monitor = create_monitor(db_session, state="up")
    mock_perform_check(
        monkeypatch,
        is_success=False,
        status_code=503,
        error_message="Server returned 503",
    )

    run_check(monitor)
    db_session.refresh(monitor)
    assert monitor.state == "up"
    assert monitor.consecutive_failures == 1

    run_check(monitor)
    db_session.refresh(monitor)
    assert monitor.state == "up"
    assert monitor.consecutive_failures == 2

    run_check(monitor)
    db_session.refresh(monitor)
    assert monitor.state == "down"
    assert monitor.consecutive_failures == 3


def test_monitor_recovers_after_failure(
    db_session,
    celery_eager_mode,
    monkeypatch,
):
    monitor = create_monitor(
        db_session,
        state="down",
        consecutive_failures=3,
    )
    mock_perform_check(monkeypatch)

    run_check(monitor)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
    assert result.status_code == 200
    assert result.is_success is True
    assert result.error_message is None


def test_incident_lifecycle(db_session, celery_eager_mode, monkeypatch):
    monitor = create_monitor(db_session, state="up")
    mock_perform_check(
        monkeypatch,
        is_success=False,
        status_code=503,
        error_message="Server returned 503",
    )

    run_check(monitor)
    run_check(monitor)

    assert len(get_incidents(db_session, monitor.id)) == 0

    run_check(monitor)
    db_session.refresh(monitor)

    incidents = get_incidents(db_session, monitor.id)

    assert monitor.state == "down"
    assert monitor.consecutive_failures == 3
    assert len(incidents) == 1
    assert incidents[0].resolved_at is None
    assert incidents[0].last_error == "Server returned 503"

    first_incident_id = incidents[0].id

    run_check(monitor)

    incidents = get_incidents(db_session, monitor.id)

    assert len(incidents) == 1
    assert incidents[0].id == first_incident_id
    assert incidents[0].resolved_at is None

    mock_perform_check(monkeypatch)

    run_check(monitor)
    db_session.refresh(monitor)

    incidents = get_incidents(db_session, monitor.id)
    db_session.refresh(incidents[0])

    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
    assert len(incidents) == 1
    assert incidents[0].resolved_at is not None

    mock_perform_check(
        monkeypatch,
        is_success=False,
        status_code=503,
        error_message="Server returned 503",
    )

    run_check(monitor)
    run_check(monitor)
    run_check(monitor)
    db_session.refresh(monitor)

    incidents = get_incidents(db_session, monitor.id)

    assert monitor.state == "down"
    assert monitor.consecutive_failures == 3
    assert len(incidents) == 2
    assert incidents[0].id == first_incident_id
    assert incidents[0].resolved_at is not None
    assert incidents[1].resolved_at is None