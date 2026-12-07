"""Signed, expiring map links that carry what is needed to recompute the plan.

The token holds the rounded endpoints and options, signed but not encrypted, which is
why access logs drop /maps/ paths. A cache miss recomputes rather than 404ing, so a
link keeps working after a restart for as long as it is valid.
"""

from typing import Any

from django.core import signing

SALT = "planner.map.v1"


def make_token(payload: dict[str, Any]) -> str:
    return signing.dumps(payload, salt=SALT, compress=True)


def read_token(token: str, max_age_seconds: int) -> dict[str, Any]:
    """Raises signing.SignatureExpired or signing.BadSignature."""
    payload: dict[str, Any] = signing.loads(token, salt=SALT, max_age=max_age_seconds)
    return payload
