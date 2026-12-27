import logging
import os

logger = logging.getLogger(__name__)


def init_otel(service_name: str, config: dict):
    # Set standard OTEL env vars if present in config so SDK autoconfig can pick them up
    otel_config = config.get("otel_env_dict", {})
    if isinstance(otel_config, dict):
        for k, v in otel_config.items():
            if isinstance(v, str) and k not in os.environ:
                os.environ[k] = v

    # If no OTEL_EXPORTER_OTLP_ENDPOINT is set, do not initialize OpenTelemetry
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return

    if service_name == "limilink-discord":
        os.environ.setdefault("OTEL_PYTHON_EXCLUDED_URLS", ".*poll.*")

    # Temporary fix: fluent-bit drops Python OTLP logs, so we only export traces
    if "OTEL_LOGS_EXPORTER" not in os.environ:
        os.environ["OTEL_LOGS_EXPORTER"] = "none"

    try:
        from opentelemetry import trace
        from opentelemetry._logs import set_logger_provider
        from opentelemetry.exporter.otlp.proto.http._log_exporter import (
            OTLPLogExporter,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.logging import (
            LoggingInstrumentor,
        )
        from opentelemetry.sdk._logs import (
            LoggerProvider,
            LoggingHandler,
        )
        from opentelemetry.sdk._logs.export import (
            BatchLogRecordProcessor,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning("OpenTelemetry not installed. Skipping setup.")
        return

    resource = Resource.create({"service.name": service_name})

    # Trace Provider
    if os.environ.get("OTEL_TRACES_EXPORTER") != "none":

        class DiagnosticSpanProcessor(BatchSpanProcessor):
            def on_end(self, span):
                if span.kind is trace.SpanKind.SERVER:
                    attrs = span.attributes or {}
                    code = attrs.get(
                        "http.response.status_code", attrs.get("http.status_code")
                    )
                    failed = span.status.status_code is trace.StatusCode.ERROR or (
                        isinstance(code, int) and code >= 400
                    )
                    if not failed and span.end_time - span.start_time < 2_000_000_000:
                        return
                super().on_end(span)

        tracer_provider = TracerProvider(resource=resource)
        trace.set_tracer_provider(tracer_provider)
        span_exporter = OTLPSpanExporter()
        tracer_provider.add_span_processor(DiagnosticSpanProcessor(span_exporter))

    # Logger Provider
    if os.environ.get("OTEL_LOGS_EXPORTER") != "none":
        logger_provider = LoggerProvider(resource=resource)
        set_logger_provider(logger_provider)
        log_exporter = OTLPLogExporter()
        logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))

        # Add handler to root logger
        handler = LoggingHandler(level=logging.NOTSET, logger_provider=logger_provider)
        logging.getLogger().addHandler(handler)

        LoggingInstrumentor().instrument(
            set_logging_format=True, log_level=logging.INFO
        )
