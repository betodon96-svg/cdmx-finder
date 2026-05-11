from pydantic import BaseModel, Field
from typing import Optional, List
from enum import Enum
import datetime


class FurnishedStatus(str, Enum):
    FURNISHED = "furnished"
    SEMI_FURNISHED = "semi_furnished"
    UNFURNISHED = "unfurnished"
    UNKNOWN = "unknown"


class Listing(BaseModel):
    id: str
    source: str
    url: str
    title: str
    price: float
    currency: str = "MXN"
    bedrooms: int
    bathrooms: Optional[int] = None
    area_m2: Optional[float] = None
    colonia: str = ""
    delegacion: str = ""
    address: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    furnished: FurnishedStatus = FurnishedStatus.UNKNOWN
    description: str = ""
    image_urls: List[str] = Field(default_factory=list)
    amenities: List[str] = Field(default_factory=list)
    scraped_at: datetime.datetime = Field(default_factory=datetime.datetime.now)

    # Enriched
    walk_minutes: Optional[float] = None

    # Scored
    composite_score: Optional[float] = None
    score_breakdown: Optional[dict] = None
    effective_weights: Optional[dict] = None
    final_score: Optional[float] = None
    claude_verdict: Optional[str] = None
    claude_category: Optional[str] = None
    claude_tags: Optional[List[str]] = None
    trade_offs: Optional[str] = None
    red_flags: Optional[List[str]] = None
    green_flags: Optional[List[str]] = None
    style_score: Optional[float] = None
