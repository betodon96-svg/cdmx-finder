"""
Walking-time enrichment via OSRM (free, no API key needed).

Primary:  OSRM public API — real pedestrian routing on OSM graph
Fallback: haversine straight-line × city-grid factor

Rate limit for the public OSRM instance: ~1 req/sec.
The caller is responsible for pacing (delay arg passed from scraper pipeline).
"""

from __future__ import annotations
import math
import time
import httpx
from src.models import Listing

OFFICE_LAT =  19.42795
OFFICE_LON = -99.20883

OSRM_URL = "http://router.project-osrm.org/route/v1/foot/{lon1},{lat1};{lon2},{lat2}"
WALK_SPEED_KMH = 4.5     # average pedestrian speed
GRID_FACTOR    = 1.30    # CDMX street grid adds ~30% to straight-line distance


def _osrm_walking_minutes(lat: float, lon: float) -> float | None:
    url = OSRM_URL.format(lon1=lon, lat1=lat, lon2=OFFICE_LON, lat2=OFFICE_LAT)
    try:
        with httpx.Client(timeout=8) as client:
            resp = client.get(url, params={"overview": "false", "steps": "false"})
            data = resp.json()
            if data.get("code") == "Ok" and data.get("routes"):
                return round(data["routes"][0]["duration"] / 60, 1)
    except Exception:
        pass
    return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _estimate_from_distance(lat: float, lon: float) -> float:
    km = _haversine_km(lat, lon, OFFICE_LAT, OFFICE_LON)
    return round(km * GRID_FACTOR / WALK_SPEED_KMH * 60, 1)


def enrich_listing(listing: Listing, osrm_delay: float = 1.1) -> Listing:
    """Attach walk_minutes to listing. Returns listing (mutated in place)."""
    if listing.lat is None or listing.lon is None:
        return listing

    minutes = _osrm_walking_minutes(listing.lat, listing.lon)
    time.sleep(osrm_delay)   # respect OSRM public instance rate limit

    if minutes is None:
        minutes = _estimate_from_distance(listing.lat, listing.lon)

    listing.walk_minutes = minutes
    return listing
