from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app.routers import monitors as monitors_router
from app import celery_tasks


@pytest.fixture
def api_context(monkeypatch):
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

    def override_get_db():
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(
        monitors_router,
        "validate_monitor_url",
        lambda url: None,
    )

    with TestClient(app) as client:
        yield client, TestingSessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_admin(client, email="cache@example.com"):
    response = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": "TestPass123",
            "workspace_name": "Cache Workspace",
        },
    )
    assert response.status_code == 201
    user = response.json()

    login_response = client.post(
        "/auth/login",
        json={
            "email": email,
            "password": "TestPass123",
        },
    )
    assert login_response.status_code == 200

    headers = {
        "Authorization": f"Bearer {login_response.json()['access_token']}",
        "X-Workspace-ID": str(user["workspace_id"]),
    }
    return user, headers


def monitor_payload(is_public=False):
    return {
        "name": "Cache Test Monitor",
        "url": "https://example.com/",
        "method": "GET",
        "interval_seconds": 60,
        "timeout_seconds": 10,
        "expected_status": 200,
        "is_public": is_public,
    }


def create_monitor(client, headers, is_public=False):
    return client.post(
        "/monitors",
        json=monitor_payload(is_public),
        headers=headers,
    )


def test_create_public_monitor_invalidates_cache(api_context, monkeypatch):
    client, _ = api_context
    user, headers = create_admin(client)

    invalidated = []
    monkeypatch.setattr(
        monitors_router,
        "invalidate_status_cache",
        invalidated.append,
    )

    response = create_monitor(client, headers, is_public=True)

    assert response.status_code == 201
    assert invalidated == ["cache-workspace"]


def test_making_monitor_public_invalidates_cache(api_context, monkeypatch):
    client, _ = api_context
    _, headers = create_admin(client)

    create_response = create_monitor(client, headers)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    invalidated = []
    monkeypatch.setattr(
        monitors_router,
        "invalidate_status_cache",
        invalidated.append,
    )

    response = client.patch(
        f"/monitors/{monitor_id}",
        json={"is_public": True},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["is_public"] is True
    assert invalidated == ["cache-workspace"]


def test_making_monitor_private_invalidates_cache(api_context, monkeypatch):
    client, _ = api_context
    _, headers = create_admin(client)

    create_response = create_monitor(client, headers, is_public=True)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    invalidated = []
    monkeypatch.setattr(
        monitors_router,
        "invalidate_status_cache",
        invalidated.append,
    )

    response = client.patch(
        f"/monitors/{monitor_id}",
        json={"is_public": False},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["is_public"] is False
    assert invalidated == ["cache-workspace"]


def test_deleting_public_monitor_invalidates_cache(api_context, monkeypatch):
    client, _ = api_context
    _, headers = create_admin(client)

    create_response = create_monitor(client, headers, is_public=True)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    invalidated = []
    monkeypatch.setattr(
        monitors_router,
        "invalidate_status_cache",
        invalidated.append,
    )

    response = client.delete(
        f"/monitors/{monitor_id}",
        headers=headers,
    )

    assert response.status_code == 204
    assert invalidated == ["cache-workspace"]


@pytest.fixture
def celery_context(monkeypatch):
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
            workspace = Workspace(
                name="Celery Cache Workspace",
                slug="celery-cache-workspace",
                plan="free",
            )
            db.add(workspace)
            db.commit()
            db.refresh(workspace)

            monitor = Monitor(
                workspace_id=workspace.id,
                name="Public Celery Monitor",
                url="https://example.com/",
                method="GET",
                interval_seconds=60,
                timeout_seconds=5,
                expected_status=200,
                is_active=True,
                is_public=True,
                state="unknown",
                consecutive_failures=0,
            )
            db.add(monitor)
            db.commit()
            db.refresh(monitor)
            yield monitor.id, TestingSessionLocal
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_public_monitor_check_invalidates_cache_after_commit(
    celery_context,
    monkeypatch,
):
    monitor_id, TestingSessionLocal = celery_context

    monkeypatch.setattr(
        celery_tasks,
        "perform_check",
        lambda **kwargs: (True, 200, 120, None),
    )

    invalidated = []

    def invalidate_after_commit(slug):
        with TestingSessionLocal() as db:
            result = db.scalar(
                select(MonitorResult).where(
                    MonitorResult.monitor_id == monitor_id
                )
            )
            assert result is not None
            assert result.is_success is True
        invalidated.append(slug)

    monkeypatch.setattr(
        celery_tasks,
        "invalidate_status_cache",
        invalidate_after_commit,
    )

    celery_tasks.run_check.run(monitor_id)

    assert invalidated == ["celery-cache-workspace"]
