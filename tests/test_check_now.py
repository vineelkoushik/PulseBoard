
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import get_db
from app.models.base import Base
import app.routers.monitors as monitors_router


@pytest.fixture
def test_context():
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
        yield client

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def signup(client, email, workspace_name):
    response = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": "TestPass123",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201
    return response.json()


def login(client, email):
    response = client.post(
        "/auth/login",
        json={
            "email": email,
            "password": "TestPass123",
        },
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def auth_headers(token, workspace_id):
    return {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": str(workspace_id),
    }


def create_monitor(client, headers):
    response = client.post(
        "/monitors",
        json={
            "name": "Check Now Test",
            "url": "https://example.com/",
            "method": "GET",
            "interval_seconds": 60,
            "timeout_seconds": 10,
            "expected_status": 200,
        },
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_admin_can_queue_check(test_context, monkeypatch):
    client = test_context

    user = signup(
        client,
        "checkadmin@example.com",
        "Check Admin Workspace",
    )
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    monitor_id = create_monitor(client, headers)

    def fake_delay(received_monitor_id):
        assert received_monitor_id == monitor_id
        return SimpleNamespace(id="test-celery-task-id")

    monkeypatch.setattr(
        monitors_router,
        "run_check",
        SimpleNamespace(delay=fake_delay),
    )

    response = client.post(
        f"/monitors/{monitor_id}/check-now",
        headers=headers,
    )

    assert response.status_code == 202
    assert response.json() == {
        "message": "Monitor check queued successfully",
        "monitor_id": monitor_id,
        "task_id": "test-celery-task-id",
    }


def test_member_cannot_queue_check(test_context, monkeypatch):
    client = test_context

    admin = signup(
        client,
        "checkowner@example.com",
        "Check Owner Workspace",
    )
    member = signup(
        client,
        "checkmember@example.com",
        "Check Member Workspace",
    )

    admin_token = login(client, admin["email"])
    member_token = login(client, member["email"])

    admin_headers = auth_headers(
        admin_token,
        admin["workspace_id"],
    )
    member_headers = auth_headers(
        member_token,
        admin["workspace_id"],
    )

    invite_response = client.post(
        "/workspace/members",
        json={"email": member["email"]},
        headers=admin_headers,
    )
    assert invite_response.status_code == 201

    monitor_id = create_monitor(client, admin_headers)

    response = client.post(
        f"/monitors/{monitor_id}/check-now",
        headers=member_headers,
    )

    assert response.status_code == 403


def test_other_workspace_cannot_queue_check(test_context):
    client = test_context

    admin_one = signup(
        client,
        "checktenant1@example.com",
        "Check Tenant One",
    )
    admin_two = signup(
        client,
        "checktenant2@example.com",
        "Check Tenant Two",
    )

    token_one = login(client, admin_one["email"])
    token_two = login(client, admin_two["email"])

    headers_one = auth_headers(
        token_one,
        admin_one["workspace_id"],
    )
    headers_two = auth_headers(
        token_two,
        admin_two["workspace_id"],
    )

    monitor_id = create_monitor(client, headers_one)

    response = client.post(
        f"/monitors/{monitor_id}/check-now",
        headers=headers_two,
    )

    assert response.status_code == 404
