import pytest
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app import worker
@pytest.fixture
def db_session():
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
    with TestingSessionLocal() as db:
        yield db
    Base.metadata.drop_all(bind=engine)
    engine.dispose()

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

def mock_http_client(monkeypatch, status_code=200, error=None):
    class FakeClient:
        def __init__(self, timeout, follow_redirects):
            self.timeout = timeout
            self.follow_redirects = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def request(self, method, url):
            if error is not None:
                raise error
            return type("FakeResponse", (), {"status_code": status_code})()

    monkeypatch.setattr(worker.httpx, "Client", FakeClient)

def get_latest_result(db, monitor_id):
    return db.scalar(
        select(MonitorResult)
        .where(MonitorResult.monitor_id == monitor_id)
        .order_by(MonitorResult.checked_at.desc())
    )

def test_successful_monitor_check(db_session, monkeypatch):
    monitor = create_monitor(
        db_session,
        state="unknown",
        consecutive_failures=0,
    )
    mock_http_client(monkeypatch, status_code=200)

    worker.check_monitor(monitor, db_session)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
    assert monitor.next_check_at is not None
    assert result.status_code == 200
    assert result.is_success is True
    assert result.error_message is None
    assert result.response_time_ms is not None

def test_unexpected_status_code(db_session, monkeypatch):
    monitor = create_monitor(db_session)
    mock_http_client(monkeypatch, status_code=503)

    worker.check_monitor(monitor, db_session)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "down"
    assert monitor.consecutive_failures == 1
    assert result.status_code == 503
    assert result.is_success is False
    assert "Expected HTTP 200, received 503" in result.error_message

def test_connection_failure(db_session, monkeypatch):
    monitor = create_monitor(db_session)
    mock_http_client(
        monkeypatch,
        error=httpx.ConnectError("Connection refused"),
    )

    worker.check_monitor(monitor, db_session)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "down"
    assert monitor.consecutive_failures == 1
    assert result.status_code is None
    assert result.is_success is False
    assert "Connection refused" in result.error_message
    assert result.response_time_ms is not None

def test_monitor_recovers_after_failure(db_session, monkeypatch):
    monitor = create_monitor(
        db_session,
        state="down",
        consecutive_failures=3,
    )
    mock_http_client(monkeypatch, status_code=200)

    worker.check_monitor(monitor, db_session)

    db_session.refresh(monitor)
    result = get_latest_result(db_session, monitor.id)

    assert monitor.state == "up"
    assert monitor.consecutive_failures == 0
    assert result.status_code == 200
    assert result.is_success is True
    assert result.error_message is None
