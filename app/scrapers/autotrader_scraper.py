"""AutoTrader.com scraper for BMW vehicle listings.

AutoTrader is a major US automotive marketplace. This scraper handles:
- Search results pagination
- Vehicle detail page scraping for VIN extraction
- Bot protection via Playwright stealth mode

Note: AutoTrader has aggressive bot protection. If you encounter 403 errors,
try reducing request frequency or using residential proxies.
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


class AutoTraderScraper(BaseScraper):
    """Scraper for AutoTrader.com BMW listings."""

    SOURCE_NAME = "AutoTrader"
    BASE_URL = "https://www.autotrader.com"

    # AutoTrader requires JavaScript rendering
    REQUIRES_JAVASCRIPT = True

    # CSS selectors for AutoTrader (updated for 2026 site structure)
    SEARCH_RESULTS_SELECTOR = "main, [class*='listing'], [class*='inventory']"
    LISTING_CARD_SELECTOR = "a[href*='/cars-for-sale/vehicledetails']"
    VEHICLE_DETAILS_SELECTOR = "[class*='vehicle'], main"

    def __init__(
        self,
        db_session: Optional[AsyncSession] = None,
        engine: Optional[ScraperEngine] = None,
        zip_code: str = "98101",
    ):
        """Initialize AutoTrader scraper.

        Args:
            db_session: Database session for saving listings
            engine: Scraper engine for HTTP requests
            zip_code: ZIP code for location-based search (default: Seattle, WA)
        """
        super().__init__(db_session)
        self._engine = engine
        self.zip_code = zip_code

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
        first_record: int = 0,
    ) -> str:
        """Build AutoTrader search URL with parameters.

        AutoTrader URL structure:
        /cars-for-sale/all-cars/bmw?zip=90210&searchRadius=100&...
        """
        params = {
            "makeCodeList": "BMW",
            "zip": self.zip_code,
            "searchRadius": "100",
            "sortBy": "derivedpriceASC",
            "numRecords": "25",
            "firstRecord": str(first_record),
        }

        if model:
            # AutoTrader uses modelCodeList parameter
            params["modelCodeList"] = model.upper()

        if year_min:
            params["startYear"] = str(year_min)

        if year_max:
            params["endYear"] = str(year_max)

        return f"{self.BASE_URL}/cars-for-sale/all-cars/bmw?{urlencode(params)}"

    async def fetch_search_results(
        self,
        make: str = "BMW",
        model: Optional[str] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        max_pages: int = 5,
    ) -> list[str]:
        """Fetch listing URLs from AutoTrader search results.

        Step 1: Scrape search pages to collect individual listing URLs.
        """
        engine = await self._get_engine()
        listing_urls = []
        records_per_page = 25

        for page in range(max_pages):
            first_record = page * records_per_page
            search_url = self._build_search_url(
                model=model,
                year_min=year_min,
                year_max=year_max,
                first_record=first_record,
            )

            logger.info(f"Fetching AutoTrader search page {page + 1}: {search_url}")

            # Use stealth mode due to bot protection
            html = await engine.fetch_stealth(
                search_url,
                wait_for=self.SEARCH_RESULTS_SELECTOR,
                timeout_ms=45000,
            )

            if not html:
                logger.warning(f"Failed to fetch AutoTrader search page {page + 1}")
                break

            urls = self._parse_search_results(html)

            if not urls:
                logger.info(f"No more listings found on page {page + 1}")
                break

            listing_urls.extend(urls)
            logger.info(f"Found {len(urls)} listings on page {page + 1}")

            # Respectful delay between pages
            await random_delay(2.0, 4.0)

        # Remove duplicates while preserving order
        seen = set()
        unique_urls = []
        for url in listing_urls:
            if url not in seen:
                seen.add(url)
                unique_urls.append(url)

        logger.info(f"Total unique listing URLs found: {len(unique_urls)}")
        return unique_urls

    def _parse_search_results(self, html: str) -> list[str]:
        """Extract listing URLs from AutoTrader search results HTML."""
        soup = BeautifulSoup(html, "lxml")
        urls = []

        # Try multiple patterns to find listing links
        patterns = [
            "a[href*='/cars-for-sale/vehicledetails']",
            "a[href*='vehicledetails']",
            "[class*='listing'] a[href*='/cars-for-sale/']",
            "[class*='inventory'] a[href]",
        ]

        for pattern in patterns:
            links = soup.select(pattern)
            for link in links:
                href = link.get("href", "")
                if "vehicledetails" in href or ("/cars-for-sale/" in href and "bmw" in href.lower()):
                    if href.startswith("/"):
                        href = f"{self.BASE_URL}{href}"
                    if href not in urls and "vehicledetails" in href:
                        urls.append(href)
            if urls:
                logger.info(f"Found {len(urls)} listings using pattern: {pattern}")
                break

        # Debug: Log page structure if no results
        if not urls:
            logger.warning(f"No listings found. Page has {len(soup.find_all('a'))} total links")
            # Log some sample links for debugging
            sample_links = soup.select("a[href*='cars-for-sale']")[:5]
            for link in sample_links:
                logger.debug(f"Sample link: {link.get('href', 'no-href')}")

        return urls

    async def fetch_vehicle_details(self, listing_url: str) -> Optional[ScrapedListing]:
        """Fetch and parse a single vehicle's details page.

        Step 2: Visit each listing URL to get VIN and full details.
        """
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
        """Parse AutoTrader vehicle details page HTML."""
        soup = BeautifulSoup(html, "lxml")

        try:
            # Extract VIN
            vin = self._extract_vin(soup)
            if not vin:
                logger.warning(f"Could not find VIN on {url}")
                return None

            # Extract title and parse year/model
            title = soup.select_one("h1[data-cmp='heading']")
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

            # Extract engine info
            engine_code = self._extract_engine_code(soup)

            # Extract package/trim
            package = self._extract_spec(soup, "Trim")

            # Extract images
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
            logger.error(f"Error parsing AutoTrader listing {url}: {e}")
            return None

    def _extract_vin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract VIN from AutoTrader page."""
        # Try VIN in specs section
        vin_patterns = [
            "[data-cmp='vin']",
            ".vin-value",
            "[class*='vin']",
        ]

        for pattern in vin_patterns:
            elem = soup.select_one(pattern)
            if elem:
                text = elem.get_text(strip=True).upper()
                match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
                if match:
                    return match.group()

        # Search in definition lists
        dts = soup.find_all("dt")
        for dt in dts:
            if "vin" in dt.get_text(strip=True).lower():
                dd = dt.find_next_sibling("dd")
                if dd:
                    text = dd.get_text(strip=True).upper()
                    match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
                    if match:
                        return match.group()

        # Search page text for BMW VIN pattern (starts with W)
        page_text = soup.get_text().upper()
        matches = re.findall(r"\bW[A-HJ-NPR-Z0-9]{16}\b", page_text)
        if matches:
            return matches[0]

        return None

    def _extract_price(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract price from AutoTrader page."""
        price_selectors = [
            "[data-cmp='firstPrice']",
            ".first-price",
            "[class*='price']",
        ]

        for selector in price_selectors:
            elem = soup.select_one(selector)
            if elem:
                price = self.normalize_price(elem.get_text(strip=True))
                if price and price > 1000:  # Sanity check
                    return price

        return None

    def _extract_mileage(self, soup: BeautifulSoup) -> Optional[int]:
        """Extract mileage from AutoTrader page."""
        mileage_selectors = [
            "[data-cmp='mileage']",
            ".mileage",
            "[class*='mileage']",
        ]

        for selector in mileage_selectors:
            elem = soup.select_one(selector)
            if elem:
                mileage = self.normalize_mileage(elem.get_text(strip=True))
                if mileage:
                    return mileage

        # Try specs table
        return self.normalize_mileage(self._extract_spec(soup, "Mileage") or "")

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

        # Try label/value spans
        labels = soup.find_all(class_=re.compile(r"label", re.I))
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

        # Search in page text
        page_text = soup.get_text().upper()
        engine_codes = re.findall(r"\b[NSB]\d{2}[A-Z]?\b", page_text)
        return engine_codes[0] if engine_codes else None

    def _extract_images(self, soup: BeautifulSoup) -> list[str]:
        """Extract vehicle image URLs."""
        images = []

        # AutoTrader image selectors
        img_selectors = [
            "[data-cmp='gallery'] img",
            ".gallery-image img",
            "[class*='gallery'] img",
            "picture source",
        ]

        for selector in img_selectors:
            elements = soup.select(selector)
            for elem in elements:
                src = elem.get("src") or elem.get("srcset") or elem.get("data-src")
                if src:
                    # Get highest resolution from srcset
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
            (r"\b[1-8]\s*(SERIES)?", None),  # Handle digit series
        ]

        for pattern, series in series_patterns:
            if re.search(pattern, model_upper):
                if series:
                    return series
                # Extract digit for numbered series
                match = re.search(r"\b([1-8])", model_upper)
                if match:
                    return f"{match.group(1)} Series"

        return None
