"""Domain failures that map to 422 answers."""

from engine.domain import Gap


class DomainError(Exception):
    """Base for planning failures that are the input's or the data's fault, not ours."""


class NoFeasiblePlan(DomainError):
    def __init__(self, gaps: list[Gap]) -> None:
        super().__init__(f"{len(gaps)} gap(s) no safe leg can cross")
        self.gaps = gaps


class InsufficientStartFuel(DomainError):
    def __init__(self, option_index: int, mile: float, needed_miles: int) -> None:
        super().__init__(f"first station at mile {mile:.1f} needs {needed_miles} miles of fuel")
        self.option_index = option_index
        self.mile = mile
        self.needed_miles = needed_miles
