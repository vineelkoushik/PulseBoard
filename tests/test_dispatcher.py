from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app import dispatcher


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
    monkeypatch.setattr(dispatcher, "SessionLocal", TestingSessionLocal)
    with TestingSessionLocal() as db:
        yield db
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_monitor(db, name, next_check_at=None, is_active=True, interval=60):
    workspace = db.scalar(
        select(Workspace).where(Workspace.slug == "dispatcher-test")
    )
    if workspace is None:
        workspace = Workspace(
            name="Dispatcher Test Workspace",
            slug="dispatcher-test",
            plan="free",
        )
        db.add(workspace)
        db.commit()
        db.refresh(workspace)

    monitor = Monitor(
        workspace_id=workspace.id,
        name=name,
        url="https://example.com/",
        method="GET",
        interval_seconds=interval,
        timeout_seconds=5,
        expected_status=200,
        is_active=is_active,
        next_check_at=next_check_at,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return monitor


def test_dispatches_due_monitors_and_skips_future_and_inactive(
    db_session,
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    new_monitor = create_monitor(db_session, "New Monitor")
    overdue_monitor = create_monitor(
        db_session,
        "Overdue Monitor",
        next_check_at=now - timedelta(minutes=5),
        interval=90,
    )
    create_monitor(
        db_session,
        "Future Monitor",
        next_check_at=now + timedelta(hours=1),
    )
    create_monitor(
        db_session,
        "Inactive Monitor",
        is_active=False,
    )

    queued_ids = []
    committed_times = {}

    def fake_delay(monitor_id):
        with dispatcher.SessionLocal() as check_db:
            saved_monitor = check_db.get(Monitor, monitor_id)
            committed_times[monitor_id] = saved_monitor.next_check_at
        queued_ids.append(monitor_id)

    monkeypatch.setattr(dispatcher.run_check, "delay", fake_delay)

    dispatched_ids = dispatcher.dispatch_due_monitors()

    assert set(dispatched_ids) == {new_monitor.id, overdue_monitor.id}
    assert set(queued_ids) == {new_monitor.id, overdue_monitor.id}

    db_session.expire_all()
    updated_new = db_session.get(Monitor, new_monitor.id)
    updated_overdue = db_session.get(Monitor, overdue_monitor.id)

    assert updated_new.next_check_at is not None
    assert updated_overdue.next_check_at is not None
    assert committed_times[new_monitor.id] is not None
    assert committed_times[overdue_monitor.id] is not None

    new_time = updated_new.next_check_at
    overdue_time = updated_overdue.next_check_at

    if new_time.tzinfo is None:
        new_time = new_time.replace(tzinfo=timezone.utc)
    if overdue_time.tzinfo is None:
        overdue_time = overdue_time.replace(tzinfo=timezone.utc)

    assert new_time >= now + timedelta(seconds=55)
    assert overdue_time >= now + timedelta(seconds=85)


def test_returns_empty_list_when_no_monitors_are_due(
    db_session,
    monkeypatch,
):
    create_monitor(
        db_session,
        "Future Monitor",
        next_check_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )

    queued_ids = []
    monkeypatch.setattr(
        dispatcher.run_check,
        "delay",
        lambda monitor_id: queued_ids.append(monitor_id),
    )

    dispatched_ids = dispatcher.dispatch_due_monitors()

    assert dispatched_ids == []
    assert queued_ids == []

