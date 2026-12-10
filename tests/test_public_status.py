
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from redis.exceptions import RedisError

from app.main import app
from app.database import get_db
from app.models.base import Base
from app.models.workspace import Workspace
from app.models.monitor import Monitor
from app.models.incident import Incident
from app.routers import public_status
from app.services import status_cache


@pytest.fixture
def public_status_context():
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


def create_test_workspace(client, email):
    signup_response = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": "TestPass123",
            "workspace_name": "Public Status Test Workspace",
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

    headers = {
        "Authorization": f"Bearer {login_response.json()['access_token']}",
        "X-Workspace-ID": str(user["workspace_id"]),
    }

    return user["workspace_id"], headers


def create_test_monitor(client, headers, name):
    response = client.post(
        "/monitors",
        json={
            "name": name,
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


def disable_cache(monkeypatch):
    monkeypatch.setattr(
        public_status,
        "get_cached_status",
        lambda slug: None,
    )
    monkeypatch.setattr(
        public_status,
        "set_cached_status",
        lambda slug, payload: None,
    )


def test_public_status_only_shows_public_monitors(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "visibility@example.com",
    )

    public_id = create_test_monitor(
        client,
        headers,
        "Public Monitor",
    )
    private_id = create_test_monitor(
        client,
        headers,
        "Private Monitor",
    )

    with TestingSessionLocal() as db:
        public_monitor = db.get(Monitor, public_id)
        private_monitor = db.get(Monitor, private_id)

        public_monitor.is_public = True
        public_monitor.state = "up"
        private_monitor.is_public = False
        private_monitor.state = "up"
        db.commit()

        workspace = db.get(Workspace, workspace_id)
        slug = workspace.slug

    disable_cache(monkeypatch)

    response = client.get(f"/status/{slug}/json")

    assert response.status_code == 200
    data = response.json()

    assert len(data["monitors"]) == 1
    assert data["monitors"][0]["monitor_id"] == public_id
    assert data["monitors"][0]["name"] == "Public Monitor"


def test_public_status_reports_major_outage(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "outage@example.com",
    )

    monitor_id = create_test_monitor(
        client,
        headers,
        "Down Monitor",
    )

    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        monitor.is_public = True
        monitor.state = "down"
        db.commit()

        workspace = db.get(Workspace, workspace_id)
        slug = workspace.slug

    disable_cache(monkeypatch)

    response = client.get(f"/status/{slug}/json")

    assert response.status_code == 200
    data = response.json()

    assert data["overall_status"] == "major_outage"
    assert data["monitors"][0]["state"] == "down"


def test_unknown_workspace_returns_404(
    public_status_context,
    monkeypatch,
):
    client, _ = public_status_context
    disable_cache(monkeypatch)

    response = client.get(
        "/status/workspace-does-not-exist/json"
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Public status page not found"


def test_public_status_uses_cached_response(
    public_status_context,
    monkeypatch,
):
    client, _ = public_status_context

    cached_payload = {
        "workspace_name": "Cached Workspace",
        "workspace_slug": "cached-workspace",
        "overall_status": "operational",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "monitors": [],
        "incidents": [],
    }

    monkeypatch.setattr(
        public_status,
        "get_cached_status",
        lambda slug: cached_payload,
    )

    def unexpected_cache_write(slug, payload):
        pytest.fail("Cache write should not happen on a cache hit")

    monkeypatch.setattr(
        public_status,
        "set_cached_status",
        unexpected_cache_write,
    )

    response = client.get("/status/cached-workspace/json")

    assert response.status_code == 200
    assert response.json()["workspace_name"] == "Cached Workspace"


def test_public_status_falls_back_to_database_when_redis_fails(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "redisfallback@example.com",
    )

    monitor_id = create_test_monitor(
        client,
        headers,
        "Fallback Monitor",
    )

    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        monitor.is_public = True
        monitor.state = "up"
        db.commit()

        workspace = db.get(Workspace, workspace_id)
        slug = workspace.slug

    def fail_get(key):
        raise RedisError("Redis unavailable")

    def fail_setex(key, ttl, value):
        raise RedisError("Redis unavailable")

    monkeypatch.setattr(
        status_cache.redis_client,
        "get",
        fail_get,
    )
    monkeypatch.setattr(
        status_cache.redis_client,
        "setex",
        fail_setex,
    )

    response = client.get(f"/status/{slug}/json")

    assert response.status_code == 200
    data = response.json()

    assert data["workspace_slug"] == slug
    assert len(data["monitors"]) == 1
    assert data["monitors"][0]["monitor_id"] == monitor_id


def test_cache_write_failure_does_not_break_status_response(
    monkeypatch,
):
    def fail_setex(key, ttl, value):
        raise RedisError("Redis unavailable")

    monkeypatch.setattr(
        status_cache.redis_client,
        "setex",
        fail_setex,
    )

    status_cache.set_cached_status(
        "test-workspace",
        {"overall_status": "operational"},
    )


def test_public_status_shows_only_public_monitor_incidents(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "publicincidents@example.com",
    )

    public_id = create_test_monitor(client, headers, "Public Monitor")
    private_id = create_test_monitor(client, headers, "Private Monitor")

    now = datetime.now(timezone.utc)

    with TestingSessionLocal() as db:
        public_monitor = db.get(Monitor, public_id)
        private_monitor = db.get(Monitor, private_id)

        public_monitor.is_public = True
        private_monitor.is_public = False

        db.add_all([
            Incident(
                workspace_id=workspace_id,
                monitor_id=public_id,
                started_at=now - timedelta(hours=2),
                resolved_at=now - timedelta(hours=1),
                last_error="Public incident internal error",
            ),
            Incident(
                workspace_id=workspace_id,
                monitor_id=private_id,
                started_at=now - timedelta(minutes=30),
                last_error="Private incident internal error",
            ),
        ])

        db.commit()
        slug = db.get(Workspace, workspace_id).slug

    disable_cache(monkeypatch)

    response = client.get(f"/status/{slug}/json")

    assert response.status_code == 200

    incidents = response.json()["incidents"]

    assert len(incidents) == 1
    assert incidents[0]["monitor_name"] == "Public Monitor"
    assert incidents[0]["resolved_at"] is not None
    assert "last_error" not in incidents[0]
    assert "workspace_id" not in incidents[0]


def test_public_status_shows_ongoing_incidents(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "ongoingincidents@example.com",
    )

    monitor_id = create_test_monitor(
        client,
        headers,
        "Ongoing Monitor",
    )

    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        monitor.is_public = True

        db.add(
            Incident(
                workspace_id=workspace_id,
                monitor_id=monitor_id,
                started_at=datetime.now(timezone.utc),
                resolved_at=None,
                last_error="Internal server error",
            )
        )

        db.commit()
        slug = db.get(Workspace, workspace_id).slug

    disable_cache(monkeypatch)

    json_response = client.get(f"/status/{slug}/json")

    assert json_response.status_code == 200
    assert json_response.json()["incidents"][0]["resolved_at"] is None

    html_response = client.get(f"/status/{slug}")

    assert html_response.status_code == 200
    assert "Recent Incidents" in html_response.text
    assert "Ongoing" in html_response.text
    assert "Internal server error" not in html_response.text


def test_public_status_returns_latest_ten_incidents(
    public_status_context,
    monkeypatch,
):
    client, TestingSessionLocal = public_status_context
    workspace_id, headers = create_test_workspace(
        client,
        "latestincidents@example.com",
    )

    monitor_id = create_test_monitor(
        client,
        headers,
        "Incident Monitor",
    )

    now = datetime.now(timezone.utc)

    with TestingSessionLocal() as db:
        monitor = db.get(Monitor, monitor_id)
        monitor.is_public = True

        for index in range(12):
            db.add(
                Incident(
                    workspace_id=workspace_id,
                    monitor_id=monitor_id,
                    started_at=now - timedelta(hours=index),
                    resolved_at=now - timedelta(hours=index) + timedelta(minutes=5),
                )
            )

        db.commit()
        slug = db.get(Workspace, workspace_id).slug

    disable_cache(monkeypatch)

    response = client.get(f"/status/{slug}/json")

    assert response.status_code == 200

    incidents = response.json()["incidents"]

    assert len(incidents) == 10
    assert incidents[0]["started_at"] > incidents[-1]["started_at"]
