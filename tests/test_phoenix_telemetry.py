import json
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from threading import Thread
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

from engine.runtime.context import ExecutionResult, TenantContext
from engine.telemetry.provider import setup_phoenix_telemetry_from_env
from engine.telemetry.tracer import TracedWorkerContext


def test_telemetry_provider_can_initialize_from_env(monkeypatch):
    """Send one real OTLP payload to a disposable local receiver only."""
    seen = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", "none")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    with HTTPServer(("127.0.0.1", 0), Collector) as server:
        receiver = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        receiver.start()
        try:
            # Avoid replacing the process-wide provider used by unrelated tests.
            with patch("engine.telemetry.provider.trace.set_tracer_provider") as register:
                provider = setup_phoenix_telemetry_from_env({
                    "AUTOREACH_PHOENIX_ENDPOINT": f"http://127.0.0.1:{server.server_port}/v1/traces",
                    "AUTOREACH_SERVICE_NAME": "local-export-check",
                })
            assert isinstance(provider, TracerProvider)
            try:
                register.assert_called_once_with(provider)
                with provider.get_tracer("audit").start_as_current_span("local-operation"):
                    pass
                assert provider.force_flush(timeout_millis=5000)
            finally:
                provider.shutdown()
        finally:
            server.shutdown()
            receiver.join(timeout=2)

    assert [path for path, _ in seen] == ["/v1/traces"]
    batch = ExportTraceServiceRequest.FromString(seen[0][1]).resource_spans
    assert len(batch) == 1
    assert {a.key: a.value.string_value for a in batch[0].resource.attributes}["service.name"] == "local-export-check"
    assert [span.name for scope in batch[0].scope_spans for span in scope.spans] == ["local-operation"]


def test_telemetry_provider_can_disable_telemetry():
    """Test that telemetry can be explicitly disabled."""
    provider = setup_phoenix_telemetry_from_env(
        {"AUTOREACH_DISABLE_TELEMETRY": "true"}
    )

    assert provider is None


def test_telemetry_provider_fallback_to_console(monkeypatch):
    """Simulate a missing OTLP dependency and assert actual console output."""
    target = StringIO()
    monkeypatch.setattr("engine.telemetry.provider.ConsoleSpanExporter", partial(ConsoleSpanExporter, out=target))
    monkeypatch.setattr("engine.telemetry.provider.OTLP_AVAILABLE", False)
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    with patch("engine.telemetry.provider.trace.set_tracer_provider"):
        provider = setup_phoenix_telemetry_from_env({})
    assert isinstance(provider, TracerProvider)
    try:
        with provider.get_tracer("audit").start_as_current_span("local-fallback"):
            pass
        assert provider.force_flush(timeout_millis=5000)
    finally:
        provider.shutdown()
    assert json.loads(target.getvalue())["name"] == "local-fallback"


@pytest.mark.asyncio
async def test_traced_worker_emits_valid_span(monkeypatch):
    """Verifies the wrapper outputs completed spans to the configured processor."""
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    memory_exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory_exporter))

    base_worker = MagicMock()
    base_worker.execute_task = AsyncMock(
        return_value=ExecutionResult(
            success=True,
            output={"status": "drafted"},
            duration_ms=100.0,
        )
    )

    traced_worker = TracedWorkerContext(base_executor=base_worker)
    tenant = TenantContext(
        tenant_id="t-telemetry",
        campaign_id="c-1",
        variables={},
        encrypted_secrets={},
    )

    with patch("engine.telemetry.tracer.trace.get_tracer", return_value=provider.get_tracer("test")):
        await traced_worker.execute_task("draft_email", {"lead": "test@acme.com"}, tenant)

    spans = memory_exporter.get_finished_spans()
    assert len(spans) == 1

    span = spans[0]
    assert span.name == "draft_email"
    assert span.attributes["openinference.span.kind"] == "AGENT"
    assert span.attributes["tenant.id"] == "t-telemetry"
    assert json.loads(span.attributes["output.value"]) == {"status": "drafted"}
