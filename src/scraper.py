"""
Inmuebles24 scraper.

Strategy (in order of preference per page):
  1. Parse __NEXT_DATA__ JSON embedded by Next.js — structured, stable, fast
  2. Fall back to HTML parsing with data-qa attributes (Navent/OLX pattern)
  3. Generic CSS fallbacks

Coordinates are extracted from JSON-LD, meta tags, or inline scripts.
Furnished status is inferred from description + amenity text.

Politeness: 2s delay between detail fetches, 3s between result pages.
"""

from __future__ import annotations
import hashlib
import json
import re
import time
from typing import Callable

import httpx
from bs4 import BeautifulSoup

from src.models import FurnishedStatus, Listing

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}

BASE = "https://www.inmuebles24.com"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _first_int(text: str) -> int | None:
    m = re.search(r"\d+", text)
    return int(m.group()) if m else None


def _first_float(text: str) -> float | None:
    m = re.search(r"[\d,]+(?:\.\d+)?", text.replace(".", "").replace(",", "."))
    if m:
        try:
            return float(m.group().replace(",", "."))
        except ValueError:
            pass
    return None


def _extract_price(text: str) -> float | None:
    # Remove currency symbols and thousands separators
    cleaned = re.sub(r"[^\d]", "", text)
    if cleaned and 5_000 <= int(cleaned) <= 999_999:
        return float(cleaned)
    return None


def _detect_furnished(title: str, description: str, amenities: list[str]) -> FurnishedStatus:
    text = " ".join([title, description] + amenities).lower()
    semi_kw  = ["semi", "parcialmente", "partial"]
    full_kw  = ["amueblado", "amoblado", "furnished", "con muebles", "equipado", "mobiliado"]
    no_kw    = ["sin muebles", "unfurnished", "sin amueblar", "sin amoblar", "vacío", "vacio"]

    if any(k in text for k in no_kw):
        return FurnishedStatus.UNFURNISHED
    if any(k in text for k in full_kw):
        if any(k in text for k in semi_kw):
            return FurnishedStatus.SEMI_FURNISHED
        return FurnishedStatus.FURNISHED
    return FurnishedStatus.UNKNOWN


def _extract_coords(soup: BeautifulSoup) -> tuple[float | None, float | None]:
    # 1. JSON-LD
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(tag.string or "")
            geo = d.get("geo") or d.get("location", {}).get("geo", {})
            if geo and geo.get("latitude"):
                return float(geo["latitude"]), float(geo["longitude"])
        except Exception:
            pass

    # 2. Meta tags
    lat_m = soup.find("meta", {"property": "place:location:latitude"})
    lon_m = soup.find("meta", {"property": "place:location:longitude"})
    if lat_m and lon_m:
        try:
            return float(lat_m["content"]), float(lon_m["content"])
        except Exception:
            pass

    # 3. Inline script scan (Next.js / React props)
    for script in soup.find_all("script"):
        src = script.string or ""
        if "latitude" not in src:
            continue
        lat_r = re.search(r'"latitude"\s*[=:]\s*"?([-\d.]+)"?', src)
        lon_r = re.search(r'"longitude"\s*[=:]\s*"?([-\d.]+)"?', src)
        if lat_r and lon_r:
            try:
                return float(lat_r.group(1)), float(lon_r.group(1))
            except Exception:
                pass

    return None, None


def _colonia_from_address(address: str) -> str:
    parts = [p.strip() for p in address.split(",")]
    # Mexican address pattern: "Street Number, Colonia, Delegación, CP, City"
    return parts[1] if len(parts) >= 2 else parts[0] if parts else ""


def _delegacion_from_address(address: str) -> str:
    parts = [p.strip() for p in address.split(",")]
    return parts[2] if len(parts) >= 3 else ""


# ── __NEXT_DATA__ extraction ──────────────────────────────────────────────────

def _parse_listing_from_next_data(item: dict) -> Listing | None:
    """Parse one listing dict from Inmuebles24's Next.js embedded data."""
    try:
        price_obj = item.get("price") or item.get("priceData") or {}
        price_val = (
            price_obj.get("amount")
            or price_obj.get("value")
            or item.get("price")
        )
        if isinstance(price_val, str):
            price_val = _extract_price(price_val)
        if not price_val or not (5_000 <= float(price_val) <= 999_999):
            return None

        beds = (
            item.get("rooms")
            or item.get("bedrooms")
            or item.get("roomAmount")
            or 0
        )
        beds = int(beds)
        if beds < 2:
            return None

        url = item.get("url") or item.get("permalink") or ""
        if url and not url.startswith("http"):
            url = BASE + url

        location = item.get("location") or item.get("address") or {}
        if isinstance(location, str):
            address = location
            colonia = _colonia_from_address(address)
            delegacion = _delegacion_from_address(address)
        else:
            address    = location.get("address") or location.get("street") or ""
            colonia    = location.get("neighborhood") or location.get("zone") or _colonia_from_address(address)
            delegacion = location.get("city") or location.get("subzone") or _delegacion_from_address(address)

        lat = item.get("lat") or item.get("latitude") or (location.get("lat") if isinstance(location, dict) else None)
        lon = item.get("lng") or item.get("longitude") or (location.get("lng") if isinstance(location, dict) else None)

        desc = item.get("description") or item.get("body") or ""
        title = item.get("title") or item.get("headline") or f"{beds}BR in {colonia}"
        amenities = item.get("amenities") or item.get("features") or []
        if isinstance(amenities, list):
            amenities = [str(a.get("name") or a.get("label") or a) for a in amenities if a]

        listing_id = hashlib.md5((url or str(item)).encode()).hexdigest()[:12]

        return Listing(
            id=listing_id,
            source="inmuebles24",
            url=url,
            title=title,
            price=float(price_val),
            bedrooms=beds,
            bathrooms=_first_int(str(item.get("bathrooms") or item.get("toilets") or "")),
            area_m2=_first_float(str(item.get("surface") or item.get("area") or item.get("totalArea") or "")),
            colonia=colonia,
            delegacion=delegacion,
            address=address,
            lat=float(lat) if lat else None,
            lon=float(lon) if lon else None,
            description=str(desc)[:3000],
            amenities=amenities[:20],
            furnished=_detect_furnished(title, str(desc), amenities),
            image_urls=[
                (img.get("url") or img.get("src") or "")
                for img in (item.get("pictures") or item.get("images") or [])[:5]
            ],
        )
    except Exception:
        return None


def _extract_next_data_listings(soup: BeautifulSoup) -> list[dict]:
    tag = soup.find("script", id="__NEXT_DATA__")
    if not tag or not tag.string:
        return []
    try:
        data = json.loads(tag.string)
        props = data.get("props", {}).get("pageProps", {})
        # Inmuebles24 nests listings under various keys depending on page version
        for key in ("listings", "items", "results", "postings", "data"):
            val = props.get(key)
            if isinstance(val, list) and val:
                return val
            if isinstance(val, dict):
                for sub in ("listings", "items", "results", "postings"):
                    inner = val.get(sub)
                    if isinstance(inner, list) and inner:
                        return inner
    except Exception:
        pass
    return []


# ── HTML fallback parsing ─────────────────────────────────────────────────────

def _parse_card_html(card: BeautifulSoup) -> Listing | None:
    try:
        # Price — data-qa is stable on Navent/OLX platforms
        price_el = (
            card.select_one("[data-qa='price']")
            or card.select_one("[class*='price']")
            or card.select_one("[class*='Price']")
        )
        price = _extract_price(price_el.get_text(" ", strip=True)) if price_el else None
        if not price:
            return None

        # Link + title
        link_el = (
            card.select_one("a[href*='departamento']")
            or card.select_one("h2 a, h3 a")
            or card.find("a", href=True)
        )
        if not link_el:
            return None

        href = link_el.get("href", "")
        if href.startswith("/"):
            href = BASE + href

        title_el = card.select_one("h2, h3, [data-qa='posting-title']")
        title = (title_el or link_el).get_text(" ", strip=True)[:120]

        # Bedrooms
        beds_el = card.find(string=re.compile(r"\d+\s*(rec|hab|dorm|amb|cuarto)", re.I))
        beds = _first_int(str(beds_el)) if beds_el else None
        if not beds or beds < 2:
            return None

        # Address
        addr_el = (
            card.select_one("[data-qa='address']")
            or card.select_one("[class*='address']")
            or card.select_one("[class*='location']")
        )
        address = addr_el.get_text(" ", strip=True) if addr_el else ""

        listing_id = hashlib.md5(href.encode()).hexdigest()[:12]
        return Listing(
            id=listing_id,
            source="inmuebles24",
            url=href,
            title=title,
            price=price,
            bedrooms=beds,
            colonia=_colonia_from_address(address),
            delegacion=_delegacion_from_address(address),
            address=address,
        )
    except Exception:
        return None


# ── Detail page enrichment ────────────────────────────────────────────────────

def _enrich_from_detail(listing: Listing, client: httpx.Client) -> Listing:
    try:
        resp = client.get(listing.url, timeout=20)
        if resp.status_code != 200:
            return listing
        soup = BeautifulSoup(resp.text, "lxml")

        # Try __NEXT_DATA__ for the detail page first
        items = _extract_next_data_listings(soup)
        if items:
            enriched = _parse_listing_from_next_data(items[0])
            if enriched:
                enriched.id = listing.id  # keep original id
                return enriched

        # HTML fallback for detail fields
        desc_el = (
            soup.select_one("[data-qa='description-text']")
            or soup.select_one("[class*='description']")
        )
        if desc_el:
            listing.description = desc_el.get_text(" ", strip=True)[:3000]

        bath_text = soup.find(string=re.compile(r"\d+\s*baño", re.I))
        if bath_text:
            listing.bathrooms = _first_int(str(bath_text))

        area_text = soup.find(string=re.compile(r"\d+\s*m²", re.I))
        if area_text:
            listing.area_m2 = _first_float(str(area_text))

        lat, lon = _extract_coords(soup)
        listing.lat, listing.lon = lat, lon

        amenity_els = soup.select("[data-qa*='amenity'], [class*='amenity'], [class*='feature']")
        listing.amenities = [a.get_text(strip=True) for a in amenity_els if a.get_text(strip=True)][:20]

        img_els = soup.select("img[src*='cdn'], img[data-src*='cdn']")
        listing.image_urls = list({
            (el.get("src") or el.get("data-src", ""))
            for el in img_els if el.get("src") or el.get("data-src")
        })[:6]

        listing.furnished = _detect_furnished(listing.title, listing.description, listing.amenities)

    except Exception:
        pass

    return listing


# ── Main scraper class ────────────────────────────────────────────────────────

class Inmuebles24Scraper:
    def __init__(self, max_pages: int = 3, detail_delay: float = 2.0, page_delay: float = 3.0):
        self.max_pages    = max_pages
        self.detail_delay = detail_delay
        self.page_delay   = page_delay

    def _search_url(self, page: int, min_beds: int, max_price: int) -> str:
        bed_suffix = f"-{min_beds}-dormitorios" if min_beds > 1 else ""
        return (
            f"{BASE}/departamentos-en-renta-en-distrito-federal{bed_suffix}.html"
            f"?precio-hasta={max_price}&orden-id=10&pagina={page}"
        )

    def _fetch(self, url: str, client: httpx.Client) -> BeautifulSoup | None:
        try:
            resp = client.get(url, timeout=25)
            if resp.status_code == 200:
                return BeautifulSoup(resp.text, "lxml")
        except Exception:
            pass
        return None

    def scrape(
        self,
        min_beds: int = 2,
        max_price: int = 65_000,
        status_cb: Callable[[str], None] | None = None,
    ) -> list[Listing]:

        results: list[Listing] = []

        with httpx.Client(headers=_HEADERS, follow_redirects=True) as client:
            for page in range(1, self.max_pages + 1):
                if status_cb:
                    status_cb(f"📄 Fetching page {page}/{self.max_pages}…")

                soup = self._fetch(self._search_url(page, min_beds, max_price), client)
                if not soup:
                    break

                # Try __NEXT_DATA__ first
                raw_items = _extract_next_data_listings(soup)
                page_listings: list[Listing] = []

                if raw_items:
                    for item in raw_items:
                        lst = _parse_listing_from_next_data(item)
                        if lst:
                            page_listings.append(lst)
                else:
                    # HTML fallback
                    cards = (
                        soup.select("[data-qa='posting-card']")
                        or soup.select("[data-qa='listing-item']")
                        or soup.select("[class*='postingCard']")
                        or soup.select("[class*='listing-card']")
                        or soup.select("article")
                    )
                    for card in cards:
                        lst = _parse_card_html(card)
                        if lst:
                            page_listings.append(lst)

                if not page_listings:
                    break  # no more results

                # Fetch detail pages for those that need enrichment
                for i, listing in enumerate(page_listings):
                    if status_cb:
                        status_cb(
                            f"🔍 Loading listing {i+1}/{len(page_listings)} "
                            f"(page {page}) — {listing.colonia or listing.title[:35]}…"
                        )
                    # Skip detail fetch if we already have coordinates + description
                    if not listing.lat or not listing.description:
                        listing = _enrich_from_detail(listing, client)
                        time.sleep(self.detail_delay)

                    results.append(listing)

                time.sleep(self.page_delay)

        return results
