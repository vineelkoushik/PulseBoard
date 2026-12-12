
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.database import get_db
from app.models.base import Base
from app.services.url_security import UnsafeURLError, validate_webhook_url


@pytest.mark.parametrize(
    "url",
    [
        "https://discord.com/api/webhooks/123/test-token",
        "https://discordapp.com/api/webhooks/123/test-token",
    ],
)
def test_accepts_approved_discord_webhook_urls(url):
    validate_webhook_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://discord.com/api/webhooks/123/test-token",
        "https://example.com/api/webhooks/123/test-token",
        "https://discord.com:8443/api/webhooks/123/test-token",
        "https://user:password@discord.com/api/webhooks/123/test-token",
        "https://discord.com/other/path",
        "https://discord.com.evil.example/api/webhooks/123/test-token",
        "not-a-valid-url",
    ],
)
def test_rejects_unsafe_webhook_urls(url):
    with pytest.raises(UnsafeURLError):
        validate_webhook_url(url)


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


def signup(client):
    response = client.post(
        "/auth/signup",
        json={
            "email": "webhooksecurity@example.com",
            "password": "TestPass123",
            "workspace_name": "Webhook Security Workspace",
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


def test_api_rejects_non_discord_https_webhook(test_context):
    client = test_context
    user = signup(client)
    token = login(client, user["email"])
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": str(user["workspace_id"]),
    }

    response = client.post(
        "/alert-channels",
        json={
            "channel_type": "webhook",
            "target_url": "https://example.com/api/webhooks/123/test-token",
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Webhook URL must use an approved Discord hostname"
    )


def test_api_rejects_discord_webhook_on_nonstandard_port(test_context):
    client = test_context
    user = signup(client)
    token = login(client, user["email"])
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": str(user["workspace_id"]),
    }

    response = client.post(
        "/alert-channels",
        json={
            "channel_type": "webhook",
            "target_url": "https://discord.com:8443/api/webhooks/123/test-token",
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Webhook URL must use port 443"
