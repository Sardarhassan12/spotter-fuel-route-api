"""Optional API keys: open demo mode when API_KEYS is empty, required otherwise."""

import hmac
from typing import TYPE_CHECKING

from django.conf import settings
from rest_framework.exceptions import NotAuthenticated
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

if TYPE_CHECKING:
    # rest_framework.views imports DEFAULT_PERMISSION_CLASSES, so a runtime import cycles.
    from rest_framework.views import APIView


class OptionalApiKey(BasePermission):
    def has_permission(self, request: Request, view: "APIView") -> bool:
        keys: list[str] = settings.PLANNER["API_KEYS"]
        if not keys:
            return True
        sent = request.headers.get("X-API-Key", "")
        # Compare against every key so timing does not reveal which one nearly matched.
        matched = False
        for key in keys:
            matched |= hmac.compare_digest(sent.encode(), key.encode())
        if not matched:
            raise NotAuthenticated("A valid X-API-Key header is required.")
        return True
