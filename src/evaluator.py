"""
Claude-powered holistic evaluation.

The math in scorer.py handles objective, measurable criteria. Claude's job is:
  1. Read the listing description and amenities as a human would
  2. Score style/coolness (0-1) — architecture, finishes, building character
  3. Catch signals the math misses: noisy street, stunning views, ugly building,
     awkward floor plan, rooftop terrace, art deco details, etc.
  4. Apply a final holistic adjustment (±15 points) to the objective composite
  5. Assign a category archetype and write a punchy 2-sentence verdict

Claude does NOT re-do the math. It receives the computed scores and adjusts.
"""

from __future__ import annotations
import json
import anthropic
from src.models import Listing

OFFICE_ADDRESS = "Pedregal 24, Lomas de Virreyes, Miguel Hidalgo, CDMX"

_SYSTEM = """\
You are a sharp, experienced real estate advisor who knows Mexico City deeply.
You are helping someone find a rental apartment for their January 2027 move.

THEIR SITUATION:
- Office: Pedregal 24, Lomas de Virreyes (upscale residential area, west side of the city)
- Budget: ~40,000 MXN/month for a 3BR furnished apartment; the target shifts up/down with \
room count and furnishing
- Priority order: (1) walking to office, (2) neighborhood/lifestyle, (3) price, \
(4) bedrooms, (5) furnished, (6) style
- KEY RULE: if all non-commute criteria are excellent, they will just get a car — so don't \
doom a listing purely because it's 40 min away if everything else is outstanding
- Non-negotiables: ≥2 bedrooms, safe neighborhood (no amount of other quality compensates)
- Preferred lifestyle: Polanco and Roma Norte are the reference points — parks, \
good restaurants, character, international vibe
- Furnished is preferred but willingness to go unfurnished rises if price reflects it

YOUR JOB:
You receive the listing text + objective numeric scores (0-100 scale per criterion).
Read the description and amenities as a discerning human would.
Identify things the scores can't see: building style, noise exposure, light, views, \
awkward layout, lack of natural light, rooftop, garden, interesting architecture, \
building quality signals, etc.

Respond ONLY with a JSON object — no markdown, no explanation outside the JSON.

JSON schema:
{
  "style_score": <integer 0-100, aesthetic quality and coolness of the specific unit/building>,
  "adjustment": <integer -15 to +15, how much to shift the objective composite score>,
  "adjustment_reason": "<one sentence: why you are shifting up or down>",
  "final_score": <integer 0-100: objective_composite + adjustment, clamped 0-100>,
  "verdict": "<2 punchy sentences — be specific, be honest, name the real trade-off>",
  "category": "<one of: best_commute | best_value | lifestyle_gem | car_worthy | hidden_gem | overpriced | skip>",
  "tags": ["<tag>", ...],
  "trade_offs": "<single honest sentence about the main trade-off the person will feel day-to-day>",
  "red_flags": ["<flag>", ...],
  "green_flags": ["<flag>", ...]
}

Category definitions:
  best_commute  — walking distance is outstanding; commute is the main reason to pick this
  best_value    — exceptional price-to-quality ratio; clearly underpriced for what it offers
  lifestyle_gem — the neighborhood experience is the main draw; commute requires a car or Metrobús
  car_worthy    — not walkable but everything else is so good a car is an obvious trade-off
  hidden_gem    — undervalued, off the obvious radar, genuinely interesting find
  overpriced    — not worth the ask; price significantly exceeds what the unit/area justifies
  skip          — significant deal-breakers; not recommended regardless of other criteria

Tags should be short and useful: e.g. "rooftop terrace", "Parque Lincoln walking distance",
"no natural light risk", "art deco building", "gym + pool", "noisy avenue", "views", etc.
"""


def evaluate_listing(
    listing: Listing,
    objective_composite: float,
    score_breakdown: dict,
    effective_weights: dict,
    neighborhood_data: dict,
    client: anthropic.Anthropic,
) -> dict:
    walk_str = f"{listing.walk_minutes:.0f} min walk" if listing.walk_minutes else "unknown (no coordinates)"

    prompt = f"""LISTING TO EVALUATE:

Title: {listing.title}
URL: {listing.url}
Price: ${listing.price:,.0f} MXN/month
Bedrooms: {listing.bedrooms} | Bathrooms: {listing.bathrooms or "unknown"} | \
Area: {listing.area_m2 or "unknown"} m²
Address: {listing.address}
Colonia: {listing.colonia} ({listing.delegacion})
Furnished: {listing.furnished.value}
Amenities: {", ".join(listing.amenities) if listing.amenities else "none listed"}

Description:
{listing.description[:2000] if listing.description else "(no description available)"}

---
OBJECTIVE SCORES (computed by scoring model):

  Walk to office:   {score_breakdown.get("walk", 0)*100:.0f}/100  ({walk_str}) \
[weight in this listing: {effective_weights.get("walk", 0)*100:.0f}%]
  Neighborhood:     {score_breakdown.get("neighborhood", 0)*100:.0f}/100  \
(safety {neighborhood_data.get("safety", 0)*100:.0f}, lifestyle {neighborhood_data.get("lifestyle", 0)*100:.0f}, vibe {neighborhood_data.get("vibe", 0)*100:.0f}) \
[weight: {effective_weights.get("neighborhood", 0)*100:.0f}%]
  Price value:      {score_breakdown.get("price", 0)*100:.0f}/100  [weight: {effective_weights.get("price", 0)*100:.0f}%]
  Bedrooms:         {score_breakdown.get("bedrooms", 0)*100:.0f}/100  [weight: {effective_weights.get("bedrooms", 0)*100:.0f}%]
  Furnished:        {score_breakdown.get("furnished", 0)*100:.0f}/100  [weight: {effective_weights.get("furnished", 0)*100:.0f}%]
  Style (yours):    TBD — this is what you score  [weight: {effective_weights.get("style", 0)*100:.0f}%]

  OBJECTIVE COMPOSITE (before your adjustment): {objective_composite:.1f}/100

Note: the walk weight shown ({effective_weights.get("walk", 0)*100:.0f}%) is already \
adapted — if other criteria are outstanding, walk weight was automatically reduced \
to model the "I'd get a car" preference.

Now apply your holistic judgment and return the JSON."""

    try:
        resp = client.messages.create(
            model="claude-sonnet-4-6",
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=700,
        )
        raw = resp.content[0].text.strip()
        # Strip accidental markdown fences
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        return json.loads(raw)

    except (json.JSONDecodeError, Exception):
        # Degrade gracefully: return objective score with no Claude overlay
        return {
            "style_score": 50,
            "adjustment": 0,
            "adjustment_reason": "Evaluation unavailable.",
            "final_score": round(objective_composite),
            "verdict": "Could not evaluate listing description.",
            "category": "unknown",
            "tags": [],
            "trade_offs": "",
            "red_flags": [],
            "green_flags": [],
        }
