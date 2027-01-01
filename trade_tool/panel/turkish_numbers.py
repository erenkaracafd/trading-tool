"""Numbers as they are typed and read in Turkish: ``100.000`` and ``47,50``."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, localcontext

# No amount of money is longer; a longer text would not fit the arithmetic.
_MOST_DIGITS = 15


def read_number(text: str) -> Decimal:
    """The number in *text*, or ``ValueError`` when it is not clearly one."""
    typed = "".join(text.split())
    if not re.fullmatch(r"[0-9]+([.,][0-9]+)*", typed):
        raise ValueError(f"not a number: {text!r}")

    signs = re.findall(r"[.,]", typed)
    decimal_sign = None
    if len(set(signs)) == 2:  # dots and commas: the one that comes last
        decimal_sign = signs[-1]
    elif len(signs) == 1:
        before, after = typed.split(signs[0])
        # A single dot before exactly three digits separates thousands: 64.123.
        if not (signs[0] == "." and len(after) == 3 and before.strip("0")):
            decimal_sign = signs[0]

    whole, fraction = typed, ""
    if decimal_sign is not None:
        if signs.count(decimal_sign) > 1:
            raise ValueError(f"two decimal signs: {text!r}")
        whole, fraction = typed.split(decimal_sign)
    groups = re.split(r"[.,]", whole)
    if len(groups) > 1 and not (
        re.fullmatch(r"[1-9][0-9]{0,2}", groups[0]) and all(len(g) == 3 for g in groups[1:])
    ):
        raise ValueError(f"thousands are groups of three digits: {text!r}")

    digits = "".join(groups)
    if len(digits) + len(fraction) > _MOST_DIGITS:
        raise ValueError(f"too long: {text!r}")
    return Decimal(f"{digits}.{fraction}" if fraction else digits)


def write_number(value: Decimal, decimals: int) -> str:
    """*value* with *decimals* places, rounded half up: ``1.234.567,90``."""
    with localcontext() as context:
        context.prec = 50
        rounded = value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    return f"{rounded:,f}".translate(str.maketrans(",.", ".,"))
