"""OpenTelemetry spans. Off until trace_to_file is called, so tests stay quiet."""

from pathlib import Path

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

tracer = trace.get_tracer("payables")


def trace_to_file(path: Path) -> None:
    """Write one JSON object per span. Swap the exporter to send spans to a real backend."""
    exporter = ConsoleSpanExporter(
        out=path.open("a", encoding="utf-8"),
        formatter=lambda span: span.to_json(indent=None) + "\n",
    )
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
