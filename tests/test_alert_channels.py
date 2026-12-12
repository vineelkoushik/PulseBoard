
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base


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

    try:
        with TestClient(app) as client:
            yield client
    finally:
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


def create_channel(client, headers):
    return client.post(
        "/alert-channels",
        json={
            "channel_type": "webhook",
            "target_url": "https://discord.com/api/webhooks/123/test-token",
        },
        headers=headers,
    )


def add_member(client, admin_headers, member_email):
    response = client.post(
        "/workspace/members",
        json={"email": member_email},
        headers=admin_headers,
    )
    assert response.status_code == 201


def test_admin_can_create_alert_channel(test_context):
    client = test_context
    admin = signup(
        client,
        "alertadmin@example.com",
        "Alert Admin Workspace",
    )
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    response = create_channel(client, headers)

    assert response.status_code == 201
    data = response.json()
    assert data["workspace_id"] == admin["workspace_id"]
    assert data["channel_type"] == "webhook"
    assert "target_url" not in data


def test_http_webhook_url_is_rejected(test_context):
    client = test_context
    admin = signup(
        client,
        "alerthttps@example.com",
        "Alert HTTPS Workspace",
    )
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    response = client.post(
        "/alert-channels",
        json={
            "channel_type": "webhook",
            "target_url": "http://discord.com/api/webhooks/123/test-token",
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Webhook URL must use HTTPS"


def test_admin_can_list_alert_channels(test_context):
    client = test_context
    admin = signup(
        client,
        "alertlist@example.com",
        "Alert List Workspace",
    )
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    created = create_channel(client, headers)
    assert created.status_code == 201

    response = client.get("/alert-channels", headers=headers)

    assert response.status_code == 200
    channels = response.json()["channels"]
    assert len(channels) == 1
    assert channels[0]["id"] == created.json()["id"]


def test_member_can_list_but_cannot_create_or_delete_channels(test_context):
    client = test_context
    admin = signup(
        client,
        "alertowner@example.com",
        "Alert Member Workspace",
    )
    member = signup(
        client,
        "alertmember@example.com",
        "Alert Member Personal Workspace",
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

    add_member(client, admin_headers, member["email"])

    created = create_channel(client, admin_headers)
    assert created.status_code == 201
    channel_id = created.json()["id"]

    list_response = client.get(
        "/alert-channels",
        headers=member_headers,
    )
    create_response = create_channel(client, member_headers)
    delete_response = client.delete(
        f"/alert-channels/{channel_id}",
        headers=member_headers,
    )

    assert list_response.status_code == 200
    assert len(list_response.json()["channels"]) == 1
    assert create_response.status_code == 403
    assert delete_response.status_code == 403


def test_workspace_cannot_access_another_workspaces_channels(test_context):
    client = test_context
    admin_one = signup(
        client,
        "alerttenant1@example.com",
        "Alert Tenant One",
    )
    admin_two = signup(
        client,
        "alerttenant2@example.com",
        "Alert Tenant Two",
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

    created = create_channel(client, headers_one)
    assert created.status_code == 201
    channel_id = created.json()["id"]

    list_response = client.get(
        "/alert-channels",
        headers=headers_two,
    )
    delete_response = client.delete(
        f"/alert-channels/{channel_id}",
        headers=headers_two,
    )

    assert list_response.status_code == 200
    assert list_response.json()["channels"] == []
    assert delete_response.status_code == 404


def test_admin_can_delete_alert_channel(test_context):
    client = test_context
    admin = signup(
        client,
        "alertdelete@example.com",
        "Alert Delete Workspace",
    )
    token = login(client, admin["email"])
    headers = auth_headers(token, admin["workspace_id"])

    created = create_channel(client, headers)
    assert created.status_code == 201
    channel_id = created.json()["id"]

    delete_response = client.delete(
        f"/alert-channels/{channel_id}",
        headers=headers,
    )

    assert delete_response.status_code == 204

    list_response = client.get(
        "/alert-channels",
        headers=headers,
    )

    assert list_response.status_code == 200
    assert list_response.json()["channels"] == []
