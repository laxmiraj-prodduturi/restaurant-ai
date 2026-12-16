"""AI observability: OpenTelemetry traces of agents, LLM calls and tools, exported to Arize.

Enabled only when ARIZE_SPACE_ID and ARIZE_API_KEY are set and the optional
`observability` extra is installed (`uv sync --extra observability`).
"""

from __future__ import annotations

from app.config import Settings
from app.observability.logging import get_logger

log = get_logger(__name__)
_instrumented = False


def configure_tracing(settings: Settings) -> bool:
    global _instrumented
    if _instrumented:
        return True
    if not (settings.arize_space_id and settings.arize_api_key):
        log.info("tracing.disabled", reason="ARIZE_SPACE_ID/ARIZE_API_KEY not set")
        return False
    try:
        from arize.otel import register
        from openinference.instrumentation.google_adk import GoogleADKInstrumentor
    except ImportError:
        log.warning("tracing.disabled", reason="install the 'observability' extra")
        return False

    tracer_provider = register(
        space_id=settings.arize_space_id,
        api_key=settings.arize_api_key,
        project_name=settings.arize_project_name,
        verbose=False,
    )
    GoogleADKInstrumentor().instrument(tracer_provider=tracer_provider)
    _instrumented = True
    log.info("tracing.enabled", exporter="arize", project=settings.arize_project_name)
    return True
