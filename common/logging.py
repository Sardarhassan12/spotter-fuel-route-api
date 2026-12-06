"""One JSON object per log line.

Messages and extra fields are JSON-encoded, so newlines or terminal escapes in any
value cannot forge a second log line.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from common.request_context import current_request_id

# Attributes every LogRecord carries; anything else was passed through `extra=`.
_RESERVED = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class RequestIdFilter(logging.Filter):
    """Stamps the id of the request being served onto every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = current_request_id()
        return True


class OmitMapPathsFilter(logging.Filter):
    """Drops access-log lines for /maps/ URLs: their signed tokens carry coordinates."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/maps/" not in str(record.getMessage())


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update({key: value for key, value in vars(record).items() if key not in _RESERVED})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=True)
