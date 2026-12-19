"""Resource lifetime contracts and the public web interface used by ingress."""
from concurrent.futures import ThreadPoolExecutor
import importlib
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event

import engine
from cockpit import create_app


@pytest.fixture
def worker(monkeypatch):
    mod = importlib.import_module("engine.worker.celery_app")
    monkeypatch.setattr(mod, "_storage", None)
    monkeypatch.setattr(mod, "_telemetry_pid", None)
    yield mod
    mod._close_worker_storage()


def test_worker_reuses_engine_but_not_runtime_or_transaction(worker, monkeypatch):
    from engine.telemetry import provider

    starts = []
    opens = []

    def open_local(url):
        opens.append(url)
        return original("sqlite:///:memory:")

    original = engine.open_storage
    monkeypatch.setattr(provider, "setup_phoenix_telemetry_from_env", lambda: starts.append(1))
    monkeypatch.setattr(engine, "open_storage", open_local)
    monkeypatch.setenv("DATABASE_URL", "postgres:///fixture")
    with ThreadPoolExecutor(8) as executor:
        groups = list(executor.map(worker._worker_storage, ["postgres:///fixture"] * 64))
    assert len(opens) == len(starts) == 1
    assert all(group is groups[0] for group in groups)
    first, store, events, ledger = worker._build_runtime()
    second, *services = worker._build_runtime()
    assert first is not second
    assert services == [store, events, ledger]
    assert len(opens) == len(starts) == 1


def test_worker_replaces_pool_on_config_change_and_never_closes_parent_sockets(worker, monkeypatch):
    from engine.telemetry import provider

    closed, started = [], []
    pid = [10]
    monkeypatch.setattr(worker, "os", SimpleNamespace(getpid=lambda: pid[0]))
    monkeypatch.setattr(provider, "setup_phoenix_telemetry_from_env", lambda: started.append(pid[0]))

    def new_store(url):
        pool = SimpleNamespace(dispose=lambda *, close: closed.append((url, close)))
        return SimpleNamespace(_holder=SimpleNamespace(engine=pool)), None, None

    monkeypatch.setattr(engine, "open_storage", new_store)
    url, other = "postgresql:///primary", "postgresql+psycopg:///second"
    one = worker._worker_storage(url)
    assert worker._worker_storage(url) is one
    pid[0] += 1
    two = worker._worker_storage(url)
    assert two is not one and closed == [(url, False)]
    three = worker._worker_storage(other)
    assert three is not two and closed[-1] == (url, True)
    worker._close_worker_storage()
    worker._close_worker_storage()
    assert closed == [(url, False), (url, True), (other, True)]
    assert started == [10, 11]


def test_worker_can_retry_a_failed_initialization(worker, monkeypatch):
    monkeypatch.setenv("AUTOREACH_DISABLE_TELEMETRY", "1")
    original = engine.open_storage
    attempts = []

    def open_once_available(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise RuntimeError("temporarily unavailable")
        return original("sqlite:///:memory:")

    monkeypatch.setattr(engine, "open_storage", open_once_available)
    with pytest.raises(RuntimeError, match="temporarily"):
        worker._worker_storage("postgresql:///fixture")
    store = worker._worker_storage("postgresql:///fixture")
    assert store is worker._worker_storage("postgresql:///fixture")
    assert len(attempts) == 2
    assert worker._worker_storage("sqlite:///:memory:") is not worker._worker_storage("sqlite:///:memory:")


def test_failed_startup_releases_its_engine(monkeypatch):
    import engine.storage.sqlite as storage

    disposed = []
    db = storage.create_engine("sqlite:///:memory:")
    event.listen(db, "engine_disposed", lambda engine: disposed.append(engine))
    monkeypatch.setattr(storage, "create_engine", lambda *args, **kwargs: db)

    def fail(conn):
        raise RuntimeError("migration failed")

    monkeypatch.setattr(storage, "_migrate_add_columns", fail)
    with pytest.raises(RuntimeError, match="migration failed"):
        storage.open_storage("sqlite:///:memory:")
    assert disposed == [db]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOREACH_DISABLE_TELEMETRY", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(db_url=f"sqlite:///{tmp_path / 'site.db'}")
    with TestClient(app) as http:
        yield http
    app.state.store._holder.engine.dispose()


def test_readiness_fails_closed_without_restarting_web(client):
    assert client.get("/healthz/ready").json() == {"ok": True}
    assert client.get("/readyz").status_code == 503  # missing production configuration
    assert client.get("/readyz").json()["ok"] is False

    def unavailable(*args):
        raise RuntimeError("private connection details")

    db = client.app.state.store._holder.engine
    event.listen(db, "before_cursor_execute", unavailable)
    try:
        result = client.get("/healthz/ready")
        assert result.status_code == 503 and result.json() == {"ok": False}
        assert result.headers["cache-control"] == "no-store"
        assert client.get("/healthz").status_code == 200
        assert client.get("/app/agency.html").status_code == 200
    finally:
        event.remove(db, "before_cursor_execute", unavailable)
    assert client.get("/healthz/ready").status_code == 200


def test_revalidate_documents_and_cache_only_fingerprinted_static_assets(client):
    root = Path("cockpit/static/dashboard")
    for page in ("index.html", "handoff.html", "agency.html"):
        response = client.get("/app/" + page, headers={"Accept-Encoding": "gzip"})
        assert response.status_code == 200
        assert response.content == (root / page).read_bytes()
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["content-encoding"] == "gzip"
        assert "Accept-Encoding" in response.headers["vary"]
        again = client.get("/app/" + page, headers={"If-None-Match": "W/" + response.headers["etag"]})
        assert again.status_code == 304 and not again.content
        assert again.headers["etag"] == response.headers["etag"]
    for ext in ("js", "css"):
        asset, = (root / "assets").glob(f"index-*.{ext}")
        path = "/app/assets/" + asset.name
        doc = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert doc.content == asset.read_bytes()
        assert int(doc.headers["content-length"]) < asset.stat().st_size // 2
        assert "immutable" in doc.headers["cache-control"]
        raw = client.get(path, headers={"Accept-Encoding": "GZip;q=0, *;q=1", "If-None-Match": doc.headers["etag"]})
        assert "content-encoding" not in raw.headers
        assert raw.content == doc.content and raw.headers["etag"] != doc.headers["etag"]
        head = client.head(path)
        assert head.status_code == 200 and not head.content
        assert head.headers["content-length"] == doc.headers["content-length"]
        part = client.get(path, headers={"Range": "bytes=0-9"})
        assert part.status_code == 206 and part.content == doc.content[:10]
    assert client.get("/app/campaigns/sample/contacts").content == (root / "index.html").read_bytes()
    assert client.get("/app/assets/nonexistent.js").status_code == 404
    assert client.get("/app/nonexistent.html").status_code == 404
    assert "immutable" not in client.get("/healthz").headers.get("cache-control", "")


def test_web_maintenance_keeps_local_tools_online_and_defers_every_write(monkeypatch):
    # This alternate ASGI target must never open the production database.
    monkeypatch.setenv("DATABASE_URL", "disabled://during-upgrade")
    from cockpit.maintenance import app

    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"ok": True, "maintenance": True}
        for name in ("agency.html", "handoff.html"):
            result = client.get("/app/" + name)
            assert result.content == Path("cockpit/static/dashboard", name).read_bytes()
        for result in (client.get("/"), client.get("/app/"), client.get("/healthz/ready"),
                       client.get("/readyz"), client.post("/api/campaigns"), client.post("/webhooks")):
            assert result.status_code == 503
            assert result.headers["retry-after"] == "30"
            assert result.headers["cache-control"] == "no-store"
