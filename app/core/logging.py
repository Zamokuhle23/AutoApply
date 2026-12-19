from __future__ import annotations

import logging
import sys

from app.core.config import get_settings

_CONFIGURED = False


class RedactFilter(logging.Filter):
    """Last line of defence: never print obvious secret-shaped strings."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            return True
        lowered = message.lower()
        for marker in ("authorization:", "bearer ", "api_key=", "sk-", "x-api-key"):
            if marker in lowered:
                record.msg = "[redacted log line containing credential material]"
                record.args = ()
                break
        return True


def configure_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    settings = get_settings()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s")
    )
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level.upper())
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)
