"""Abstract base class for site-specific scrapers."""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CarListing, ListingSource
from app.schemas import ScrapedListing


class BaseScraper(ABC):
    """Abstract base class that all site-specific scrapers must inherit from.

    Provides common functionality for:
    - Fetching and parsing pages
    - Deduplication via VIN
    - Saving/merging listings to the database
    """

    # Must be overridden by subclasses
    SOURCE_NAME: str = ""
    BASE_URL: str = ""

    def __init__(self, db_session: Optional[AsyncSession] = None):
        """Initialize the scraper with an optional database session."""
        self.db_session = db_session

    @property
    def domain(self) -> str:
        """Extract domain from BASE_URL for rate limiting."""
        return urlparse(self.BASE_URL).netloc

    @abstractmethod
    async def fetch_search_results(
        self,
        make: str = "BMW",
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[str]:
        """Fetch listing URLs from search results pages.

        Args:
            make: Vehicle make (always BMW for this project)
            model: Optional model filter (e.g., "M3", "X5")
            year_min: Minimum year filter
            year_max: Maximum year filter
            max_pages: Maximum number of search result pages to scrape

        Returns:
            List of URLs to individual vehicle detail pages
        """
        pass

    @abstractmethod
    async def fetch_vehicle_details(self, listing_url: str) -> Optional[ScrapedListing]:
        """Fetch and parse a single vehicle's details page.

        This is the second step of the two-step scraping process.
        Must extract VIN from the detail page.

        Args:
            listing_url: URL to the vehicle detail page

        Returns:
            ScrapedListing with all available vehicle data, or None if parsing fails
        """
        pass

    @abstractmethod
    def parse_listing_html(self, html: str, url: str) -> Optional[ScrapedListing]:
        """Parse HTML from a vehicle detail page into a ScrapedListing.

        This is where site-specific HTML parsing logic goes.

        Args:
            html: Raw HTML content of the page
            url: Source URL for reference

        Returns:
            ScrapedListing with parsed data, or None if parsing fails
        """
        pass

    def normalize_vin(self, vin: str) -> str:
        """Normalize VIN to uppercase and strip whitespace."""
        return vin.strip().upper()

    def normalize_price(self, price_str: str) -> Optional[float]:
        """Extract numeric price from string like '$45,999' or '45999'."""
        if not price_str:
            return None
        # Remove currency symbols, commas, and whitespace
        cleaned = "".join(c for c in price_str if c.isdigit() or c == ".")
        try:
            return float(cleaned) if cleaned else None
        except ValueError:
            return None

    def normalize_mileage(self, mileage_str: str) -> Optional[int]:
        """Extract numeric mileage from string like '45,000 mi' or '45000'."""
        if not mileage_str:
            return None
        cleaned = "".join(c for c in mileage_str if c.isdigit())
        try:
            return int(cleaned) if cleaned else None
        except ValueError:
            return None

    async def check_vin_exists(self, vin: str) -> bool:
        """Check if a VIN already exists in the database."""
        if not self.db_session:
            return False

        normalized_vin = self.normalize_vin(vin)
        result = await self.db_session.execute(
            select(CarListing).where(CarListing.vin == normalized_vin)
        )
        return result.scalar_one_or_none() is not None

    async def save_listing(self, listing: ScrapedListing) -> CarListing:
        """Save or update a listing in the database.

        If VIN already exists, add this as a new source.
        If VIN is new, create the full listing.

        Args:
            listing: Scraped listing data

        Returns:
            The saved or updated CarListing
        """
        if not self.db_session:
            raise RuntimeError("Database session not provided")

        normalized_vin = self.normalize_vin(listing.vin)

        # Check for existing listing
        result = await self.db_session.execute(
            select(CarListing).where(CarListing.vin == normalized_vin)
        )
        existing = result.scalar_one_or_none()

        if existing:
            # Add new source if from different site
            source_exists = await self.db_session.execute(
                select(ListingSource).where(
                    ListingSource.vin == normalized_vin,
                    ListingSource.source_name == listing.source_name,
                )
            )
            if not source_exists.scalar_one_or_none():
                new_source = ListingSource(
                    vin=normalized_vin,
                    source_name=listing.source_name,
                    source_url=listing.source_url,
                    source_price=listing.price,
                    last_scraped=datetime.utcnow(),
                )
                self.db_session.add(new_source)

            # Update existing listing with any new data
            if listing.price and (not existing.price or listing.price < existing.price):
                existing.price = listing.price  # Keep lowest price
            if listing.mileage and not existing.mileage:
                existing.mileage = listing.mileage
            if listing.image_urls and not existing.image_urls:
                existing.image_urls = listing.image_urls

            await self.db_session.commit()
            return existing

        # Create new listing
        car_listing = CarListing(
            vin=normalized_vin,
            model=listing.model,
            series=listing.series,
            year=listing.year,
            mileage=listing.mileage,
            price=listing.price,
            exterior_color=listing.exterior_color,
            interior_color=listing.interior_color,
            engine_code=listing.engine_code,
            package=listing.package,
            image_urls=listing.image_urls,
        )
        self.db_session.add(car_listing)

        # Add source
        source = ListingSource(
            vin=normalized_vin,
            source_name=listing.source_name,
            source_url=listing.source_url,
            source_price=listing.price,
            last_scraped=datetime.utcnow(),
        )
        self.db_session.add(source)

        await self.db_session.commit()
        await self.db_session.refresh(car_listing)
        return car_listing

    async def scrape(
        self,
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[CarListing]:
        """Main entry point: scrape listings and save to database.

        Args:
            model: Optional model filter
            year_min: Minimum year filter
            year_max: Maximum year filter
            max_pages: Maximum search result pages

        Returns:
            List of saved/updated CarListing objects
        """
        # Step 1: Get listing URLs from search results
        listing_urls = await self.fetch_search_results(
            model=model,
            year_min=year_min,
            year_max=year_max,
            max_pages=max_pages,
        )

        saved_listings = []

        # Step 2: Visit each URL to get VIN and details
        for url in listing_urls:
            scraped = await self.fetch_vehicle_details(url)
            if scraped and scraped.vin:
                saved = await self.save_listing(scraped)
                saved_listings.append(saved)

        return saved_listings
