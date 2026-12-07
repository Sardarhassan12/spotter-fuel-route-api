"""Provider failures, already translated into what they mean for our caller."""


class ProviderError(Exception):
    """Base class. Messages are for logs only and never reach API clients."""


class RoutingUnavailable(ProviderError):
    """Timeout, connection failure, provider 5xx or its own rate limit."""

    def __init__(self, message: str, retry_after_seconds: int = 30) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class RoutingMisconfigured(ProviderError):
    """Our key was refused (401/403): an operator problem, not the client's."""


class RoutingBadResponse(ProviderError):
    """The provider answered, but not in the shape we validated against."""


class NoRoadNearLocation(ProviderError):
    """No routable road within the snap radius of start or finish."""


class NoRoute(ProviderError):
    """Both points are on roads, but no road connects them."""


class RouteTooLong(ProviderError):
    """The route exceeds the provider's distance limit."""
