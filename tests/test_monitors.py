
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.monitor import Monitor
from app.models.monitor_result import MonitorResult
from app.models.workspace import Workspace
from app.routers import monitors as monitors_router
from app.services.url_security import validate_monitor_url


@pytest.fixture
def test_context(monkeypatch):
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


def monitor_data(name="Test Monitor", interval=60):
    return {
        "name": name,
        "url": "https://example.com/",
        "method": "GET",
        "interval_seconds": interval,
        "timeout_seconds": 10,
        "expected_status": 200,
    }


def create_monitor(client, headers, name="Test Monitor", interval=60):
    return client.post(
        "/monitors",
        json=monitor_data(name, interval),
        headers=headers,
    )


def add_history_results(TestingSessionLocal, monitor_id, count=3):
    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        workspace_id = monitor.workspace_id
        now = datetime.now(timezone.utc)
        results = []

        for number in range(count):
            results.append(
                MonitorResult(
                    workspace_id=workspace_id,
                    monitor_id=monitor_id,
                    checked_at=now - timedelta(minutes=count - number),
                    status_code=200 if number % 2 == 0 else None,
                    response_time_ms=120 + number * 10 if number % 2 == 0 else None,
                    is_success=number % 2 == 0,
                    error_message=None if number % 2 == 0 else "Connection refused",
                )
            )

        db.add_all(results)
        db.commit()


def test_monitor_crud(test_context):
    client, _ = test_context
    user = signup(client, "admin@example.com", "Admin Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    list_response = client.get("/monitors", headers=headers)
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1

    get_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert get_response.status_code == 200

    update_response = client.patch(
        f"/monitors/{monitor_id}",
        json={"name": "Updated Monitor"},
        headers=headers,
    )
    assert update_response.status_code == 200
    assert update_response.json()["name"] == "Updated Monitor"

    delete_response = client.delete(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert delete_response.status_code == 204

    missing_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers,
    )
    assert missing_response.status_code == 404


def test_create_monitor_rejects_localhost(test_context, monkeypatch):
    client, _ = test_context
    user = signup(client, "ssrf_localhost@example.com", "SSRF Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    monkeypatch.setattr(
        monitors_router,
        "validate_monitor_url",
        validate_monitor_url,
    )

    data = monitor_data()
    data["url"] = "http://localhost:8000"

    response = client.post(
        "/monitors",
        json=data,
        headers=headers,
    )

    assert response.status_code == 422
    assert "Local network hostnames" in response.json()["detail"]


def test_create_monitor_rejects_loopback_ip(test_context, monkeypatch):
    client, _ = test_context
    user = signup(client, "ssrf_loopback@example.com", "Loopback Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    monkeypatch.setattr(
        monitors_router,
        "validate_monitor_url",
        validate_monitor_url,
    )

    data = monitor_data()
    data["url"] = "http://127.0.0.1:8000"

    response = client.post(
        "/monitors",
        json=data,
        headers=headers,
    )

    assert response.status_code == 422
    assert "non-public IP" in response.json()["detail"]


def test_update_monitor_rejects_unsafe_url(test_context, monkeypatch):
    client, _ = test_context
    user = signup(client, "ssrf_update@example.com", "Update SSRF Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    monkeypatch.setattr(
        monitors_router,
        "validate_monitor_url",
        validate_monitor_url,
    )

    response = client.patch(
        f"/monitors/{monitor_id}",
        json={"url": "http://127.0.0.1:8000"},
        headers=headers,
    )

    assert response.status_code == 422
    assert "non-public IP" in response.json()["detail"]


def test_free_plan_monitor_limit(test_context):
    client, _ = test_context
    user = signup(client, "free@example.com", "Free Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    for number in range(1, 4):
        response = create_monitor(
            client,
            headers,
            name=f"Free Monitor {number}",
        )
        assert response.status_code == 201

    response = create_monitor(
        client,
        headers,
        name="Free Monitor 4",
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Monitor limit reached for your plan"


def test_free_plan_minimum_interval(test_context):
    client, _ = test_context
    user = signup(client, "interval@example.com", "Interval Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    response = create_monitor(
        client,
        headers,
        name="Fast Monitor",
        interval=30,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Minimum interval for free plan is 60 seconds"


def test_pro_plan_limits(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "pro@example.com", "Pro Workspace")

    with TestingSessionLocal() as db:
        workspace = db.get(Workspace, user["workspace_id"])
        workspace.plan = "pro"
        db.commit()

    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    first_response = create_monitor(
        client,
        headers,
        name="Pro Monitor 1",
        interval=30,
    )
    assert first_response.status_code == 201

    for number in range(2, 21):
        response = create_monitor(
            client,
            headers,
            name=f"Pro Monitor {number}",
            interval=30,
        )
        assert response.status_code == 201

    response = create_monitor(
        client,
        headers,
        name="Pro Monitor 21",
        interval=30,
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Monitor limit reached for your plan"


def test_workspace_member_permissions_and_selection(test_context):
    client, _ = test_context
    admin = signup(client, "workspaceadmin@example.com", "Main Workspace")
    member = signup(client, "workspacemember@example.com", "Member Workspace")
    outsider = signup(client, "workspaceoutsider@example.com", "Outsider Workspace")

    admin_token = login(client, admin["email"])
    member_token = login(client, member["email"])

    admin_headers = auth_headers(admin_token, admin["workspace_id"])
    member_headers = auth_headers(member_token, admin["workspace_id"])

    invite_response = client.post(
        "/workspace/members",
        json={"email": member["email"]},
        headers=admin_headers,
    )
    assert invite_response.status_code == 201
    assert invite_response.json()["role"] == "member"

    duplicate_response = client.post(
        "/workspace/members",
        json={"email": member["email"]},
        headers=admin_headers,
    )
    assert duplicate_response.status_code == 409

    create_response = create_monitor(client, admin_headers)
    assert create_response.status_code == 201

    list_response = client.get("/monitors", headers=member_headers)
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1

    member_create_response = create_monitor(
        client,
        member_headers,
        name="Member Monitor",
    )
    assert member_create_response.status_code == 403

    missing_header_response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert missing_header_response.status_code == 400
    assert missing_header_response.json()["detail"] == "X-Workspace-ID header is required"

    own_workspace_headers = auth_headers(
        member_token,
        member["workspace_id"],
    )
    own_workspace_response = client.get(
        "/auth/me",
        headers=own_workspace_headers,
    )
    assert own_workspace_response.status_code == 200
    assert own_workspace_response.json()["role"] == "admin"

    invalid_workspace_response = client.get(
        "/auth/me",
        headers=auth_headers(member_token, 999),
    )
    assert invalid_workspace_response.status_code == 403

    another_workspace_response = client.get(
        "/auth/me",
        headers=auth_headers(member_token, outsider["workspace_id"]),
    )
    assert another_workspace_response.status_code == 403


def test_tenant_isolation(test_context):
    client, TestingSessionLocal = test_context
    admin_one = signup(client, "tenant1@example.com", "Tenant One")
    admin_two = signup(client, "tenant2@example.com", "Tenant Two")

    token_one = login(client, admin_one["email"])
    token_two = login(client, admin_two["email"])

    headers_one = auth_headers(token_one, admin_one["workspace_id"])
    headers_two = auth_headers(token_two, admin_two["workspace_id"])

    create_response = create_monitor(client, headers_one)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    add_history_results(TestingSessionLocal, monitor_id)

    get_response = client.get(
        f"/monitors/{monitor_id}",
        headers=headers_two,
    )
    assert get_response.status_code == 404

    history_response = client.get(
        f"/monitors/{monitor_id}/history",
        headers=headers_two,
    )
    assert history_response.status_code == 404

    update_response = client.patch(
        f"/monitors/{monitor_id}",
        json={"name": "Unauthorized Update"},
        headers=headers_two,
    )
    assert update_response.status_code == 404

    delete_response = client.delete(
        f"/monitors/{monitor_id}",
        headers=headers_two,
    )
    assert delete_response.status_code == 404

    list_response = client.get("/monitors", headers=headers_two)
    assert list_response.status_code == 200
    assert list_response.json() == []


def test_monitor_history_retrieval_and_ordering(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "history@example.com", "History Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    add_history_results(TestingSessionLocal, monitor_id)

    response = client.get(
        f"/monitors/{monitor_id}/history",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["monitor_id"] == monitor_id
    assert data["total"] == 3
    assert data["limit"] == 20
    assert data["offset"] == 0
    assert len(data["results"]) == 3

    checked_at_values = [
        result["checked_at"] for result in data["results"]
    ]
    assert checked_at_values == sorted(checked_at_values, reverse=True)


def test_monitor_history_pagination(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "pagination@example.com", "Pagination Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    add_history_results(TestingSessionLocal, monitor_id, count=5)

    first_response = client.get(
        f"/monitors/{monitor_id}/history?limit=2&offset=0",
        headers=headers,
    )
    second_response = client.get(
        f"/monitors/{monitor_id}/history?limit=2&offset=2",
        headers=headers,
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    first_data = first_response.json()
    second_data = second_response.json()

    assert first_data["total"] == 5
    assert len(first_data["results"]) == 2
    assert first_data["offset"] == 0

    assert second_data["total"] == 5
    assert len(second_data["results"]) == 2
    assert second_data["offset"] == 2

    first_ids = {result["id"] for result in first_data["results"]}
    second_ids = {result["id"] for result in second_data["results"]}

    assert first_ids.isdisjoint(second_ids)


def test_monitor_history_empty(test_context):
    client, _ = test_context
    user = signup(client, "emptyhistory@example.com", "Empty History Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    response = client.get(
        f"/monitors/{monitor_id}/history",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["monitor_id"] == monitor_id
    assert data["total"] == 0
    assert data["results"] == []


def test_monitor_history_invalid_monitor(test_context):
    client, _ = test_context
    user = signup(client, "invalidhistory@example.com", "Invalid History Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    response = client.get(
        "/monitors/999/history",
        headers=headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Monitor not found"


def test_monitor_uptime_calculation(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "uptime@example.com", "Uptime Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    add_history_results(TestingSessionLocal, monitor_id, count=3)

    response = client.get(
        f"/monitors/{monitor_id}/analytics/uptime",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["monitor_id"] == monitor_id
    assert data["total_checks"] == 3
    assert data["successful_checks"] == 2
    assert data["failed_checks"] == 1
    assert data["uptime_percentage"] == 66.67


def test_monitor_uptime_all_checks_successful(test_context):
    client, TestingSessionLocal = test_context
    user = signup(client, "uptimeall@example.com", "Uptime All Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        workspace_id = monitor.workspace_id
        now = datetime.now(timezone.utc)
        db.add_all([
            MonitorResult(
                workspace_id=workspace_id,
                monitor_id=monitor_id,
                checked_at=now - timedelta(minutes=2),
                status_code=200,
                response_time_ms=120,
                is_success=True,
                error_message=None,
            ),
            MonitorResult(
                workspace_id=workspace_id,
                monitor_id=monitor_id,
                checked_at=now - timedelta(minutes=1),
                status_code=200,
                response_time_ms=130,
                is_success=True,
                error_message=None,
            ),
        ])
        db.commit()

    response = client.get(
        f"/monitors/{monitor_id}/analytics/uptime",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["total_checks"] == 2
    assert data["successful_checks"] == 2
    assert data["failed_checks"] == 0
    assert data["uptime_percentage"] == 100.0


def test_monitor_uptime_empty_history(test_context):
    client, _ = test_context
    user = signup(client, "uptimeempty@example.com", "Uptime Empty Workspace")
    token = login(client, user["email"])
    headers = auth_headers(token, user["workspace_id"])

    create_response = create_monitor(client, headers)
    monitor_id = create_response.json()["id"]

    response = client.get(
        f"/monitors/{monitor_id}/analytics/uptime",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["monitor_id"] == monitor_id
    assert data["total_checks"] == 0
    assert data["successful_checks"] == 0
    assert data["failed_checks"] == 0
    assert data["uptime_percentage"] is None


def test_monitor_uptime_tenant_isolation(test_context):
    client, TestingSessionLocal = test_context
    admin_one = signup(client, "uptimetenant1@example.com", "Uptime Tenant One")
    admin_two = signup(client, "uptimetenant2@example.com", "Uptime Tenant Two")

    token_one = login(client, admin_one["email"])
    token_two = login(client, admin_two["email"])

    headers_one = auth_headers(token_one, admin_one["workspace_id"])
    headers_two = auth_headers(token_two, admin_two["workspace_id"])

    create_response = create_monitor(client, headers_one)
    assert create_response.status_code == 201
    monitor_id = create_response.json()["id"]

    add_history_results(TestingSessionLocal, monitor_id)

    response = client.get(
        f"/monitors/{monitor_id}/analytics/uptime",
        headers=headers_two,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Monitor not found"
