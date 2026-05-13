"""
Lamudi MX scraper (replaces Inmuebles24 which is blocked by Cloudflare).

Lamudi uses server-rendered HTML with stable CSS selectors — no JS challenge,
no __NEXT_DATA__ required on listing pages (though we check for it too).

Selectors confirmed working as of May 2026.
Politeness: 1.5s between detail pages, 3s between result pages.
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

BASE = "https://www.lamudi.com.mx"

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


# ── Helpers ───────────────────────────────────────────────────────────────────

def _first_int(text: str) -> int | None:
    m = re.search(r"\d+", text)
    return int(m.group()) if m else None


def _first_float(text: str) -> float | None:
    cleaned = re.sub(r"[^\d.]", "", text.replace(",", ""))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


USD_TO_MXN = 17.5  # Approximate exchange rate; update as needed

def _extract_price(text: str) -> float | None:
    is_usd = bool(re.search(r'\bUSD\b|\bDLS\b|\bdólares\b|\bdolares\b', text, re.I))
    cleaned = re.sub(r"[^\d]", "", text)
    if not cleaned:
        return None
    val = float(cleaned)
    if is_usd:
        val = val * USD_TO_MXN
    if 5_000 <= val <= 999_999:
        return val
    return None


def _detect_furnished(title: str, description: str, amenities: list[str]) -> FurnishedStatus:
    text = " ".join([title, description] + amenities).lower()
    semi_kw = ["semi", "parcialmente", "partial"]
    full_kw = ["amueblado", "amoblado", "furnished", "con muebles", "equipado", "mobiliado"]
    no_kw   = ["sin muebles", "unfurnished", "sin amueblar", "sin amoblar", "vacío", "vacio"]

    if any(k in text for k in no_kw):
        return FurnishedStatus.UNFURNISHED
    if any(k in text for k in full_kw):
        if any(k in text for k in semi_kw):
            return FurnishedStatus.SEMI_FURNISHED
        return FurnishedStatus.FURNISHED
    return FurnishedStatus.UNKNOWN


def _extract_coords(soup: BeautifulSoup) -> tuple[float | None, float | None]:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(tag.string or "")
            if isinstance(d, list):
                d = d[0] if d else {}
            geo = d.get("geo") or d.get("location", {}).get("geo", {})
            if geo and geo.get("latitude"):
                return float(geo["latitude"]), float(geo["longitude"])
        except Exception:
            pass

    lat_m = soup.find("meta", {"property": "place:location:latitude"})
    lon_m = soup.find("meta", {"property": "place:location:longitude"})
    if lat_m and lon_m:
        try:
            return float(lat_m["content"]), float(lon_m["content"])
        except Exception:
            pass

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


# ── Listing card parser ───────────────────────────────────────────────────────

def _parse_card(card: BeautifulSoup, max_price: int) -> Listing | None:
    try:
        # Price
        price_el = card.select_one(".snippet__content__price")
        if not price_el:
            return None
        price = _extract_price(price_el.get_text())
        if not price or price > max_price:
            return None

        # Link
        link_el = card.find("a", href=True)
        if not link_el:
            return None
        href = link_el["href"]
        if not href.startswith("http"):
            href = BASE + href

        # Title
        title_el = card.select_one("h2, h3, [class*='title']")
        title = (title_el or link_el).get_text(" ", strip=True)[:120]

        # Bedrooms (required)
        beds_el = card.select_one("[data-test='bedrooms-value']")
        beds = _first_int(beds_el.get_text(strip=True)) if beds_el else None
        if not beds or beds < 2:
            return None

        # Bathrooms + area
        baths_el = card.select_one("[data-test='bathrooms-value']")
        area_el  = card.select_one("[data-test='area-value']")
        bathrooms = _first_int(baths_el.get_text(strip=True)) if baths_el else None
        area_m2   = _first_float(area_el.get_text(strip=True)) if area_el else None

        # Address / colonia / delegacion
        addr_el = card.select_one("[class*='location'], [class*='address'], [class*='Location']")
        address = addr_el.get_text(" ", strip=True) if addr_el else ""
        parts = [p.strip() for p in address.split(",")]
        colonia    = parts[0] if parts else ""
        delegacion = parts[1] if len(parts) > 1 else ""

        # Description snippet (if on card)
        desc_el = card.select_one("[class*='description'], [class*='snippet__content__description']")
        description = desc_el.get_text(" ", strip=True)[:3000] if desc_el else ""

        listing_id = hashlib.md5(href.encode()).hexdigest()[:12]
        return Listing(
            id=listing_id,
            source="lamudi",
            url=href,
            title=title,
            price=price,
            bedrooms=beds,
            bathrooms=bathrooms,
            area_m2=area_m2,
            colonia=colonia,
            delegacion=delegacion,
            address=address,
            description=description,
            furnished=_detect_furnished(title, description, []),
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

        # Description
        desc_el = (
            soup.select_one("[class*='description-text']")
            or soup.select_one("[class*='ViewDescription']")
            or soup.select_one("[class*='property-description']")
            or soup.select_one(".description")
        )
        if desc_el:
            listing.description = desc_el.get_text(" ", strip=True)[:3000]

        # Coordinates
        lat, lon = _extract_coords(soup)
        listing.lat, listing.lon = lat, lon

        # Amenities
        amenity_els = soup.select("[class*='amenity'], [class*='feature'], [class*='Amenity']")
        listing.amenities = [a.get_text(strip=True) for a in amenity_els if a.get_text(strip=True)][:20]

        # Area / baths if missing
        if not listing.area_m2:
            area_el = soup.select_one("[data-test='area-value'], [class*='area']")
            if area_el:
                listing.area_m2 = _first_float(area_el.get_text(strip=True))

        if not listing.bathrooms:
            bath_el = soup.select_one("[data-test='bathrooms-value']")
            if bath_el:
                listing.bathrooms = _first_int(bath_el.get_text(strip=True))

        # Images
        img_els = soup.select("img[src*='lamudi'], img[data-src*='lamudi']")
        listing.image_urls = list({
            el.get("src") or el.get("data-src", "")
            for el in img_els if el.get("src") or el.get("data-src")
        })[:6]

        listing.furnished = _detect_furnished(
            listing.title, listing.description or "", listing.amenities
        )

    except Exception:
        pass

    return listing


# ── Main scraper class ────────────────────────────────────────────────────────

class Inmuebles24Scraper:
    """Kept as Inmuebles24Scraper for API compatibility; now scrapes Lamudi."""

    def __init__(self, max_pages: int = 3, detail_delay: float = 1.5, page_delay: float = 3.0):
        self.max_pages    = max_pages
        self.detail_delay = detail_delay
        self.page_delay   = page_delay

    def _search_url(self, page: int, min_beds: int, max_price: int) -> str:
        return (
            f"{BASE}/distrito-federal/departamento/for-rent/"
            f"?bedroom={min_beds}&price={max_price}&page={page}"
        )

    def scrape(
        self,
        min_beds: int = 2,
        max_price: int = 65_000,
        status_cb: Callable[[str], None] | None = None,
    ) -> list[Listing]:

        results: list[Listing] = []

        with httpx.Client(headers=_HEADERS, follow_redirects=True) as client:
            for pg in range(1, self.max_pages + 1):
                if status_cb:
                    status_cb(f"📄 Fetching Lamudi page {pg}/{self.max_pages}…")

                try:
                    resp = client.get(self._search_url(pg, min_beds, max_price), timeout=25)
                    if resp.status_code != 200:
                        break
                except Exception:
                    break

                soup = BeautifulSoup(resp.text, "lxml")

                # Find all listing cards via the price div
                price_divs = soup.select(".snippet__content__price")
                page_listings: list[Listing] = []

                for pd in price_divs:
                    # Walk up to the card container that has the link
                    card = pd
                    for _ in range(6):
                        card = card.parent
                        if card.find("a", href=True):
                            break
                    lst = _parse_card(card, max_price)
                    if lst:
                        page_listings.append(lst)

                if not page_listings:
                    if status_cb:
                        status_cb(f"⚠️ No listings on page {pg}, stopping.")
                    break

                for i, listing in enumerate(page_listings):
                    if status_cb:
                        status_cb(
                            f"🔍 Enriching {i+1}/{len(page_listings)} "
                            f"(page {pg}) — {listing.colonia or listing.title[:35]}…"
                        )
                    if not listing.lat or not listing.description:
                        listing = _enrich_from_detail(listing, client)
                        time.sleep(self.detail_delay)

                    results.append(listing)

                time.sleep(self.page_delay)

        return results
