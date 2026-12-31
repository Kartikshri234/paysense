from decimal import Decimal, InvalidOperation
from django import template

register = template.Library()


def _format_indian_digits(int_str: str) -> str:
    """Group digits using the Indian numbering system (e.g. 192000 -> 1,92,000)."""
    if len(int_str) <= 3:
        return int_str
    last_three = int_str[-3:]
    rest = int_str[:-3]
    groups = []
    while len(rest) > 2:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.insert(0, rest)
    return ",".join(groups) + "," + last_three


def _to_decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


@register.filter(name="inr")
def inr(value, decimals: int = 0) -> str:
    num = _to_decimal(value)
    if num is None:
        return "₹0"
    decimals = max(int(decimals or 0), 0)
    sign = "-" if num < 0 else ""
    quant = Decimal("1") if decimals == 0 else Decimal("1." + "0" * decimals)
    rounded = abs(num).quantize(quant)
    formatted = f"{rounded:.{decimals}f}"
    if "." in formatted:
        int_part, frac_part = formatted.split(".", 1)
        return f"{sign}₹{_format_indian_digits(int_part)}.{frac_part}"
    return f"{sign}₹{_format_indian_digits(formatted)}"


@register.filter(name="inr_signed")
def inr_signed(value, decimals: int = 0) -> str:
    num = _to_decimal(value)
    if num is None:
        return "₹0"
    base = inr(num, decimals)
    if num > 0:
        return f"+{base}"
    return base
