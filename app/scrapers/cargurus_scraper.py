"""CarGurus.com scraper for BMW vehicle listings.

CarGurus is a major US automotive marketplace with deal ratings.
This scraper handles:
- Search results with pagination
- Vehicle detail page scraping for VIN extraction
- Heavy bot protection via Cloudflare (requires stealth mode)

Note: CarGurus has very aggressive Cloudflare protection.
If you get 403 errors, you may need to:
1. Use residential proxies
2. Reduce request frequency significantly
3. Consider using their public API for make/model data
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


class CarGurusScraper(BaseScraper):
    """Scraper for CarGurus.com BMW listings."""

    SOURCE_NAME = "CarGurus"
    BASE_URL = "https://www.cargurus.com"

    # CarGurus uses "m3" as BMW's internal make ID
    BMW_MAKE_ID = "m3"

    # Requires JavaScript and stealth
    REQUIRES_JAVASCRIPT = True

    # CSS selectors for CarGurus (updated for 2026 site structure)
    SEARCH_RESULTS_SELECTOR = "main, [class*='listing'], [class*='result']"
    LISTING_CARD_SELECTOR = "a[href*='/Cars/'][href*='listing']"
    VEHICLE_DETAILS_SELECTOR = "[class*='vehicle'], main"

    def __init__(
        self,
        db_session: Optional[AsyncSession] = None,
        engine: Optional[ScraperEngine] = None,
        zip_code: str = "98101",
        search_radius: int = 100,
    ):
        """Initialize CarGurus scraper.

        Args:
            db_session: Database session for saving listings
            engine: Scraper engine for HTTP requests
            zip_code: ZIP code for location-based search
            search_radius: Search radius in miles (10, 25, 50, 75, 100, 150, 200, 500)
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
        """Build CarGurus search URL with parameters.

        CarGurus URL structure uses their internal entity IDs and complex parameters.
        """
        # Base search parameters
        params = {
            "zip": self.zip_code,
            "showNegotiable": "true",
            "sortDir": "ASC",
            "sortType": "DEAL_SCORE",  # Sort by deal rating
            "distance": str(self.search_radius),
            "sourceContext": "carGurusHomePageModel",
            "entitySelectingHelper.selectedEntity": self.BMW_MAKE_ID,
        }

        if year_min:
            params["minYear"] = str(year_min)

        if year_max:
            params["maxYear"] = str(year_max)

        if page > 1:
            params["offset"] = str((page - 1) * 15)  # 15 results per page

        # Model filtering - CarGurus uses model IDs
        # Common BMW model IDs: d2 (3 Series), d166 (M3), d7 (5 Series), etc.
        # For simplicity, we'll filter after fetching
        if model:
            # Store model for post-fetch filtering
            self._filter_model = model.upper()

        base_path = "/Cars/inventorylisting/viewDetailsFilterViewInventoryListing.action"
        return f"{self.BASE_URL}{base_path}?{urlencode(params)}"

    async def fetch_search_results(
        self,
        make: str = "BMW",
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[str]:
        """Fetch listing URLs from CarGurus search results."""
        engine = await self._get_engine()
        listing_urls = []
        self._filter_model = model.upper() if model else None

        for page in range(1, max_pages + 1):
            search_url = self._build_search_url(
                model=model,
                year_min=year_min,
                year_max=year_max,
                page=page,
            )

            logger.info(f"Fetching CarGurus search page {page}: {search_url}")

            # Use stealth mode - CarGurus has heavy Cloudflare protection
            html = await engine.fetch_stealth(
                search_url,
                wait_for=self.SEARCH_RESULTS_SELECTOR,
                timeout_ms=60000,  # Longer timeout for Cloudflare
            )

            if not html:
                logger.warning(f"Failed to fetch CarGurus search page {page}")
                # Check if we're being blocked
                if page == 1:
                    logger.error("CarGurus may be blocking requests. Try using proxies.")
                break

            urls = self._parse_search_results(html)

            if not urls:
                logger.info(f"No more listings found on page {page}")
                break

            listing_urls.extend(urls)
            logger.info(f"Found {len(urls)} listings on page {page}")

            # Longer delay for CarGurus due to aggressive rate limiting
            await random_delay(3.0, 6.0)

        # Remove duplicates
        unique_urls = list(dict.fromkeys(listing_urls))
        logger.info(f"Total unique listing URLs found: {len(unique_urls)}")
        return unique_urls

    def _parse_search_results(self, html: str) -> list[str]:
        """Extract listing URLs from CarGurus search results HTML."""
        soup = BeautifulSoup(html, "lxml")
        urls = []

        # Try multiple patterns to find listing links
        patterns = [
            "a[href*='/listing/']",
            "a[href*='listingId']",
            "a[href*='vdp.action']",
            "a[href*='/Cars/'][href*='inventorylisting']",
            "[class*='listing'] a[href]",
            "[class*='result'] a[href*='/Cars/']",
        ]

        for pattern in patterns:
            links = soup.select(pattern)
            for link in links:
                href = link.get("href", "")
                
                # Filter by model if specified
                if self._filter_model:
                    text = link.get_text() or ""
                    parent_text = link.parent.get_text() if link.parent else ""
                    if self._filter_model not in text.upper() and self._filter_model not in parent_text.upper():
                        continue

                # Validate it's a listing URL
                if any(x in href for x in ['/listing/', 'listingId', 'vdp.action', 'vehicledetail']):
                    if href.startswith("/"):
                        href = f"{self.BASE_URL}{href}"
                    if href not in urls:
                        urls.append(href)
            
            if urls:
                logger.info(f"Found {len(urls)} listings using pattern: {pattern}")
                break

        # Debug: Log page structure if no results
        if not urls:
            logger.warning(f"No listings found. Page has {len(soup.find_all('a'))} total links")
            # Check for blocking page indicators
            page_text = soup.get_text().lower()
            if "blocked" in page_text or "captcha" in page_text or "security" in page_text:
                logger.error("Page appears to be blocked by anti-bot protection")

        return urls

    async def fetch_vehicle_details(self, listing_url: str) -> Optional[ScrapedListing]:
        """Fetch and parse a single vehicle's details page."""
        engine = await self._get_engine()

        logger.info(f"Fetching vehicle details: {listing_url}")

        html = await engine.fetch_stealth(
            listing_url,
            wait_for=self.VEHICLE_DETAILS_SELECTOR,
            timeout_ms=60000,
        )

        if not html:
            logger.warning(f"Failed to fetch details: {listing_url}")
            return None

        return self.parse_listing_html(html, listing_url)

    def parse_listing_html(self, html: str, url: str) -> Optional[ScrapedListing]:
        """Parse CarGurus vehicle details page HTML."""
        soup = BeautifulSoup(html, "lxml")

        try:
            # Extract VIN
            vin = self._extract_vin(soup)
            if not vin:
                logger.warning(f"Could not find VIN on {url}")
                return None

            # Extract title
            title = soup.select_one("h1[data-cg-ft='vdp-listing-title']")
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
            exterior_color = self._extract_spec(soup, "Exterior color")
            interior_color = self._extract_spec(soup, "Interior color")

            # Extract engine
            engine_code = self._extract_engine_code(soup)

            # Extract trim/package
            package = self._extract_spec(soup, "Trim")

            # Extract images
            image_urls = self._extract_images(soup)

            # Extract deal rating (CarGurus specific)
            deal_rating = self._extract_deal_rating(soup)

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
                package=f"{package} ({deal_rating})" if deal_rating else package,
                image_urls=image_urls,
                source_name=self.SOURCE_NAME,
                source_url=url,
            )

        except Exception as e:
            logger.error(f"Error parsing CarGurus listing {url}: {e}")
            return None

    def _extract_vin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract VIN from CarGurus page."""
        # CarGurus VIN selectors
        vin_selectors = [
            "[data-cg-ft='vdp-vin']",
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

        # Search in specifications
        specs = soup.select("[data-cg-ft='vdp-specs'] dd, [data-cg-ft='vdp-specs'] td")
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
        """Extract price from CarGurus page."""
        price_selectors = [
            "[data-cg-ft='vdp-price']",
            ".price",
            "[class*='price']",
        ]

        for selector in price_selectors:
            elem = soup.select_one(selector)
            if elem:
                price = self.normalize_price(elem.get_text(strip=True))
                if price and price > 1000:
                    return price

        return None

    def _extract_mileage(self, soup: BeautifulSoup) -> Optional[int]:
        """Extract mileage from CarGurus page."""
        mileage = self._extract_spec(soup, "Mileage")
        if mileage:
            return self.normalize_mileage(mileage)

        # Try odometer
        odometer = self._extract_spec(soup, "Odometer")
        if odometer:
            return self.normalize_mileage(odometer)

        return None

    def _extract_spec(self, soup: BeautifulSoup, label: str) -> Optional[str]:
        """Extract a specification value by its label."""
        # Try CarGurus specs section
        specs_section = soup.select_one("[data-cg-ft='vdp-specs']")
        if specs_section:
            rows = specs_section.select("tr, dl")
            for row in rows:
                row_text = row.get_text(strip=True).lower()
                if label.lower() in row_text:
                    # Find the value
                    cells = row.select("td, dd")
                    if len(cells) >= 2:
                        return cells[1].get_text(strip=True)
                    elif cells:
                        return cells[0].get_text(strip=True)

        # Fallback to generic search
        dts = soup.find_all("dt")
        for dt in dts:
            if label.lower() in dt.get_text(strip=True).lower():
                dd = dt.find_next_sibling("dd")
                if dd:
                    return dd.get_text(strip=True)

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

    def _extract_deal_rating(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract CarGurus deal rating."""
        deal_selectors = [
            "[data-cg-ft='vdp-deal-rating']",
            ".deal-rating",
            "[class*='deal']",
        ]

        for selector in deal_selectors:
            elem = soup.select_one(selector)
            if elem:
                text = elem.get_text(strip=True)
                if "deal" in text.lower():
                    return text

        return None

    def _extract_images(self, soup: BeautifulSoup) -> list[str]:
        """Extract vehicle image URLs."""
        images = []

        img_selectors = [
            "[data-cg-ft='vdp-gallery'] img",
            ".gallery img",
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
