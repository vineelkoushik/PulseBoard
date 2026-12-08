
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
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


def test_run_check_executes_in_eager_mode(db_session, monkeypatch):
    workspace = Workspace(
        name="Celery Test Workspace",
        slug="celery-test-workspace",
        plan="free",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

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
    db_session.add(monitor)
    db_session.commit()
    db_session.refresh(monitor)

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
