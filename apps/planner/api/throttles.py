"""Per-client throttle. Client identity honours exactly TRUSTED_PROXY_COUNT proxies."""

from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView


class PlanThrottle(SimpleRateThrottle):
    """Keyed on the client address only: there are no user accounts to key on."""

    scope = "plans"

    def get_cache_key(self, request: Request, view: APIView | None) -> str:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
