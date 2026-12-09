"""Convert quoted odds to implied probabilities and remove the bookmaker margin."""
from fractions import Fraction


def american_to_prob(odds):
    """+150 -> 0.4, -200 -> 0.6667. Raises on 0 or |odds| < 100."""
    o = float(odds)
    if abs(o) < 100:
        raise ValueError(f"American odds must be <= -100 or >= +100, got {odds}")
    return 100.0 / (o + 100.0) if o > 0 else -o / (-o + 100.0)


def decimal_to_prob(odds):
    """2.50 -> 0.4. Decimal odds include the stake, so must be > 1."""
    d = float(odds)
    if d <= 1.0:
        raise ValueError(f"decimal odds must be > 1, got {odds}")
    return 1.0 / d


def fractional_to_prob(odds):
    """'5/2' -> 2/7 (0.2857). Also accepts 'evens'."""
    s = str(odds).strip().lower()
    if s in ("evens", "evs", "even"):
        return 0.5
    f = Fraction(s)
    if f <= 0:
        raise ValueError(f"fractional odds must be positive, got {odds}")
    return float(1 / (f + 1))


def to_prob(odds, style):
    style = style.lower()
    if style in ("american", "us", "moneyline"):
        return american_to_prob(odds)
    if style in ("decimal", "eu"):
        return decimal_to_prob(odds)
    if style in ("fractional", "uk"):
        return fractional_to_prob(odds)
    if style in ("prob", "probability", "price"):
        p = float(odds)
        if not 0.0 <= p <= 1.0:
            raise ValueError(f"probability/price must be in [0,1], got {odds}")
        return p
    raise ValueError(f"unknown odds style: {style}")


def overround(probs):
    """Sum of implied probabilities minus 1 (the book's margin). 0 for a fair book."""
    return sum(probs) - 1.0


def remove_vig(probs, method="proportional"):
    """Return fair probabilities summing to 1 from a full set of outcomes in one market.

    proportional: divide each by the total (simple, standard).
    power: find k with sum(p_i ** k) == 1; shrinks longshots more than favourites,
           which tends to fit favourite-longshot pricing better.
    """
    probs = [float(p) for p in probs]
    if len(probs) < 2:
        raise ValueError("need every outcome of the market (at least 2) to remove the margin")
    if any(p <= 0 or p >= 1 for p in probs):
        raise ValueError("implied probabilities must be strictly between 0 and 1")
    total = sum(probs)
    if method == "proportional":
        return [p / total for p in probs]
    if method == "power":
        lo, hi = 0.01, 100.0
        for _ in range(200):
            k = (lo + hi) / 2
            s = sum(p ** k for p in probs)
            if s > 1:
                lo = k
            else:
                hi = k
        k = (lo + hi) / 2
        fair = [p ** k for p in probs]
        t = sum(fair)
        return [p / t for p in fair]
    raise ValueError(f"unknown method: {method}")
