"""JSON parsing that refuses what Python's json module accepts by default."""

import json
from collections.abc import Mapping
from typing import Any

from django.conf import settings
from rest_framework.parsers import BaseParser

from apps.planner import errors


def _reject_constant(name: str) -> None:
    # json.loads turns NaN and Infinity into floats; JSON itself has no such values.
    raise ValueError(name)


class StrictJSONParser(BaseParser):
    """UTF-8 JSON with a hard size cap, no NaN or Infinity, and an object at the top."""

    media_type = "application/json"

    def parse(
        self,
        stream: Any,
        media_type: str | None = None,
        parser_context: Mapping[str, Any] | None = None,
    ) -> Any:
        limit = settings.DATA_UPLOAD_MAX_MEMORY_SIZE
        # Read one byte past the limit so a missing or false Content-Length cannot slip by.
        raw = stream.read(limit + 1) if stream is not None else b""
        if len(raw) > limit:
            raise errors.BodyTooLarge(f"Request bodies are limited to {limit // 1024} KB.")
        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeDecodeError, ValueError) as exc:
            raise errors.InvalidJson(
                "The body must be UTF-8 JSON without NaN or Infinity."
            ) from exc
        if not isinstance(data, dict):
            raise errors.InvalidJson("The body must be a JSON object.")
        return data
