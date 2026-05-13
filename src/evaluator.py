"""
Local LLM evaluation via Ollama (qwen2.5:7b).

Ollama must be running locally. The evaluator sends a structured prompt and
parses the JSON response. Falls back to objective score if parsing fails.
"""

from __future__ import annotations
import json
import re
import httpx
from src.models import Listing

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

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
Read the listing text and objective numeric scores. Identify things the scores can't see:
building style, noise exposure, light, views, awkward layout, rooftop, garden, interesting
architecture, building quality signals, etc.

You MUST respond with ONLY a valid JSON object. No markdown, no explanation, no text outside the JSON.

JSON schema (return exactly this structure):
{
  "style_score": <integer 0-100>,
  "adjustment": <integer -15 to 15>,
  "adjustment_reason": "<one sentence>",
  "final_score": <integer 0-100>,
  "verdict": "<2 punchy sentences>",
  "category": "<best_commute|best_value|lifestyle_gem|car_worthy|hidden_gem|overpriced|skip>",
  "tags": ["<tag>"],
  "trade_offs": "<one sentence>",
  "red_flags": ["<flag>"],
  "green_flags": ["<flag>"]
}

Category definitions:
  best_commute  — walking distance is the main reason to pick this
  best_value    — exceptional price-to-quality ratio
  lifestyle_gem — neighborhood experience is the main draw
  car_worthy    — not walkable but everything else justifies a car
  hidden_gem    — undervalued, off the obvious radar
  overpriced    — price significantly exceeds what the unit/area justifies
  skip          — significant deal-breakers"""


def evaluate_listing(
    listing: Listing,
    objective_composite: float,
    score_breakdown: dict,
    effective_weights: dict,
    neighborhood_data: dict,
    client=None,  # unused, kept for API compatibility
) -> dict:
    walk_str = f"{listing.walk_minutes:.0f} min walk" if listing.walk_minutes else "unknown (no coordinates)"

    prompt = f"""{_SYSTEM}

LISTING TO EVALUATE:

Title: {listing.title}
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
OBJECTIVE SCORES:

  Walk to office:   {score_breakdown.get("walk", 0)*100:.0f}/100  ({walk_str}) \
[weight: {effective_weights.get("walk", 0)*100:.0f}%]
  Neighborhood:     {score_breakdown.get("neighborhood", 0)*100:.0f}/100  \
(safety {neighborhood_data.get("safety", 0)*100:.0f}, lifestyle {neighborhood_data.get("lifestyle", 0)*100:.0f}, vibe {neighborhood_data.get("vibe", 0)*100:.0f}) \
[weight: {effective_weights.get("neighborhood", 0)*100:.0f}%]
  Price value:      {score_breakdown.get("price", 0)*100:.0f}/100  [weight: {effective_weights.get("price", 0)*100:.0f}%]
  Bedrooms:         {score_breakdown.get("bedrooms", 0)*100:.0f}/100  [weight: {effective_weights.get("bedrooms", 0)*100:.0f}%]
  Furnished:        {score_breakdown.get("furnished", 0)*100:.0f}/100  [weight: {effective_weights.get("furnished", 0)*100:.0f}%]

  OBJECTIVE COMPOSITE: {objective_composite:.1f}/100

Return ONLY the JSON object, nothing else."""

    try:
        resp = httpx.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0.2, "num_predict": 600},
            },
            timeout=60,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "").strip()

        # Strip markdown fences if model adds them
        if "```" in raw:
            raw = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()

        # Extract JSON object if there's surrounding text
        json_match = re.search(r'\{.*\}', raw, re.DOTALL)
        if json_match:
            raw = json_match.group()

        result = json.loads(raw)

        # Clamp final_score
        obj = result.get("final_score", objective_composite)
        result["final_score"] = max(0, min(100, float(obj)))
        return result

    except Exception:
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
