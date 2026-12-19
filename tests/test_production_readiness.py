from cockpit.services.readiness import (
    ProductionReadiness,
    celery_worker_queue_check,
    database_connectivity_check,
    redis_connectivity_check,
)

FERNET_KEY = "EFONWtQiHXh-5vpx9TVH0qCuVCkqUgJutdYjRM3J_iE="


def _status_by_key(report):
    return {check.key: check.status for check in report.checks}


def test_readiness_describes_actual_telemetry_configuration():
    env = {"AUTOREACH_TELEMETRY_MODE": "summary", "AUTOREACH_PHOENIX_ENDPOINT": "private-endpoint"}

    def check():
        report = ProductionReadiness(env).evaluate()
        return next(item for item in report.checks if item.key == "phoenix_endpoint")

    summary = check()
    assert summary.status == "PASS" and "summaries" in summary.detail
    assert "private-endpoint" not in summary.detail
    env["AUTOREACH_DISABLE_TELEMETRY"] = "1"
    disabled = check()
    assert disabled.status == "WARN" and "disabled" in disabled.detail


def test_readiness_fails_closed_for_missing_required_env():
    report = ProductionReadiness(env={}).evaluate()

    assert report.is_production_ready is False
    statuses = _status_by_key(report)
    assert statuses["database_url"] == "FAIL"
    assert statuses["redis_url"] == "FAIL"
    assert statuses["jwt_secret"] == "FAIL"
    assert statuses["credential_encryption_key"] == "FAIL"
    assert statuses["legacy_console_disabled"] == "FAIL"
    assert statuses["smart_runtime_dispatch"] == "FAIL"
    assert "database_url" in report.missing_required


def test_readiness_passes_required_env_and_warns_optional():
    report = ProductionReadiness(
        env={
            "DATABASE_URL": "postgresql://user:pass@host/db",
            "REDIS_URL": "redis://redis:6379/0",
            "AUTOREACH_JWT_SECRET": "x" * 40,
            "AUTOREACH_SESSION_SECRET": "y" * 40,
            "AUTOREACH_CREDENTIAL_ENCRYPTION_KEY": FERNET_KEY,
            "AUTOREACH_ENABLE_CONSOLE": "0",
            "AUTOREACH_RUNTIME_SMART_DISPATCH": "1",
            "GOOGLE_CLIENT_ID": "google-client",
            "GOOGLE_CLIENT_SECRET": "google-secret",
            "AUTOREACH_WORKER_QUEUES": "engine,maintenance,standard-agents",
        }
    ).evaluate()

    assert report.is_production_ready is True
    assert report.missing_required == []
    statuses = _status_by_key(report)
    assert statuses["standard_agent_queue"] == "PASS"
    assert statuses["smart_runtime_dispatch"] == "PASS"
    assert statuses["phoenix_endpoint"] == "WARN"
    assert statuses["calcom_webhook_secret"] == statuses["model_configuration"] == "WARN"


def test_readiness_does_not_expose_secret_values():
    secret = "super-secret-value-that-must-not-render"
    report = ProductionReadiness(
        env={
            "DATABASE_URL": "postgresql://user:pass@host/db",
            "REDIS_URL": "redis://redis:6379/0",
            "AUTOREACH_JWT_SECRET": secret,
            "AUTOREACH_SESSION_SECRET": secret,
            "AUTOREACH_CREDENTIAL_ENCRYPTION_KEY": FERNET_KEY,
            "AUTOREACH_ENABLE_CONSOLE": "0",
            "AUTOREACH_RUNTIME_SMART_DISPATCH": "1",
            "GEMINI_API_KEY": secret,
            "GOOGLE_CLIENT_ID": secret,
            "GOOGLE_CLIENT_SECRET": secret,
            "CALCOM_WEBHOOK_SECRET": secret,
        }
    ).evaluate()

    rendered = report.model_dump_json()
    assert secret not in rendered


def test_database_connectivity_check_passes_for_live_store(tmp_path):
    from engine import open_storage

    store, _events, _ledger = open_storage(f"sqlite:///{tmp_path / 'probe.db'}")

    check = database_connectivity_check(store)

    assert check.key == "database_connectivity"
    assert check.status == "PASS"
    assert "SELECT 1" in check.detail


def test_redis_connectivity_check_uses_ping_without_leaking_url(monkeypatch):
    import redis

    class FakeRedis:
        def ping(self):
            return True

        def close(self):
            return None

    secret_url = "redis://:super-secret-password@redis.example.com:6379/0"
    monkeypatch.setattr(redis.Redis, "from_url", lambda *_args, **_kwargs: FakeRedis())

    check = redis_connectivity_check({"REDIS_URL": secret_url})

    assert check.key == "redis_connectivity"
    assert check.status == "PASS"
    assert secret_url not in check.model_dump_json()


def test_readiness_can_include_required_runtime_failures():
    report = ProductionReadiness(
        env={
            "DATABASE_URL": "postgresql://user:pass@host/db",
            "REDIS_URL": "redis://redis:6379/0",
            "AUTOREACH_JWT_SECRET": "x" * 40,
            "AUTOREACH_SESSION_SECRET": "y" * 40,
            "AUTOREACH_CREDENTIAL_ENCRYPTION_KEY": FERNET_KEY,
            "AUTOREACH_ENABLE_CONSOLE": "0",
            "AUTOREACH_RUNTIME_SMART_DISPATCH": "1",
            "GEMINI_API_KEY": "gemini-secret",
            "GOOGLE_CLIENT_ID": "google-client",
            "GOOGLE_CLIENT_SECRET": "google-secret",
            "CALCOM_WEBHOOK_SECRET": "cal-secret",
            "AUTOREACH_WORKER_QUEUES": "engine,maintenance,standard-agents",
        }
    ).evaluate(extra_checks=[
        redis_connectivity_check({"REDIS_URL": ""}),
    ])

    assert report.is_production_ready is False
    assert "redis_connectivity" in report.missing_required


class _FakeCeleryControl:
    def __init__(self, active_queues, *, empty_replies: int = 0):
        self._active_queues = active_queues
        self._empty_replies = empty_replies
        self.inspect_calls = 0
        self.limits = []

    def inspect(self, timeout=1.0, limit=None):
        self.limits.append(limit)
        return self

    def active_queues(self):
        self.inspect_calls += 1
        if self.inspect_calls <= self._empty_replies:
            return {}
        return dict(list(self._active_queues.items())[:self.limits[-1]])


class _FakeCeleryApp:
    def __init__(self, active_queues, *, empty_replies: int = 0):
        self.control = _FakeCeleryControl(active_queues, empty_replies=empty_replies)


def test_celery_worker_queue_check_passes_for_required_queues():
    app = _FakeCeleryApp({
        "worker-1": [
            {"name": "engine"},
            {"name": "maintenance"},
            {"name": "standard-agents"},
        ],
    })
    check = celery_worker_queue_check({}, celery_app=app)

    assert check.key == "celery_worker_queues"
    assert check.status == "PASS"
    assert "standard-agents" in check.detail
    assert app.control.limits == [1]


def test_split_worker_queues_require_a_complete_fleet_response():
    app = _FakeCeleryApp({
        "worker-1": [{"name": "engine"}],
        "worker-2": [{"name": "maintenance"}, {"name": "standard-agents"}],
    })
    assert celery_worker_queue_check({}, celery_app=app).status == "PASS"
    assert app.control.limits == [1, None]


def test_queue_check_never_merges_stale_partial_responses(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_args: None)
    app = _FakeCeleryApp({})
    replies = iter([{"early": [{"name": "engine"}]},
                    {"later": [{"name": "maintenance"}, {"name": "standard-agents"}]}])
    monkeypatch.setattr(app.control, "active_queues", lambda: next(replies))
    check = celery_worker_queue_check({}, celery_app=app)
    assert check.status == "FAIL" and "engine" in check.detail
    assert app.control.limits == [1, None]


def test_queue_check_needs_a_real_reply_to_pass(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_args: None)
    app = _FakeCeleryApp({})
    check = celery_worker_queue_check({}, celery_app=app)
    assert check.status == "FAIL" and check.required
    assert "No Celery workers" in check.detail
    assert app.control.limits == [1, 1, None]


def test_celery_worker_queue_check_fails_when_queue_missing():
    check = celery_worker_queue_check(
        {"AUTOREACH_WORKER_QUEUES": "engine,maintenance,standard-agents"},
        celery_app=_FakeCeleryApp({
            "worker-1": [
                {"name": "engine"},
                {"name": "maintenance"},
            ],
        }),
    )

    assert check.status == "FAIL"
    assert "standard-agents" in check.detail


def test_celery_worker_queue_check_retries_empty_inspect_replies(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_args, **_kwargs: None)
    app = _FakeCeleryApp(
        {
            "worker-1": [
                {"name": "engine"},
                {"name": "maintenance"},
                {"name": "standard-agents"},
            ],
        },
        empty_replies=2,
    )

    check = celery_worker_queue_check(
        {"AUTOREACH_WORKER_QUEUES": "engine,maintenance,standard-agents"},
        celery_app=app,
    )

    assert check.status == "PASS"
    assert app.control.inspect_calls == 3
