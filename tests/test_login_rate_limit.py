
from app.services import login_rate_limit


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.expirations = {}

    def mget(self, keys):
        return [
            str(self.data[key]) if key in self.data else None
            for key in keys
        ]

    def ttl(self, key):
        return self.expirations.get(key, -1)

    def delete(self, key):
        self.data.pop(key, None)
        self.expirations.pop(key, None)

    def eval(self, script, number_of_keys, *args):
        keys = args[:number_of_keys]
        limit = int(args[number_of_keys])
        ttl = int(args[number_of_keys + 1])

        email_count = self.data.get(keys[0], 0)
        ip_count = self.data.get(keys[1], 0)

        if email_count >= limit or ip_count >= limit:
            return 0

        for key in keys:
            self.data[key] = self.data.get(key, 0) + 1

            if self.data[key] == 1:
                self.expirations[key] = ttl

        return 1


def install_fake_redis(monkeypatch):
    fake_redis = FakeRedis()
    monkeypatch.setattr(
        login_rate_limit,
        "redis_client",
        fake_redis,
    )
    return fake_redis


def test_allows_first_five_failed_logins(monkeypatch):
    install_fake_redis(monkeypatch)

    for _ in range(5):
        assert login_rate_limit.record_failed_login(
            "alice@example.com",
            "192.0.2.10",
        ) is None


def test_blocks_sixth_failed_login(monkeypatch):
    install_fake_redis(monkeypatch)

    for _ in range(5):
        login_rate_limit.record_failed_login(
            "alice@example.com",
            "192.0.2.10",
        )

    retry_after = login_rate_limit.record_failed_login(
        "alice@example.com",
        "192.0.2.10",
    )

    assert retry_after == 900


def test_blocked_email_is_detected_before_login(monkeypatch):
    install_fake_redis(monkeypatch)

    for _ in range(5):
        login_rate_limit.record_failed_login(
            "alice@example.com",
            "192.0.2.10",
        )

    assert login_rate_limit.get_login_retry_after(
        "alice@example.com",
        "192.0.2.10",
    ) == 900


def test_counters_expire_after_fifteen_minutes(monkeypatch):
    fake_redis = install_fake_redis(monkeypatch)

    login_rate_limit.record_failed_login(
        "alice@example.com",
        "192.0.2.10",
    )

    assert set(fake_redis.expirations.values()) == {900}


def test_successful_login_clears_email_failures(monkeypatch):
    fake_redis = install_fake_redis(monkeypatch)

    login_rate_limit.record_failed_login(
        "alice@example.com",
        "192.0.2.10",
    )

    login_rate_limit.clear_email_failures(
        "alice@example.com"
    )

    email_key, ip_key = login_rate_limit._get_login_keys(
        "alice@example.com",
        "192.0.2.10",
    )

    assert email_key not in fake_redis.data
    assert ip_key in fake_redis.data


def test_email_comparison_is_case_insensitive(monkeypatch):
    fake_redis = install_fake_redis(monkeypatch)

    login_rate_limit.record_failed_login(
        "Alice@Example.com",
        "192.0.2.10",
    )

    assert login_rate_limit.get_login_retry_after(
        "alice@example.com",
        "192.0.2.10",
    ) is None

    email_key, _ = login_rate_limit._get_login_keys(
        "alice@example.com",
        "192.0.2.10",
    )

    assert fake_redis.data[email_key] == 1


def test_ip_limit_applies_across_different_emails(monkeypatch):
    install_fake_redis(monkeypatch)

    for number in range(5):
        assert login_rate_limit.record_failed_login(
            f"user{number}@example.com",
            "192.0.2.10",
        ) is None

    assert login_rate_limit.get_login_retry_after(
        "another@example.com",
        "192.0.2.10",
    ) == 900
