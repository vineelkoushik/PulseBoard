
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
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


def create_monitor(db):
    workspace = Workspace(
        name="Cleanup Test Workspace",
        slug="cleanup-test-workspace",
        plan="free",
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)

    monitor = Monitor(
        workspace_id=workspace.id,
        name="Cleanup Test Monitor",
        url="https://example.com/",
        method="GET",
        interval_seconds=60,
        timeout_seconds=5,
        expected_status=200,
        is_active=True,
        state="up",
        consecutive_failures=0,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)

    return workspace, monitor


def create_result(db, workspace, monitor, checked_at):
    result = MonitorResult(
        workspace_id=workspace.id,
        monitor_id=monitor.id,
        checked_at=checked_at,
        status_code=200,
        response_time_ms=100,
        is_success=True,
        error_message=None,
    )
    db.add(result)
    db.commit()
    db.refresh(result)
    return result


def test_cleanup_deletes_old_results_and_keeps_recent_results(db_session):
    workspace, monitor = create_monitor(db_session)
    now = datetime.now(timezone.utc)

    old_result = create_result(
        db_session,
        workspace,
        monitor,
        now - timedelta(days=31),
    )
    old_result_id = old_result.id

    recent_result = create_result(
        db_session,
        workspace,
        monitor,
        now - timedelta(days=10),
    )
    recent_result_id = recent_result.id

    deleted_count = celery_tasks.cleanup_old_monitor_results.run()

    db_session.expire_all()

    remaining_results = db_session.scalars(
        select(MonitorResult)
    ).all()

    assert deleted_count == 1
    assert len(remaining_results) == 1
    assert remaining_results[0].id == recent_result_id
    assert db_session.get(MonitorResult, old_result_id) is None


def test_cleanup_returns_zero_when_no_old_results_exist(db_session):
    workspace, monitor = create_monitor(db_session)

    create_result(
        db_session,
        workspace,
        monitor,
        datetime.now(timezone.utc) - timedelta(days=5),
    )

    deleted_count = celery_tasks.cleanup_old_monitor_results.run()

    remaining_results = db_session.scalars(
        select(MonitorResult)
    ).all()

    assert deleted_count == 0
    assert len(remaining_results) == 1
