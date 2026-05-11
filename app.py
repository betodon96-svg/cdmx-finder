"""
CDMX Apartment Finder — Streamlit app.

Deploys for free on Streamlit Community Cloud.
Requires: ANTHROPIC_API_KEY in .streamlit/secrets.toml (or env var).
"""

import os
import anthropic
import streamlit as st

from src.cache import ListingCache
from src.enricher import enrich_listing
from src.evaluator import evaluate_listing
from src.models import Listing
from src.neighborhoods import get_neighborhood_data
from src.scorer import compute_composite_score
from src.scraper import Inmuebles24Scraper

st.set_page_config(
    page_title="CDMX Apartment Finder",
    page_icon="🏙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Styling ───────────────────────────────────────────────────────────────────

st.markdown("""
<style>
  .score-ring { text-align:center; padding:18px 12px; border-radius:14px; }
  .score-big  { font-size:2.6rem; font-weight:800; line-height:1; }
  .score-sub  { font-size:0.75rem; opacity:0.7; margin-top:2px; }
  .bar-row    { display:flex; align-items:center; gap:8px; margin:4px 0; font-size:0.82rem; }
  .bar-label  { width:74px; text-align:right; opacity:0.75; }
  .bar-track  { flex:1; background:#334155; border-radius:4px; height:7px; }
  .bar-fill   { height:7px; border-radius:4px; }
  .bar-val    { width:28px; font-weight:600; }
  .tag        { display:inline-block; padding:2px 9px; border-radius:10px;
                font-size:0.75rem; margin:2px 3px 2px 0; }
  .tag-blue   { background:#1e3a5f; color:#93c5fd; }
  .tag-green  { background:#14532d; color:#86efac; }
  .tag-red    { background:#4c1d20; color:#fca5a5; }
  .divider    { border:none; border-top:1px solid #334155; margin:18px 0; }
</style>
""", unsafe_allow_html=True)

# ── Helpers ───────────────────────────────────────────────────────────────────

cache = ListingCache()


def _anthropic_client() -> anthropic.Anthropic:
    key = st.secrets.get("ANTHROPIC_API_KEY", "") or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        st.error("⚠️ ANTHROPIC_API_KEY not found. Add it to `.streamlit/secrets.toml`:\n\n```\nANTHROPIC_API_KEY = \"sk-ant-...\"\n```")
        st.stop()
    return anthropic.Anthropic(api_key=key)


def _score_color(score: float) -> str:
    if score >= 72:
        return "#22c55e"
    elif score >= 52:
        return "#f59e0b"
    return "#ef4444"


_CATEGORY_EMOJI = {
    "best_commute":  "🚶",
    "best_value":    "💰",
    "lifestyle_gem": "✨",
    "car_worthy":    "🚗",
    "hidden_gem":    "💎",
    "overpriced":    "💸",
    "skip":          "❌",
    "unknown":       "🏠",
}

_CATEGORY_LABEL = {
    "best_commute":  "Best Commute",
    "best_value":    "Best Value",
    "lifestyle_gem": "Lifestyle Gem",
    "car_worthy":    "Car-Worthy",
    "hidden_gem":    "Hidden Gem",
    "overpriced":    "Overpriced",
    "skip":          "Skip",
    "unknown":       "",
}


def _bar(label: str, val: float, color: str) -> str:
    pct = round(val * 100)
    return (
        f'<div class="bar-row">'
        f'  <span class="bar-label">{label}</span>'
        f'  <div class="bar-track"><div class="bar-fill" style="width:{pct}%;background:{color}"></div></div>'
        f'  <span class="bar-val" style="color:{color}">{pct}</span>'
        f'</div>'
    )


def _tags_html(tags: list, cls: str = "tag-blue") -> str:
    return "".join(f'<span class="tag {cls}">{t}</span>' for t in tags)


def _process_listing(listing: Listing, client: anthropic.Anthropic) -> Listing:
    listing   = enrich_listing(listing)
    nd        = get_neighborhood_data(listing.colonia, listing.delegacion)
    comp, raw, weights = compute_composite_score(listing, nd)

    listing.composite_score  = comp
    listing.score_breakdown  = raw
    listing.effective_weights = weights

    ev = evaluate_listing(listing, comp, raw, weights, nd, client)

    listing.final_score    = float(ev.get("final_score", comp))
    listing.style_score    = float(ev.get("style_score", 50))
    listing.claude_verdict = ev.get("verdict", "")
    listing.claude_category = ev.get("category", "unknown")
    listing.claude_tags    = ev.get("tags", [])
    listing.trade_offs     = ev.get("trade_offs", "")
    listing.red_flags      = ev.get("red_flags", [])
    listing.green_flags    = ev.get("green_flags", [])

    return listing


# ── Listing card renderer ─────────────────────────────────────────────────────

def render_card(listing: Listing):
    score = listing.final_score or 0
    color = _score_color(score)
    cat   = listing.claude_category or "unknown"

    col_score, col_main, col_breakdown = st.columns([1, 3.4, 1.1])

    with col_score:
        # Walk badge
        if listing.walk_minutes:
            wm = listing.walk_minutes
            wc = "#22c55e" if wm <= 15 else "#f59e0b" if wm <= 35 else "#ef4444"
            st.markdown(
                f'<div style="text-align:center;font-size:0.9rem;color:{wc};margin-bottom:6px">'
                f'🚶 <b>{wm:.0f} min</b></div>',
                unsafe_allow_html=True,
            )

        # Score ring
        st.markdown(
            f'<div class="score-ring" style="background:{color}18;border:2px solid {color}">'
            f'  <div class="score-big" style="color:{color}">{score:.0f}</div>'
            f'  <div class="score-sub">/ 100</div>'
            f'  <div style="font-size:1.3rem;margin-top:4px">{_CATEGORY_EMOJI.get(cat,"🏠")}</div>'
            f'  <div style="font-size:0.72rem;color:{color};margin-top:2px">{_CATEGORY_LABEL.get(cat,"")}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with col_main:
        title_text = listing.title[:90] + ("…" if len(listing.title) > 90 else "")
        st.markdown(f"#### [{title_text}]({listing.url})")
        st.markdown(
            f"📍 **{listing.colonia}**"
            + (f", {listing.delegacion}" if listing.delegacion else ""),
        )

        mc1, mc2, mc3, mc4 = st.columns(4)
        mc1.metric("Price",    f"${listing.price:,.0f}")
        mc2.metric("Beds",     f"{listing.bedrooms} BR")
        mc3.metric("Furnished", listing.furnished.value.replace("_", " ").title())
        if listing.area_m2:
            mc4.metric("Area", f"{listing.area_m2:.0f} m²")

        if listing.claude_verdict:
            st.markdown(f"*{listing.claude_verdict}*")

        if listing.claude_tags:
            st.markdown(
                _tags_html(listing.claude_tags, "tag-blue"),
                unsafe_allow_html=True,
            )

        flags_row = []
        if listing.green_flags:
            flags_row.append(
                _tags_html(listing.green_flags, "tag-green")
            )
        if listing.red_flags:
            flags_row.append(
                _tags_html(listing.red_flags, "tag-red")
            )
        if flags_row:
            st.markdown("".join(flags_row), unsafe_allow_html=True)

        if listing.trade_offs:
            st.caption(f"⚖️ {listing.trade_offs}")

    with col_breakdown:
        bd = listing.score_breakdown or {}
        bars = [
            ("Walk",       bd.get("walk", 0)),
            ("Location",   bd.get("neighborhood", 0)),
            ("Price",      bd.get("price", 0)),
            ("Rooms",      bd.get("bedrooms", 0)),
            ("Furnished",  bd.get("furnished", 0)),
            ("Style",      (listing.style_score or 50) / 100),
        ]
        bars_html = "".join(
            _bar(label, val, _score_color(val * 100))
            for label, val in bars
        )
        # Show effective walk weight so user can see when the adaptive rule fired
        ew = listing.effective_weights or {}
        walk_w = round((ew.get("walk", 0.30)) * 100)
        note = (
            f'<div style="font-size:0.68rem;opacity:0.5;margin-top:6px">'
            f'walk weight: {walk_w}%'
            + (" (↓ adaptive)" if walk_w < 26 else "")
            + "</div>"
        )
        st.markdown(bars_html + note, unsafe_allow_html=True)

    st.markdown('<hr class="divider">', unsafe_allow_html=True)


# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.image("https://flagcdn.com/w40/mx.png", width=32)
    st.title("Search settings")

    min_beds  = st.selectbox("Min bedrooms", [2, 3], index=0)
    max_price = st.slider("Max price (MXN/mo)", 30_000, 90_000, 65_000, 5_000,
                          format="%,.0f MXN")
    max_pages = st.slider("Pages to scrape (≈10 listings/page)", 1, 5, 2)

    st.divider()
    st.markdown("**Filter results**")
    min_score  = st.slider("Min score to display", 0, 100, 35)
    show_cats  = st.multiselect(
        "Categories",
        ["best_commute", "best_value", "lifestyle_gem", "car_worthy",
         "hidden_gem", "overpriced", "skip"],
        default=["best_commute", "best_value", "lifestyle_gem",
                 "car_worthy", "hidden_gem"],
    )

    st.divider()
    use_cache     = st.checkbox("Use cached results (24h)", value=True)
    search_btn    = st.button("🔍 Find apartments", type="primary", use_container_width=True)
    clear_btn     = st.button("🗑️ Clear cache", use_container_width=True)

    st.divider()
    st.caption(
        "Office: Pedregal 24, Lomas de Virreyes  \n"
        "Budget ref: 40,000 MXN (3BR furnished)  \n"
        "Source: Inmuebles24  \n"
        "Routing: OSRM (OSM, free)"
    )

if clear_btn:
    cache.clear()
    st.sidebar.success("Cache cleared.")

# ── Header ────────────────────────────────────────────────────────────────────

st.title("🏙️ CDMX Apartment Finder")
st.markdown(
    "Scoring: **walk distance → neighborhood → price → bedrooms → furnished → style**  \n"
    "Walk weight drops automatically when all other criteria are outstanding *(the 'I'd get a car' rule)*."
)

# ── Main flow ─────────────────────────────────────────────────────────────────

if search_btn:
    client = _anthropic_client()
    listings: list[Listing] = []

    # Try cache first
    if use_cache:
        cached = cache.get_all_fresh()
        if cached:
            st.info(f"Using {len(cached)} cached listings. Uncheck 'Use cached results' to re-scrape.")
            listings = cached

    if not listings:
        prog   = st.progress(0.0)
        status = st.empty()

        scraper = Inmuebles24Scraper(max_pages=max_pages)
        raw = scraper.scrape(
            min_beds=min_beds,
            max_price=max_price,
            status_cb=lambda msg: status.markdown(f"*{msg}*"),
        )

        if not raw:
            st.error(
                "No listings retrieved. Inmuebles24 may be blocking the scraper.  \n"
                "Try refreshing — or check the scraper selector patterns in `src/scraper.py`."
            )
            st.stop()

        status.markdown(f"*Found {len(raw)} listings. Enriching & scoring with Claude…*")

        for i, lst in enumerate(raw):
            prog.progress((i + 1) / len(raw))
            label = lst.colonia or lst.title[:35]
            status.markdown(f"*Analyzing {i+1}/{len(raw)}: {label}…*")
            try:
                lst = _process_listing(lst, client)
                cache.put(lst)
                listings.append(lst)
            except Exception as e:
                st.warning(f"Skipped listing ({label}): {e}")

        prog.empty()
        status.empty()

    if not listings:
        st.error("No listings to display after processing.")
        st.stop()

    # Filter + sort
    filtered = [
        l for l in listings
        if (l.final_score or 0) >= min_score
        and (not show_cats or (l.claude_category or "unknown") in show_cats)
    ]
    filtered.sort(key=lambda x: x.final_score or 0, reverse=True)

    # ── Summary metrics ───────────────────────────────────────────────────────
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Scraped", len(listings))
    m2.metric("Showing",  len(filtered))

    if filtered:
        m3.metric("Top score",  f"{filtered[0].final_score:.0f}/100")
        avg_p = sum(l.price for l in filtered) / len(filtered)
        m4.metric("Avg price",  f"${avg_p:,.0f}")
        walkable = sum(1 for l in filtered if l.walk_minutes and l.walk_minutes <= 20)
        m5.metric("≤20 min walk", walkable)

    st.divider()

    # ── Category tabs ─────────────────────────────────────────────────────────
    tabs = st.tabs([
        "🏆 All",
        "🚶 Best Commute",
        "💰 Best Value",
        "✨ Lifestyle",
        "🚗 Car-Worthy",
        "💎 Hidden Gems",
    ])
    tab_filter = {
        1: {"best_commute"},
        2: {"best_value"},
        3: {"lifestyle_gem"},
        4: {"car_worthy"},
        5: {"hidden_gem"},
    }

    with tabs[0]:
        if filtered:
            for lst in filtered:
                render_card(lst)
        else:
            st.info("No listings match the current filters.")

    for idx, cats in tab_filter.items():
        with tabs[idx]:
            sub = [l for l in filtered if l.claude_category in cats]
            if sub:
                for lst in sub:
                    render_card(lst)
            else:
                st.info("No listings in this category with current filters.")

else:
    # ── Welcome screen ────────────────────────────────────────────────────────
    st.markdown("""
### How it works

1. **Scrape** — fetches Inmuebles24 listings matching your filters (pages × ~10 listings each)
2. **Enrich** — calculates real walking time from your office via OSRM (OpenStreetMap routing, free)
3. **Score** — applies an adaptive multi-criteria model:
   - Walk weight *automatically shrinks* when neighborhood + price + rooms + furnished are all high
   - Safety uses a multiplicative penalty — no other factor compensates for an unsafe area
   - Price is calibrated to room count and furnishing status, not a flat 40k number
4. **Evaluate** — Claude reads each listing description, scores style/coolness, adjusts ±15 pts, writes a verdict
5. **Rank** — sorted by final score, grouped into archetypes

---

### Scoring reference

| Criterion | Base weight | Notes |
|-----------|-------------|-------|
| Walking distance | 30% *(adaptive)* | Drops to ~14% when everything else is outstanding |
| Neighborhood | 25% → up to 36% | Safety × lifestyle × vibe; safety uses multiplicative penalty |
| Price | 20% → up to 26% | Room + furnishing adjusted; asymmetric (overpriced hurts more) |
| Bedrooms | 12% | 2BR = 65, 3BR = 95, 4+ = 100 |
| Furnished | 8% | Unfurnished penalized harder if price doesn't reflect it |
| Style / coolness | 5% | Claude's aesthetic read of the specific unit |

---

👈 Configure your search in the sidebar and click **Find apartments**.
""")
