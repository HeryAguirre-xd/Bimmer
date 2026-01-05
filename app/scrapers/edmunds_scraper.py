"""Edmunds.com scraper for BMW vehicle listings.

Edmunds is a trusted automotive research and shopping platform.
This scraper handles:
- Used car inventory search
- Vehicle detail page scraping for VIN extraction
- Bot protection via Playwright stealth mode

Note: Edmunds terminated their public API. This scraper uses web scraping
with stealth techniques to access listing data.
"""

import logging
import re
from typing import Optional
from urllib.parse import urlencode

from bs4 import BeautifulSoup
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas import ScrapedListing
from app.scrapers.base import BaseScraper
from app.scrapers.scraper_engine import ScraperEngine
from app.scrapers.utils import random_delay

logger = logging.getLogger(__name__)


class EdmundsScraper(BaseScraper):
    """Scraper for Edmunds.com BMW listings."""

    SOURCE_NAME = "Edmunds"
    BASE_URL = "https://www.edmunds.com"

    # Requires JavaScript
    REQUIRES_JAVASCRIPT = True

    # CSS selectors for Edmunds (updated for 2026 site structure)
    SEARCH_RESULTS_SELECTOR = "main, [class*='listing'], [class*='inventory']"
    LISTING_CARD_SELECTOR = "a[href*='/inventory/']"
    VEHICLE_DETAILS_SELECTOR = "[class*='vehicle'], main"

    def __init__(
        self,
        db_session: Optional[AsyncSession] = None,
        engine: Optional[ScraperEngine] = None,
        zip_code: str = "98101",
        search_radius: int = 100,
    ):
        """Initialize Edmunds scraper.

        Args:
            db_session: Database session for saving listings
            engine: Scraper engine for HTTP requests
            zip_code: ZIP code for location-based search
            search_radius: Search radius in miles
        """
        super().__init__(db_session)
        self._engine = engine
        self.zip_code = zip_code
        self.search_radius = search_radius

    async def _get_engine(self) -> ScraperEngine:
        """Get the scraper engine."""
        if self._engine:
            return self._engine
        raise RuntimeError("ScraperEngine not provided")

    def _build_search_url(
        self,
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        page: int = 1,
    ) -> str:
        """Build Edmunds search URL with parameters.

        Edmunds URL structure:
        /inventory/srp.html?make=bmw&zip=90210&radius=100&...
        """
        params = {
            "make": "bmw",
            "zip": self.zip_code,
            "radius": str(self.search_radius),
            "inventorytype": "used,cpo",  # Used and Certified Pre-Owned
        }

        if model:
            params["model"] = f"bmw-{model.lower().replace(' ', '-')}"

        if year_min:
            params["year"] = f"{year_min}-"
            if year_max:
                params["year"] = f"{year_min}-{year_max}"
        elif year_max:
            params["year"] = f"-{year_max}"

        if page > 1:
            params["pagenumber"] = str(page)

        return f"{self.BASE_URL}/inventory/srp.html?{urlencode(params)}"

    async def fetch_search_results(
        self,
        make: str = "BMW",
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[str]:
        """Fetch listing URLs from Edmunds search results."""
        engine = await self._get_engine()
        listing_urls = []

        for page in range(1, max_pages + 1):
            search_url = self._build_search_url(
                model=model,
                year_min=year_min,
                year_max=year_max,
                page=page,
            )

            logger.info(f"Fetching Edmunds search page {page}: {search_url}")

            # Use stealth mode
            html = await engine.fetch_stealth(
                search_url,
                wait_for=self.SEARCH_RESULTS_SELECTOR,
                timeout_ms=45000,
            )

            if not html:
                logger.warning(f"Failed to fetch Edmunds search page {page}")
                break

            urls = self._parse_search_results(html)

            if not urls:
                logger.info(f"No more listings found on page {page}")
                break

            listing_urls.extend(urls)
            logger.info(f"Found {len(urls)} listings on page {page}")

            await random_delay(2.0, 4.0)

        # Remove duplicates
        unique_urls = list(dict.fromkeys(listing_urls))
        logger.info(f"Total unique listing URLs found: {len(unique_urls)}")
        return unique_urls

    def _parse_search_results(self, html: str) -> list[str]:
        """Extract listing URLs from Edmunds search results HTML."""
        soup = BeautifulSoup(html, "lxml")
        urls = []

        # Find all listing cards
        listings = soup.select(self.LISTING_CARD_SELECTOR)

        for listing in listings:
            # Look for listing links
            link = listing.select_one("a[href*='/inventory/vin']")
            if not link:
                link = listing.select_one("a[href*='/used-']")

            if link:
                href = link.get("href", "")
                if href.startswith("/"):
                    href = f"{self.BASE_URL}{href}"
                urls.append(href)

        # Fallback: find all inventory links
        if not urls:
            inv_links = soup.select("a[href*='/inventory/']")
            for link in inv_links:
                href = link.get("href", "")
                if "/inventory/" in href and "/srp" not in href:
                    if href.startswith("/"):
                        href = f"{self.BASE_URL}{href}"
                    if href not in urls:
                        urls.append(href)

        return urls

    async def fetch_vehicle_details(self, listing_url: str) -> Optional[ScrapedListing]:
        """Fetch and parse a single vehicle's details page."""
        engine = await self._get_engine()

        logger.info(f"Fetching vehicle details: {listing_url}")

        html = await engine.fetch_stealth(
            listing_url,
            wait_for=self.VEHICLE_DETAILS_SELECTOR,
            timeout_ms=45000,
        )

        if not html:
            logger.warning(f"Failed to fetch details: {listing_url}")
            return None

        return self.parse_listing_html(html, listing_url)

    def parse_listing_html(self, html: str, url: str) -> Optional[ScrapedListing]:
        """Parse Edmunds vehicle details page HTML."""
        soup = BeautifulSoup(html, "lxml")

        try:
            # Extract VIN
            vin = self._extract_vin(soup)
            if not vin:
                logger.warning(f"Could not find VIN on {url}")
                return None

            # Extract title
            title = soup.select_one("h1[data-tracking='vdp-vehicle-title']")
            if not title:
                title = soup.select_one("h1")
            title_text = title.get_text(strip=True) if title else ""

            year, model = self._parse_title(title_text)
            if not year or not model:
                logger.warning(f"Could not parse year/model from: {title_text}")
                return None

            # Extract price
            price = self._extract_price(soup)

            # Extract mileage
            mileage = self._extract_mileage(soup)

            # Extract colors
            exterior_color = self._extract_spec(soup, "Exterior Color")
            interior_color = self._extract_spec(soup, "Interior Color")

            # Extract engine
            engine_code = self._extract_engine_code(soup)

            # Extract trim
            package = self._extract_spec(soup, "Trim")

            # Extract images
            image_urls = self._extract_images(soup)

            # Extract Edmunds rating if available
            edmunds_rating = self._extract_edmunds_rating(soup)

            return ScrapedListing(
                vin=self.normalize_vin(vin),
                model=model,
                series=self._get_series(model),
                year=year,
                mileage=mileage,
                price=price,
                exterior_color=exterior_color,
                interior_color=interior_color,
                engine_code=engine_code,
                package=f"{package} (Edmunds: {edmunds_rating})" if edmunds_rating else package,
                image_urls=image_urls,
                source_name=self.SOURCE_NAME,
                source_url=url,
            )

        except Exception as e:
            logger.error(f"Error parsing Edmunds listing {url}: {e}")
            return None

    def _extract_vin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract VIN from Edmunds page."""
        # Edmunds VIN selectors
        vin_selectors = [
            "[data-tracking='vin-value']",
            ".vin-value",
            "[class*='vin']",
        ]

        for selector in vin_selectors:
            elem = soup.select_one(selector)
            if elem:
                text = elem.get_text(strip=True).upper()
                match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
                if match:
                    return match.group()

        # Search in specs tables
        specs = soup.select("table td, dl dd, .specs-value")
        for spec in specs:
            text = spec.get_text(strip=True).upper()
            match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
            if match:
                return match.group()

        # Search page for BMW VIN
        page_text = soup.get_text().upper()
        matches = re.findall(r"\bW[A-HJ-NPR-Z0-9]{16}\b", page_text)
        return matches[0] if matches else None

    def _extract_price(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract price from Edmunds page."""
        price_selectors = [
            "[data-tracking='vdp-price']",
            ".price-value",
            "[class*='price']",
            ".vehicle-price",
        ]

        for selector in price_selectors:
            elem = soup.select_one(selector)
            if elem:
                price = self.normalize_price(elem.get_text(strip=True))
                if price and price > 1000:
                    return price

        return None

    def _extract_mileage(self, soup: BeautifulSoup) -> Optional[int]:
        """Extract mileage from Edmunds page."""
        mileage_selectors = [
            "[data-tracking='vdp-mileage']",
            ".mileage-value",
            "[class*='mileage']",
        ]

        for selector in mileage_selectors:
            elem = soup.select_one(selector)
            if elem:
                mileage = self.normalize_mileage(elem.get_text(strip=True))
                if mileage:
                    return mileage

        # Try specs
        mileage_spec = self._extract_spec(soup, "Mileage")
        if mileage_spec:
            return self.normalize_mileage(mileage_spec)

        return None

    def _extract_spec(self, soup: BeautifulSoup, label: str) -> Optional[str]:
        """Extract a specification value by its label."""
        # Try dt/dd pattern
        dts = soup.find_all("dt")
        for dt in dts:
            if label.lower() in dt.get_text(strip=True).lower():
                dd = dt.find_next_sibling("dd")
                if dd:
                    return dd.get_text(strip=True)

        # Try th/td pattern
        ths = soup.find_all("th")
        for th in ths:
            if label.lower() in th.get_text(strip=True).lower():
                td = th.find_next_sibling("td")
                if td:
                    return td.get_text(strip=True)

        # Try label/value pattern
        labels = soup.find_all(class_=re.compile(r"spec-label|label", re.I))
        for lbl in labels:
            if label.lower() in lbl.get_text(strip=True).lower():
                value = lbl.find_next_sibling()
                if value:
                    return value.get_text(strip=True)

        return None

    def _extract_engine_code(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract BMW engine code."""
        engine_spec = self._extract_spec(soup, "Engine")
        if engine_spec:
            match = re.search(r"\b[NSB]\d{2}[A-Z]?\b", engine_spec.upper())
            if match:
                return match.group()

        page_text = soup.get_text().upper()
        engine_codes = re.findall(r"\b[NSB]\d{2}[A-Z]?\b", page_text)
        return engine_codes[0] if engine_codes else None

    def _extract_edmunds_rating(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract Edmunds rating/review score if available."""
        rating_selectors = [
            "[data-tracking='edmunds-rating']",
            ".edmunds-rating",
            "[class*='rating']",
        ]

        for selector in rating_selectors:
            elem = soup.select_one(selector)
            if elem:
                text = elem.get_text(strip=True)
                # Look for rating pattern like "4.5/5" or "A+"
                rating_match = re.search(r"\d+\.?\d*/\d+|[A-D][+-]?", text)
                if rating_match:
                    return rating_match.group()

        return None

    def _extract_images(self, soup: BeautifulSoup) -> list[str]:
        """Extract vehicle image URLs."""
        images = []

        img_selectors = [
            "[data-tracking='vdp-gallery'] img",
            ".media-gallery img",
            "[class*='gallery'] img",
            "picture source",
        ]

        for selector in img_selectors:
            elements = soup.select(selector)
            for elem in elements:
                src = elem.get("src") or elem.get("srcset") or elem.get("data-src")
                if src:
                    if " " in src:
                        src = src.split()[0]
                    if src.startswith("//"):
                        src = f"https:{src}"
                    if not src.startswith("data:") and src not in images:
                        images.append(src)

        return images[:15]

    def _parse_title(self, title: str) -> tuple[Optional[int], Optional[str]]:
        """Parse year and model from title."""
        year_match = re.search(r"\b(19|20)\d{2}\b", title)
        year = int(year_match.group()) if year_match else None

        model = title
        if year_match:
            model = model.replace(year_match.group(), "")
        model = re.sub(r"\bBMW\b", "", model, flags=re.IGNORECASE)
        model = re.sub(r"\s+", " ", model).strip()

        return year, model if model else None

    def _get_series(self, model: str) -> Optional[str]:
        """Determine BMW series from model name."""
        model_upper = model.upper()

        series_patterns = [
            (r"\bX[1-7]\b", "X Series"),
            (r"\bM[2-8]\b", "M Series"),
            (r"\bI[3-8X]\b", "i Series"),
            (r"\bZ[1-8]\b", "Z Series"),
            (r"\b([1-8])\s*(SERIES)?", None),
        ]

        for pattern, series in series_patterns:
            match = re.search(pattern, model_upper)
            if match:
                if series:
                    return series
                digit = match.group(1) if match.lastindex else None
                if digit:
                    return f"{digit} Series"

        return None
