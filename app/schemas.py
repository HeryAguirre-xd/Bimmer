"""Pydantic schemas for API request/response validation."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ListingSourceSchema(BaseModel):
    """Schema for a listing source."""

    model_config = ConfigDict(from_attributes=True)

    source_name: str
    source_url: str
    source_price: Optional[float] = None
    last_scraped: datetime


class CarListingBase(BaseModel):
    """Base schema for car listing data."""

    vin: str = Field(..., min_length=17, max_length=17)
    model: str
    series: Optional[str] = None
    year: int = Field(..., ge=1970, le=2030)
    mileage: Optional[int] = Field(None, ge=0)
    price: Optional[float] = Field(None, ge=0)
    exterior_color: Optional[str] = None
    interior_color: Optional[str] = None
    engine_code: Optional[str] = None
    package: Optional[str] = None
    image_urls: Optional[list[str]] = None


class CarListingCreate(CarListingBase):
    """Schema for creating a new car listing."""

    pass


class CarListingResponse(CarListingBase):
    """Schema for car listing API responses."""

    model_config = ConfigDict(from_attributes=True)

    created_at: datetime
    updated_at: datetime
    sources: list[ListingSourceSchema] = []


class CarListingListResponse(BaseModel):
    """Paginated response for listing queries."""

    items: list[CarListingResponse]
    total: int
    page: int
    limit: int
    pages: int


class ListingFilters(BaseModel):
    """Query filters for listing search."""

    model: Optional[str] = None
    year_min: Optional[int] = Field(None, ge=1970)
    year_max: Optional[int] = Field(None, le=2030)
    price_min: Optional[float] = Field(None, ge=0)
    price_max: Optional[float] = None
    engine_code: Optional[str] = None
    sort_by: str = Field(default="price", pattern="^(price|year|mileage)$")
    sort_order: str = Field(default="asc", pattern="^(asc|desc)$")


class ScrapedListing(BaseModel):
    """Schema for data coming from scrapers before DB insertion."""

    vin: str
    model: str
    series: Optional[str] = None
    year: int
    mileage: Optional[int] = None
    price: Optional[float] = None
    exterior_color: Optional[str] = None
    interior_color: Optional[str] = None
    engine_code: Optional[str] = None
    package: Optional[str] = None
    image_urls: Optional[list[str]] = None
    source_name: str
    source_url: str
