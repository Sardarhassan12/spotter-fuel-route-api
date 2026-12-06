"""Money and volume rounding. Decimal end to end: float round(2.675, 2) gives 2.67."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
MILLI = Decimal("0.001")


def to_cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def to_gallons(amount: Decimal) -> Decimal:
    return amount.quantize(MILLI, rounding=ROUND_HALF_UP)


def price_text(price: Decimal) -> str:
    """Prices are shown to three decimals, as US pumps display them."""
    return str(price.quantize(MILLI, rounding=ROUND_HALF_UP))
