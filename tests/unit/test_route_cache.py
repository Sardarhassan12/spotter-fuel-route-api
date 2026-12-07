import pytest
from django.core.cache import cache

from apps.planner import errors
from apps.planner.route_cache import consume_budget

CONFIG = {"BUDGET_PER_MINUTE": 3, "BUDGET_PER_DAY": 100}
MINUTE_START = 1_800_000_000.0 - (1_800_000_000.0 % 60)


@pytest.fixture(autouse=True)
def _clear():
    cache.clear()


def test_minute_budget_rejects_the_call_over_the_limit():
    for _ in range(3):
        consume_budget(CONFIG, now=MINUTE_START + 1)
    with pytest.raises(errors.UpstreamBudgetExhausted) as caught:
        consume_budget(CONFIG, now=MINUTE_START + 2)
    assert int(caught.value.headers["Retry-After"]) == 58


def test_previous_minute_still_counts_early_in_the_next():
    # A fixed window would allow 3 more at second 61; the sliding estimate does not.
    for _ in range(3):
        consume_budget(CONFIG, now=MINUTE_START + 59)
    with pytest.raises(errors.UpstreamBudgetExhausted):
        consume_budget(CONFIG, now=MINUTE_START + 61)
    consume_budget(CONFIG, now=MINUTE_START + 60 + 45)


def test_rejected_calls_are_not_counted():
    for _ in range(3):
        consume_budget(CONFIG, now=MINUTE_START + 1)
    for _ in range(5):
        with pytest.raises(errors.UpstreamBudgetExhausted):
            consume_budget(CONFIG, now=MINUTE_START + 2)
    assert cache.get(f"budget:m:{int(MINUTE_START // 60)}") == 3


def test_day_budget():
    config = {"BUDGET_PER_MINUTE": 100, "BUDGET_PER_DAY": 2}
    consume_budget(config, now=MINUTE_START)
    consume_budget(config, now=MINUTE_START + 120)
    with pytest.raises(errors.UpstreamBudgetExhausted):
        consume_budget(config, now=MINUTE_START + 240)
