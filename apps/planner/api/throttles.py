"""Per-client throttle. Client identity honours exactly TRUSTED_PROXY_COUNT proxies."""

from rest_framework.throttling import SimpleRateThrottle


class PlanThrottle(SimpleRateThrottle):
    scope = "plans"

    def get_cache_key(self, request, view):  # type: ignore[no-untyped-def]
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
