import pytest

import otel_setup


def test_only_diagnostic_requests_reach_exporter(monkeypatch):
    trace_exporter = pytest.importorskip(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter"
    )
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exported = InMemorySpanExporter()
    providers = []
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", lambda: exported)
    monkeypatch.setattr(trace, "set_tracer_provider", providers.append)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
    monkeypatch.setenv("OTEL_LOGS_EXPORTER", "none")
    otel_setup.init_otel("limilink-server", {})
    [provider] = providers
    try:
        tracer = provider.get_tracer("test")
        for name, code, duration in [
            ("poll", 200, 1_999_999_999),
            ("slow", 200, 2_000_000_000),
            ("missing", 404, 1),
        ]:
            span = tracer.start_span(name, kind=trace.SpanKind.SERVER, start_time=1)
            span.set_attribute("http.response.status_code", code)
            span.end(end_time=1 + duration)
        with tracer.start_as_current_span(
            "failure", kind=trace.SpanKind.SERVER
        ) as span:
            span.set_status(trace.StatusCode.ERROR)
        provider.force_flush()
        assert [s.name for s in exported.get_finished_spans()] == [
            "slow",
            "missing",
            "failure",
        ]
    finally:
        provider.shutdown()
