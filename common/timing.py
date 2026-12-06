"""Stage timers reported in the response and the Server-Timing header."""

import time
from collections.abc import Iterator
from contextlib import contextmanager


class StageTimer:
    """Collects wall-clock milliseconds per named stage of one request."""

    def __init__(self) -> None:
        self.timings_ms: dict[str, float] = {}

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            self.timings_ms[name] = round(self.timings_ms.get(name, 0.0) + elapsed, 1)

    def server_timing_header(self) -> str:
        return ", ".join(f"{name};dur={ms}" for name, ms in self.timings_ms.items())
