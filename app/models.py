"""SQLAlchemy ORM models for BMW vehicle listings."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class CarListing(Base):
    """BMW vehicle listing with VIN as primary key for deduplication."""

    __tablename__ = "car_listings"

    # Primary Key - VIN ensures no duplicates across sources
    vin: Mapped[str] = mapped_column(String(17), primary_key=True, index=True)

    # Vehicle Information
    model: Mapped[str] = mapped_column(String(50), index=True)  # e.g., "M3", "X5"
    series: Mapped[Optional[str]] = mapped_column(String(50))  # e.g., "3 Series"
    year: Mapped[int] = mapped_column(Integer, index=True)
    mileage: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(Float, index=True)

    # Appearance
    exterior_color: Mapped[Optional[str]] = mapped_column(String(50))
    interior_color: Mapped[Optional[str]] = mapped_column(String(50))

    # Technical Details
    engine_code: Mapped[Optional[str]] = mapped_column(String(20))  # e.g., "B58", "S55"
    package: Mapped[Optional[str]] = mapped_column(String(100))  # e.g., "M-Sport"

    # Media (JSON for SQLite compatibility, use ARRAY(String) for PostgreSQL)
    image_urls: Mapped[Optional[list[str]]] = mapped_column(JSON)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(),
        default=datetime.utcnow,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(),
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    # Relationship to sources
    sources: Mapped[list["ListingSource"]] = relationship(
        back_populates="listing",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<CarListing {self.year} BMW {self.model} VIN={self.vin[:8]}...>"


class ListingSource(Base):
    """Tracks which sites a listing was found on for multi-source aggregation."""

    __tablename__ = "listing_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Foreign Key to CarListing
    vin: Mapped[str] = mapped_column(
        String(17),
        ForeignKey("car_listings.vin", ondelete="CASCADE"),
        index=True,
    )

    # Source Information
    source_name: Mapped[str] = mapped_column(String(50), index=True)  # e.g., "AutoTrader"
    source_url: Mapped[str] = mapped_column(String(500))
    source_price: Mapped[Optional[float]] = mapped_column(Float)  # Price at this source

    # Scraping Metadata
    last_scraped: Mapped[datetime] = mapped_column(
        DateTime(),
        default=datetime.utcnow,
    )

    # Relationship back to listing
    listing: Mapped["CarListing"] = relationship(back_populates="sources")

    def __repr__(self) -> str:
        return f"<ListingSource {self.source_name} for VIN={self.vin[:8]}...>"
