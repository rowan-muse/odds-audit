"""Convert quoted odds to implied probabilities and remove the bookmaker margin."""
import math
from fractions import Fraction


def _finite(x, what):
    x = float(x)
    if not math.isfinite(x):
        raise ValueError(f"{what} must be a finite number, got {x}")
    return x


def american_to_prob(odds):
    """+150 -> 0.4, -200 -> 0.6667. Raises on 0 or |odds| < 100."""
    o = _finite(odds, "American odds")
    if abs(o) < 100:
        raise ValueError(f"American odds must be <= -100 or >= +100, got {odds}")
    return 100.0 / (o + 100.0) if o > 0 else -o / (-o + 100.0)


def decimal_to_prob(odds):
    """2.50 -> 0.4. Decimal odds include the stake, so must be > 1."""
    d = _finite(odds, "decimal odds")
    if d <= 1.0:
        raise ValueError(f"decimal odds must be > 1, got {odds}")
    return 1.0 / d


def fractional_to_prob(odds):
    """'5/2' -> 2/7 (0.2857). Also accepts 'evens'."""
    s = str(odds).strip().lower()
    if s in ("evens", "evs", "even"):
        return 0.5
    try:
        f = Fraction(s)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"fractional odds must look like '5/2', got {odds!r}") from None
    if f <= 0:
        raise ValueError(f"fractional odds must be positive, got {odds}")
    p = float(1 / (f + 1))
    if p == 0.0:
        raise ValueError(f"fractional odds {odds} are too long to give a usable probability")
    return p


def to_prob(odds, style):
    style = style.lower()
    if style in ("american", "us", "moneyline"):
        return american_to_prob(odds)
    if style in ("decimal", "eu"):
        return decimal_to_prob(odds)
    if style in ("fractional", "uk"):
        return fractional_to_prob(odds)
    if style in ("prob", "probability", "price"):
        p = _finite(odds, "probability/price")
        if not 0.0 <= p <= 1.0:
            raise ValueError(f"probability/price must be in [0,1], got {odds}")
        return p
    raise ValueError(f"unknown odds style: {style}")


def overround(probs):
    """Overround: sum of implied probabilities minus 1; 0 for a fair book. (Not the same as
    the margin on turnover, which is 1 - 1/sum.)"""
    probs = [_finite(p, "implied probability") for p in probs]
    if len(probs) < 2:
        raise ValueError("need every outcome of the market (at least 2)")
    return sum(probs) - 1.0


def remove_vig(probs, method="proportional"):
    """Return fair probabilities summing to 1 from a full set of outcomes in one market.

    proportional: divide each by the total (simple, standard).
    power: find k with sum(p_i ** k) == 1; for an overround book (sum > 1) this shrinks
           longshots more than favourites, which tends to fit favourite-longshot pricing.
    Inputs must be the market's complete outcome set: the code cannot tell a partial set.
    """
    probs = [float(p) for p in probs]
    if len(probs) < 2:
        raise ValueError("need every outcome of the market (at least 2) to remove the margin")
    if any(not math.isfinite(p) or p <= 0 or p >= 1 for p in probs):
        raise ValueError("implied probabilities must be strictly between 0 and 1")
    total = sum(probs)
    if method == "proportional":
        return [p / total for p in probs]
    if method == "power":
        # sum(p ** k) falls as k rises; bisect on log k over a wide bracket, then check
        # the root was actually reached (a clamped k would still normalise to 1 and hide it)
        f = lambda lk: sum(p ** math.exp(lk) for p in probs) - 1.0  # noqa: E731
        lo, hi = -20.0, 20.0
        if not (f(lo) > 0 > f(hi)):
            raise ValueError("power de-vig has no solution in range for these probabilities")
        for _ in range(200):
            mid = (lo + hi) / 2
            if f(mid) > 0:
                lo = mid
            else:
                hi = mid
        k = math.exp((lo + hi) / 2)
        if abs(sum(p ** k for p in probs) - 1.0) > 1e-9:
            raise ValueError("power de-vig did not converge")
        fair = [p ** k for p in probs]
        t = sum(fair)
        return [p / t for p in fair]
    raise ValueError(f"unknown method: {method}")
