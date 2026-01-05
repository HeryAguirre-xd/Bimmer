"""Sample scraper template demonstrating the two-step scraping pattern.

This is a template implementation showing how to:
1. Fetch search results to get listing URLs
2. Visit each listing URL to extract VIN and vehicle details
3. Parse site-specific HTML using BeautifulSoup
4. Handle both static and dynamic (JavaScript-rendered) pages

To create a scraper for a specific site (e.g., AutoTrader, CarGurus):
1. Copy this file and rename it (e.g., autotrader_scraper.py)
2. Update SOURCE_NAME and BASE_URL
3. Implement the site-specific parsing logic in parse_listing_html()
4. Adjust search URL construction in fetch_search_results()
"""

import logging
import re
from typing import Optional

from bs4 import BeautifulSoup
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas import ScrapedListing
from app.scrapers.base import BaseScraper
from app.scrapers.scraper_engine import ScraperEngine, get_scraper_engine
from app.scrapers.utils import random_delay

logger = logging.getLogger(__name__)


class SampleScraper(BaseScraper):
    """Sample scraper implementation for demonstration purposes.

    This scraper demonstrates the patterns you'd use for real sites.
    The HTML selectors shown are examples - you'll need to inspect
    the actual target site to find the correct selectors.
    """

    SOURCE_NAME = "SampleSite"
    BASE_URL = "https://example-car-site.com"

    # Set to True if the site requires JavaScript rendering
    REQUIRES_JAVASCRIPT = False

    # CSS selector to wait for on dynamic pages
    DYNAMIC_WAIT_SELECTOR = "div.vehicle-listing"

    def __init__(
        self,
        db_session: Optional[AsyncSession] = None,
        engine: Optional[ScraperEngine] = None,
    ):
        """Initialize with optional database session and scraper engine."""
        super().__init__(db_session)
        self._engine = engine

    async def _get_engine(self) -> ScraperEngine:
        """Get or create the scraper engine."""
        if self._engine:
            return self._engine
        # Note: Caller should use context manager for proper cleanup
        raise RuntimeError(
            "ScraperEngine not provided. Use 'async with SampleScraper(engine=engine)'"
        )

    async def fetch_search_results(
        self,
        make: str = "BMW",
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[str]:
        """Fetch listing URLs from search results.

        Step 1 of the two-step scraping process.
        """
        engine = await self._get_engine()
        listing_urls = []

        for page in range(1, max_pages + 1):
            # Construct search URL with filters
            # NOTE: Adjust URL structure for your target site
            search_url = self._build_search_url(make, model, year_min, year_max, page)
            logger.info(f"Fetching search page {page}: {search_url}")

            if self.REQUIRES_JAVASCRIPT:
                html = await engine.fetch_dynamic(
                    search_url,
                    wait_for=self.DYNAMIC_WAIT_SELECTOR,
                )
            else:
                html = await engine.fetch(search_url)

            if not html:
                logger.warning(f"Failed to fetch search page {page}")
                break

            # Parse search results to extract listing URLs
            urls = self._parse_search_results(html)

            if not urls:
                logger.info(f"No more listings found on page {page}")
                break

            listing_urls.extend(urls)

            # Respectful delay between pages
            await random_delay()

        logger.info(f"Found {len(listing_urls)} listing URLs")
        return listing_urls

    def _build_search_url(
        self,
        make: str,
        model: Optional[str],
        year_min: Optional[int],
        year_max: Optional[int],
        page: int,
    ) -> str:
        """Build search URL with query parameters.

        NOTE: This is site-specific. Adjust for your target site.
        """
        # Example URL structure - adjust for actual site
        params = [f"make={make}"]

        if model:
            params.append(f"model={model}")
        if year_min:
            params.append(f"yearMin={year_min}")
        if year_max:
            params.append(f"yearMax={year_max}")

        params.append(f"page={page}")

        return f"{self.BASE_URL}/search?{'&'.join(params)}"

    def _parse_search_results(self, html: str) -> list[str]:
        """Extract listing URLs from search results HTML.

        NOTE: CSS selectors are examples - adjust for actual site.
        """
        soup = BeautifulSoup(html, "lxml")
        urls = []

        # Example: Find all listing cards and extract links
        # Adjust selectors based on actual site structure
        listings = soup.select("div.listing-card a.listing-link")

        for link in listings:
            href = link.get("href")
            if href:
                # Handle relative URLs
                if href.startswith("/"):
                    href = f"{self.BASE_URL}{href}"
                urls.append(href)

        return urls

    async def fetch_vehicle_details(self, listing_url: str) -> Optional[ScrapedListing]:
        """Fetch and parse a single vehicle's details page.

        Step 2 of the two-step scraping process.
        This is where we get the VIN (usually not shown in search results).
        """
        engine = await self._get_engine()

        if self.REQUIRES_JAVASCRIPT:
            html = await engine.fetch_dynamic(
                listing_url,
                wait_for="div.vehicle-details",  # Adjust selector
            )
        else:
            html = await engine.fetch(listing_url)

        if not html:
            logger.warning(f"Failed to fetch details: {listing_url}")
            return None

        return self.parse_listing_html(html, listing_url)

    def parse_listing_html(self, html: str, url: str) -> Optional[ScrapedListing]:
        """Parse vehicle details from HTML.

        This is where all the site-specific parsing logic goes.
        CSS selectors are examples - inspect your target site for actual selectors.
        """
        soup = BeautifulSoup(html, "lxml")

        try:
            # Extract VIN - CRITICAL: Without VIN, we can't deduplicate
            # VIN is often in a table, hidden field, or specific div
            vin = self._extract_vin(soup)
            if not vin:
                logger.warning(f"Could not find VIN on {url}")
                return None

            # Extract title (usually contains year, make, model)
            title = soup.select_one("h1.vehicle-title")
            title_text = title.get_text(strip=True) if title else ""

            # Parse year and model from title
            year, model = self._parse_title(title_text)
            if not year or not model:
                logger.warning(f"Could not parse year/model from: {title_text}")
                return None

            # Extract price
            price_elem = soup.select_one("span.price")
            price = self.normalize_price(
                price_elem.get_text(strip=True) if price_elem else ""
            )

            # Extract mileage
            mileage_elem = soup.select_one("span.mileage")
            mileage = self.normalize_mileage(
                mileage_elem.get_text(strip=True) if mileage_elem else ""
            )

            # Extract colors
            exterior_color = self._extract_spec(soup, "Exterior Color")
            interior_color = self._extract_spec(soup, "Interior Color")

            # Extract engine code (BMW-specific, e.g., "B58", "S55")
            engine_code = self._extract_engine_code(soup)

            # Extract package info (e.g., "M-Sport", "Executive Package")
            package = self._extract_spec(soup, "Package")

            # Extract image URLs
            image_urls = self._extract_images(soup)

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
                package=package,
                image_urls=image_urls,
                source_name=self.SOURCE_NAME,
                source_url=url,
            )

        except Exception as e:
            logger.error(f"Error parsing {url}: {e}")
            return None

    def _extract_vin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract VIN from various possible locations.

        VIN is a 17-character alphanumeric code.
        Sites hide it in different places - check multiple locations.
        """
        # Try common VIN locations

        # 1. Look for explicit VIN label
        vin_elem = soup.select_one('[data-testid="vin"], .vin-number, #vin')
        if vin_elem:
            text = vin_elem.get_text(strip=True)
            # Extract just the VIN (17 chars, alphanumeric)
            match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text.upper())
            if match:
                return match.group()

        # 2. Look in specifications table
        specs_table = soup.select("table.specs tr, dl.specs dt, dl.specs dd")
        for elem in specs_table:
            text = elem.get_text(strip=True).upper()
            if "VIN" in text:
                match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
                if match:
                    return match.group()

        # 3. Search entire page for VIN pattern (last resort)
        page_text = soup.get_text().upper()
        matches = re.findall(r"\b[A-HJ-NPR-Z0-9]{17}\b", page_text)
        if matches:
            # Return first match that starts with W (BMW VINs start with W)
            for m in matches:
                if m.startswith("W"):
                    return m
            return matches[0]

        return None

    def _parse_title(self, title: str) -> tuple[Optional[int], Optional[str]]:
        """Parse year and model from title like '2023 BMW M3 Competition'."""
        # Find 4-digit year
        year_match = re.search(r"\b(19|20)\d{2}\b", title)
        year = int(year_match.group()) if year_match else None

        # Extract model - remove year, "BMW", and clean up
        model = title
        if year_match:
            model = model.replace(year_match.group(), "")
        model = re.sub(r"\bBMW\b", "", model, flags=re.IGNORECASE)
        model = " ".join(model.split())  # Normalize whitespace

        return year, model.strip() if model else None

    def _extract_spec(self, soup: BeautifulSoup, label: str) -> Optional[str]:
        """Extract a specification value by its label.

        Works with common patterns like:
        - <dt>Label</dt><dd>Value</dd>
        - <th>Label</th><td>Value</td>
        - <span class="label">Label</span><span class="value">Value</span>
        """
        # Try definition list pattern
        dt_elements = soup.find_all("dt")
        for dt in dt_elements:
            if label.lower() in dt.get_text(strip=True).lower():
                dd = dt.find_next_sibling("dd")
                if dd:
                    return dd.get_text(strip=True)

        # Try table pattern
        th_elements = soup.find_all("th")
        for th in th_elements:
            if label.lower() in th.get_text(strip=True).lower():
                td = th.find_next_sibling("td")
                if td:
                    return td.get_text(strip=True)

        return None

    def _extract_engine_code(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract BMW engine code from specs.

        Common BMW engine codes: N54, N55, B58, S55, S58, N63, S63, etc.
        """
        # Look in engine specifications
        engine_spec = self._extract_spec(soup, "Engine")
        if engine_spec:
            # Match common BMW engine code patterns
            match = re.search(r"\b[NSB]\d{2}[A-Z]?\b", engine_spec.upper())
            if match:
                return match.group()

        # Search page for engine code pattern
        page_text = soup.get_text().upper()
        matches = re.findall(r"\b[NSB]\d{2}[A-Z]?\b", page_text)
        return matches[0] if matches else None

    def _extract_images(self, soup: BeautifulSoup) -> list[str]:
        """Extract vehicle image URLs."""
        images = []

        # Try various image containers
        img_elements = soup.select(
            "div.gallery img, div.photos img, "
            "[data-gallery] img, .vehicle-images img"
        )

        for img in img_elements:
            # Try src, data-src (lazy loading), or srcset
            src = img.get("src") or img.get("data-src")
            if src and not src.startswith("data:"):  # Skip base64 placeholders
                if src.startswith("/"):
                    src = f"{self.BASE_URL}{src}"
                images.append(src)

        return images[:10]  # Limit to 10 images

    def _get_series(self, model: str) -> Optional[str]:
        """Determine BMW series from model name."""
        model_upper = model.upper()

        series_map = {
            "1": "1 Series",
            "2": "2 Series",
            "3": "3 Series",
            "4": "4 Series",
            "5": "5 Series",
            "6": "6 Series",
            "7": "7 Series",
            "8": "8 Series",
            "X1": "X Series",
            "X2": "X Series",
            "X3": "X Series",
            "X4": "X Series",
            "X5": "X Series",
            "X6": "X Series",
            "X7": "X Series",
            "Z4": "Z Series",
            "I3": "i Series",
            "I4": "i Series",
            "I5": "i Series",
            "I7": "i Series",
            "IX": "iX Series",
            "M2": "M Series",
            "M3": "M Series",
            "M4": "M Series",
            "M5": "M Series",
            "M8": "M Series",
        }

        for key, series in series_map.items():
            if key in model_upper:
                return series

        return None


async def run_sample_scraper():
    """Example usage of the SampleScraper."""
    from app.database import async_session_maker

    async with get_scraper_engine() as engine:
        async with async_session_maker() as session:
            scraper = SampleScraper(db_session=session, engine=engine)

            # Verify scraper is properly initialized
            print(f"Scraper initialized: {scraper.SOURCE_NAME}")
            print(f"Base URL: {scraper.BASE_URL}")

            # This would fail with the sample site, but shows the pattern:
            # listings = await scraper.scrape(model="M3", year_min=2020, max_pages=2)
            # print(f"Scraped {len(listings)} listings")

            print("\nTo use real scrapers, see:")
            print("- AutoTraderScraper (app.scrapers.autotrader_scraper)")
            print("- CarGurusScraper (app.scrapers.cargurus_scraper)")
            print("- EdmundsScraper (app.scrapers.edmunds_scraper)")
