
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.monitor_result import MonitorResult
from app.services.uptime import calculate_uptime


@pytest.fixture
def uptime_test_context():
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
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, TestingSessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_test_monitor(client, email):
    signup_response = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": "TestPass123",
            "workspace_name": "Uptime Test Workspace",
        },
    )
    assert signup_response.status_code == 201
    user = signup_response.json()

    login_response = client.post(
        "/auth/login",
        json={
            "email": email,
            "password": "TestPass123",
        },
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": str(user["workspace_id"]),
    }

    monitor_response = client.post(
        "/monitors",
        json={
            "name": "Uptime Test Monitor",
            "url": "https://example.com/",
            "method": "GET",
            "interval_seconds": 60,
            "timeout_seconds": 10,
            "expected_status": 200,
        },
        headers=headers,
    )
    assert monitor_response.status_code == 201

    return user["workspace_id"], monitor_response.json()["id"]


def test_calculate_uptime_windows(uptime_test_context):
    client, TestingSessionLocal = uptime_test_context
    workspace_id, monitor_id = create_test_monitor(
        client,
        "uptime@example.com",
    )
    now = datetime.now(timezone.utc)

    results = [
        (1, True),
        (12, False),
        (48, True),
        (240, False),
        (744, True),
    ]

    with TestingSessionLocal() as db:
        for hours_ago, is_success in results:
            db.add(
                MonitorResult(
                    workspace_id=workspace_id,
                    monitor_id=monitor_id,
                    checked_at=now - timedelta(hours=hours_ago),
                    status_code=200 if is_success else None,
                    response_time_ms=100 if is_success else None,
                    is_success=is_success,
                    error_message=None if is_success else "Connection failed",
                )
            )
        db.commit()

        uptime = calculate_uptime(
            db,
            monitor_id,
            workspace_id,
            now=now,
        )

    assert uptime["24h"] == {
        "total_checks": 2,
        "successful_checks": 1,
        "failed_checks": 1,
        "uptime_percentage": 50.0,
    }

    assert uptime["7d"] == {
        "total_checks": 3,
        "successful_checks": 2,
        "failed_checks": 1,
        "uptime_percentage": 66.67,
    }

    assert uptime["30d"] == {
        "total_checks": 4,
        "successful_checks": 2,
        "failed_checks": 2,
        "uptime_percentage": 50.0,
    }


def test_calculate_uptime_without_history(uptime_test_context):
    client, TestingSessionLocal = uptime_test_context
    workspace_id, monitor_id = create_test_monitor(
        client,
        "nohistory@example.com",
    )

    with TestingSessionLocal() as db:
        uptime = calculate_uptime(
            db,
            monitor_id,
            workspace_id,
        )

    for window in ("24h", "7d", "30d"):
        assert uptime[window] == {
            "total_checks": 0,
            "successful_checks": 0,
            "failed_checks": 0,
            "uptime_percentage": None,
        }


def test_calculate_uptime_is_workspace_scoped(uptime_test_context):
    client, TestingSessionLocal = uptime_test_context
    workspace_id, monitor_id = create_test_monitor(
        client,
        "workspace@example.com",
    )

    with TestingSessionLocal() as db:
        uptime = calculate_uptime(
            db,
            monitor_id,
            workspace_id + 999,
        )

    for window in ("24h", "7d", "30d"):
        assert uptime[window]["total_checks"] == 0
        assert uptime[window]["uptime_percentage"] is None
