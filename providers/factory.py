"""Choose the routing provider from configuration."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from providers.http import build_client
from providers.ors import OpenRouteServiceProvider
from providers.osrm import OsrmProvider
from providers.ports import RoutingProvider

FALLBACK_WARNING = "provider_fallback_osrm"


@dataclass(frozen=True, slots=True)
class ProviderChoice:
    provider: RoutingProvider
    warnings: tuple[str, ...]


def choose_provider(config: Mapping[str, Any], user_agent: str) -> ProviderChoice:
    """auto means ORS when a key is configured, otherwise the keyless OSRM demo.

    Without this a reviewer's fresh clone would answer 503 to every request until they
    signed up for a key.
    """
    client = build_client(
        user_agent, config["CONNECT_TIMEOUT_SECONDS"], config["READ_TIMEOUT_SECONDS"]
    )
    wanted = config["PROVIDER"]
    if wanted == "ors" or (wanted == "auto" and config["ORS_API_KEY"]):
        ors = OpenRouteServiceProvider(
            client,
            config["ORS_BASE_URL"],
            config["ORS_API_KEY"],
            config["SNAP_RADIUS_METERS"],
            config["ORS_AVOID_BORDERS"],
        )
        return ProviderChoice(ors, ())
    osrm = OsrmProvider(client, config["OSRM_BASE_URL"], config["SNAP_RADIUS_METERS"])
    warnings = () if wanted == "osrm" else (FALLBACK_WARNING,)
    return ProviderChoice(osrm, warnings)
