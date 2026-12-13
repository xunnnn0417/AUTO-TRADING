"""Safe point-range calculations for repeated expected stop distances."""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import random


CENT = Decimal("0.01")
ONE = Decimal("1")


MAX_WIDEN = Decimal("2.5")
EXCLUDE_RADIUS = Decimal("0.15")

# The numbers above are GOLD points. An index passes its 點數倍數 (試算表
# 運算區 B46) as `scale`: −2.5 / ±0.15 / 減 1 grow with it. Gold: scale 1.


def _scale(scale) -> Decimal:
    try:
        value = Decimal(str(scale)) if scale is not None else ONE
    except Exception:
        return ONE
    return value if value.is_finite() and value > 0 else ONE


def rule_numbers(scale=None) -> tuple[Decimal, Decimal, Decimal]:
    """(減 N, 排除 ±N, 最遠 −N) in this product's points, for messages."""
    factor = _scale(scale)
    return tuple((value * factor).quantize(CENT).normalize()
                 for value in (ONE, EXCLUDE_RADIUS, MAX_WIDEN))


def _repeat_candidates(original, previous, scale=None):
    if original is None or previous is None:
        return []
    if not original.is_finite() or not previous.is_finite() or not original or not previous:
        return []
    if (original < 0) != (previous < 0):
        return []
    factor = _scale(scale)
    adjusted_previous = previous - ONE * factor
    if not adjusted_previous or (adjusted_previous < 0) != (previous < 0):
        return []
    low, high = sorted((original, adjusted_previous))
    # This cap belongs only to automatic suggestions, never manual values.
    low, high = max(low, original - MAX_WIDEN * factor), min(high, original)
    low_cent = int((low / CENT).to_integral_value(rounding=ROUND_CEILING))
    high_cent = int((high / CENT).to_integral_value(rounding=ROUND_FLOOR))
    if high_cent - low_cent < 1:
        return []
    return [Decimal(n) * CENT for n in range(low_cent, high_cent + 1)
            if abs(Decimal(n) * CENT - previous) > EXCLUDE_RADIUS * factor]


def random_repeat_adjustment_range(original, previous, *, scale=None):
    """Cent-aligned envelope after the 2.5 cap and inclusive ±0.15 exclusion."""
    choices = _repeat_candidates(original, previous, scale)
    return (choices[0], choices[-1]) if choices else None


def choose_repeat_adjustment(original, previous, *, rng=None, scale=None):
    """Uniform choice over valid cents, including both sides of the excluded band."""
    choices = _repeat_candidates(original, previous, scale)
    if not choices:
        return None
    return choices[(rng or random.SystemRandom()).randrange(len(choices))]


WIDEN = MAX_WIDEN


def widened_sl_range(original: Decimal | None, *, scale=None) -> tuple[Decimal, Decimal] | None:
    """The 預期止損 warning's suggestion range: from the original stop to
    2.5 points farther (e.g. -7.50 -> -10.00 ~ -7.50), cent-aligned."""
    if original is None or not original.is_finite() or original == 0:
        return None
    far = original - WIDEN * _scale(scale)  # 「原始 SL 再 -2.5」, same direction as the repeat rule
    if far == 0 or (far < 0) != (original < 0):
        return None
    low, high = sorted((original, far))
    low_cent = int((low / CENT).to_integral_value(rounding=ROUND_CEILING))
    high_cent = int((high / CENT).to_integral_value(rounding=ROUND_FLOOR))
    if high_cent - low_cent < 1:
        return None
    return Decimal(low_cent) * CENT, Decimal(high_cent) * CENT


def choose_widened_sl(original: Decimal | None, *, rng=None, scale=None) -> Decimal | None:
    """A uniform two-decimal value in widened_sl_range()."""
    bounds = widened_sl_range(original, scale=scale)
    if bounds is None:
        return None
    low_cent, high_cent = int(bounds[0] / CENT), int(bounds[1] / CENT)
    chooser = rng or random.SystemRandom()
    return Decimal(low_cent + chooser.randrange(high_cent - low_cent + 1)) * CENT
