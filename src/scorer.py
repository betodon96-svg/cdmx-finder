"""
Intelligent multi-criteria scoring model.

Design philosophy:
  - Walk weight is ADAPTIVE: when all other criteria score high, the penalty for
    a long commute collapses — modeling the user's stated "I'd get a car if
    everything else is excellent" rule. This is not a soft preference; it is
    built into the weight calculation explicitly.
  - Safety uses a MULTIPLICATIVE penalty, not an additive component. An unsafe
    neighborhood tanks the total score regardless of everything else.
  - Price is scored on an ASYMMETRIC curve (overpriced hurts more than cheap)
    and is calibrated to room count + furnishing status, not a flat 40k target.
  - Furnished quality is penalized CONDITIONALLY: unfurnished at the right price
    is fine; unfurnished at full furnished-market price is a double failure.
  - A "double-miss" (far from office AND overpriced) triggers an extra multiplier
    because neither factor compensates for the other.
  - Claude adds a style/coolness score (0-1) and can shift the final number ±15%.
"""

from __future__ import annotations
from src.models import Listing, FurnishedStatus


# ── Individual criterion scorers ──────────────────────────────────────────────

def walk_score(minutes: float | None) -> float:
    """
    Exponential decay with a floor in car territory.
    The floor exists because beyond ~60 min the incremental pain of each
    extra minute matters less — you've already accepted the car lifestyle.
    """
    if minutes is None:
        return 0.42  # Unknown: moderate uncertainty penalty

    if minutes <= 10:
        return 1.00
    elif minutes <= 15:
        # Ideal zone upper edge — small penalty
        return 1.00 - (minutes - 10) * 0.012        # 1.00 → 0.94
    elif minutes <= 25:
        # Noticeable daily friction
        return 0.94 - (minutes - 15) * 0.028        # 0.94 → 0.66
    elif minutes <= 40:
        # Serious commute — considering transport alternatives
        return 0.66 - (minutes - 25) * 0.022        # 0.66 → 0.33
    elif minutes <= 60:
        # Car/Metrobús territory
        return 0.33 - (minutes - 40) * 0.008        # 0.33 → 0.17
    else:
        # Beyond 60 min: floor — doesn't get much worse because the user
        # would already have made the car decision
        return max(0.12, 0.17 - (minutes - 60) * 0.002)


def price_score(price: float, bedrooms: int, furnished: FurnishedStatus) -> float:
    """
    Asymmetric price curve relative to a room-and-furnishing-adjusted target.

    Target baseline: 40,000 MXN for a 3BR furnished apartment.
    Below target → good deal (gently rewarded).
    Above target → penalized with increasing steepness.

    The furnishing adjustment reflects that unfurnished should cost less;
    if it doesn't, we penalize both the price score AND the furnished score.
    """
    room_factor = {1: 0.55, 2: 0.78, 3: 1.00, 4: 1.22, 5: 1.42}
    furnished_factor = {
        FurnishedStatus.FURNISHED:      1.00,
        FurnishedStatus.SEMI_FURNISHED: 0.90,
        FurnishedStatus.UNFURNISHED:    0.80,
        FurnishedStatus.UNKNOWN:        0.92,
    }

    rf = room_factor.get(min(bedrooms, 5), 1.42)
    ff = furnished_factor[furnished]
    target = 40_000 * rf * ff
    ratio = price / target

    if ratio <= 0.78:
        return 1.00                                          # Great deal
    elif ratio <= 0.92:
        return 1.00 - (ratio - 0.78) * 0.14                 # 1.00 → 0.98
    elif ratio <= 1.00:
        return 0.98 - (ratio - 0.92) * 0.38                 # 0.98 → 0.95
    elif ratio <= 1.12:
        return 0.95 - (ratio - 1.00) * 0.83                 # 0.95 → 0.85
    elif ratio <= 1.25:
        return 0.85 - (ratio - 1.12) * 1.54                 # 0.85 → 0.65
    elif ratio <= 1.45:
        return 0.65 - (ratio - 1.25) * 1.50                 # 0.65 → 0.35
    elif ratio <= 1.70:
        return 0.35 - (ratio - 1.45) * 1.00                 # 0.35 → 0.10
    else:
        return max(0.04, 0.10 - (ratio - 1.70) * 0.20)


def bedroom_score(bedrooms: int) -> float:
    """Hard minimum at 2. 3BR is the ideal. 4+ is a bonus."""
    if bedrooms < 2:
        return 0.00   # Should be filtered before reaching here
    elif bedrooms == 2:
        return 0.65
    elif bedrooms == 3:
        return 0.95
    else:
        return 1.00


def furnished_score(furnished: FurnishedStatus, price_ratio_to_target: float = 1.0) -> float:
    """
    Furnished is preferred. The penalty for unfurnished is harsher when
    the price isn't reflecting the lack of furniture (price_ratio_to_target ≥ 1).
    """
    base = {
        FurnishedStatus.FURNISHED:      1.00,
        FurnishedStatus.SEMI_FURNISHED: 0.72,
        FurnishedStatus.UNFURNISHED:    0.42,
        FurnishedStatus.UNKNOWN:        0.60,
    }[furnished]

    # If unfurnished but priced like furnished, extra penalty
    if furnished == FurnishedStatus.UNFURNISHED and price_ratio_to_target >= 0.95:
        base *= 0.85

    return base


# ── Composite score ───────────────────────────────────────────────────────────

def compute_composite_score(
    listing: Listing,
    neighborhood_data: dict,
) -> tuple[float, dict, dict]:
    """
    Returns (score_0_to_100, raw_scores_dict, effective_weights_dict).

    The walk weight is adaptive: it shrinks as the aggregate quality of all
    other criteria rises, bottoming out at ~45% of its base value when every
    other criterion is near-perfect. The freed weight is redistributed to
    neighborhood and price, which the user listed as criteria 2 and 3.

    A style placeholder (0.50) is used here; Claude replaces it in evaluator.py.
    """
    room_factor = {1: 0.55, 2: 0.78, 3: 1.00, 4: 1.22, 5: 1.42}
    ff_map = {
        FurnishedStatus.FURNISHED:      1.00,
        FurnishedStatus.SEMI_FURNISHED: 0.90,
        FurnishedStatus.UNFURNISHED:    0.80,
        FurnishedStatus.UNKNOWN:        0.92,
    }
    rf = room_factor.get(min(listing.bedrooms, 5), 1.42)
    ff = ff_map[listing.furnished]
    price_target = 40_000 * rf * ff
    price_ratio = listing.price / price_target

    ws  = walk_score(listing.walk_minutes)
    ps  = price_score(listing.price, listing.bedrooms, listing.furnished)
    bs  = bedroom_score(listing.bedrooms)
    fs  = furnished_score(listing.furnished, price_ratio)
    ns  = neighborhood_data.get("composite", 0.60)
    sty = 0.50  # Placeholder; Claude fills this in

    raw_scores = {
        "walk":      ws,
        "price":     ps,
        "bedrooms":  bs,
        "furnished": fs,
        "neighborhood": ns,
        "style":     sty,
    }

    # ── Base weights (sum to 1.0) ────────────────────────────────────────────
    base_w = {
        "walk":         0.30,
        "neighborhood": 0.25,
        "price":        0.20,
        "bedrooms":     0.12,
        "furnished":    0.08,
        "style":        0.05,
    }

    # ── Adaptive walk weight ─────────────────────────────────────────────────
    # "Other quality" = weighted quality of everything except walk & style
    other_q = (
        ps  * 0.38 +
        ns  * 0.32 +
        bs  * 0.20 +
        fs  * 0.10
    )

    # Walk weight starts shrinking when other_q > 0.76, halves by other_q ≈ 0.96
    if other_q > 0.76:
        excess    = other_q - 0.76                          # 0 … 0.24
        reduction = min(0.55, excess * 2.29)                # 0 … 0.55
        eff_walk  = base_w["walk"] * (1 - reduction)
        freed     = base_w["walk"] - eff_walk
        # Redistribute proportionally to neighborhood > price > bedrooms > furnished
        redist_shares = {"neighborhood": 0.45, "price": 0.32, "bedrooms": 0.14, "furnished": 0.09}
        weights = {
            "walk":         eff_walk,
            "style":        base_w["style"],
            **{k: base_w[k] + freed * redist_shares[k] for k in redist_shares},
        }
    else:
        weights = dict(base_w)

    # ── Weighted composite ───────────────────────────────────────────────────
    composite = sum(raw_scores[k] * weights[k] for k in weights)

    # ── Multiplicative penalties ─────────────────────────────────────────────
    penalty = 1.0

    # Safety — cannot be compensated by any other virtue
    safety = neighborhood_data.get("safety", 0.70)
    if safety < 0.35:
        penalty *= 0.38
    elif safety < 0.50:
        penalty *= 0.62
    elif safety < 0.60:
        penalty *= 0.80
    elif safety < 0.68:
        penalty *= 0.91

    # Double-miss: far from office AND significantly overpriced
    if ws < 0.33 and ps < 0.35:
        penalty *= 0.82

    # Hard bedroom floor
    if listing.bedrooms < 2:
        penalty = 0.0

    final = composite * penalty * 100.0
    eff_weights_clean = {k: round(v, 4) for k, v in weights.items()}

    return round(final, 2), raw_scores, eff_weights_clean
