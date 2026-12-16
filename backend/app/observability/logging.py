"""Structured JSON logging (structlog) with request-scoped context.

Every log line is a single JSON object, so it can be shipped to Splunk as-is,
either through a forwarder reading stdout or through the optional HEC handler.
"""

from __future__ import annotations

import logging
import sys

import structlog

from app.config import Settings

_configured = False


def configure_logging(settings: Settings) -> None:
    global _configured
    if _configured:
        return

    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    structlog.configure(
        processors=[*shared_processors, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
    )

    root = logging.getLogger()
    root.handlers.clear()
    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(formatter)
    root.addHandler(stdout)
    root.setLevel(settings.log_level.upper())

    if settings.splunk_hec_url and settings.splunk_hec_token:
        from app.observability.splunk import SplunkHECHandler

        hec = SplunkHECHandler(
            url=settings.splunk_hec_url,
            token=settings.splunk_hec_token,
            index=settings.splunk_index,
            source=settings.app_name,
            verify_tls=settings.splunk_verify_tls,
        )
        hec.setFormatter(formatter)
        root.addHandler(hec)

    # Keep third-party noise down; our own events carry what matters.
    for noisy in ("httpx", "httpcore", "google_genai", "google_adk", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").handlers.clear()
    logging.getLogger("uvicorn.access").propagate = False

    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
