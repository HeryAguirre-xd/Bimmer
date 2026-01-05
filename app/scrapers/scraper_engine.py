"""Async scraper engine with httpx and Playwright support."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlparse

import httpx
from playwright.async_api import Browser, Page, async_playwright
from playwright_stealth import Stealth

from app.config import get_settings
from app.scrapers.utils import get_default_headers, random_delay, rate_limiter

settings = get_settings()
logger = logging.getLogger(__name__)


class ScraperEngine:
    """Async HTTP client with retry logic, rate limiting, and Playwright support.

    Usage:
        async with ScraperEngine() as engine:
            # For static pages
            html = await engine.fetch("https://example.com/page")

            # For JavaScript-rendered pages
            html = await engine.fetch_dynamic("https://example.com/spa", wait_for="div.results")
    """

    def __init__(
        self,
        max_retries: int = 3,
        timeout: int = 30,
        max_concurrent: int = 5,
    ):
        """Initialize the scraper engine.

        Args:
            max_retries: Maximum number of retry attempts for failed requests
            timeout: Request timeout in seconds
            max_concurrent: Maximum concurrent requests
        """
        self.max_retries = max_retries
        self.timeout = timeout
        self.max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._client: Optional[httpx.AsyncClient] = None
        self._playwright = None
        self._browser: Optional[Browser] = None

    async def __aenter__(self) -> "ScraperEngine":
        """Set up HTTP client on context manager entry."""
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=True,
            http2=False,  # Disable HTTP2 to avoid h2 dependency
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Clean up resources on context manager exit."""
        if self._client:
            await self._client.aclose()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def _get_browser(self) -> Browser:
        """Lazily initialize Playwright browser."""
        if not self._browser:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=settings.playwright_headless,
            )
        return self._browser

    def _get_domain(self, url: str) -> str:
        """Extract domain from URL for rate limiting."""
        return urlparse(url).netloc

    async def fetch(
        self,
        url: str,
        headers: Optional[dict] = None,
        retry_count: int = 0,
    ) -> Optional[str]:
        """Fetch a URL using httpx with retry logic.

        Args:
            url: URL to fetch
            headers: Optional custom headers (merged with defaults)
            retry_count: Current retry attempt (internal use)

        Returns:
            HTML content as string, or None if all retries fail
        """
        if not self._client:
            raise RuntimeError("ScraperEngine must be used as async context manager")

        domain = self._get_domain(url)

        async with self._semaphore:
            await rate_limiter.acquire(domain)

            request_headers = get_default_headers()
            if headers:
                request_headers.update(headers)

            try:
                response = await self._client.get(url, headers=request_headers)
                response.raise_for_status()
                return response.text

            except httpx.HTTPStatusError as e:
                logger.warning(f"HTTP {e.response.status_code} for {url}")

                # Retry on 5xx errors or rate limiting (429)
                if e.response.status_code in (429, 500, 502, 503, 504):
                    if retry_count < self.max_retries:
                        # Exponential backoff
                        wait_time = (2**retry_count) + (retry_count * 0.5)
                        logger.info(f"Retrying {url} in {wait_time:.1f}s (attempt {retry_count + 1})")
                        await asyncio.sleep(wait_time)
                        return await self.fetch(url, headers, retry_count + 1)

                return None

            except httpx.RequestError as e:
                logger.error(f"Request failed for {url}: {e}")

                if retry_count < self.max_retries:
                    wait_time = (2**retry_count) + (retry_count * 0.5)
                    await asyncio.sleep(wait_time)
                    return await self.fetch(url, headers, retry_count + 1)

                return None

    async def fetch_dynamic(
        self,
        url: str,
        wait_for: str,
        timeout_ms: int = 30000,
        use_stealth: bool = False,
    ) -> Optional[str]:
        """Fetch a JavaScript-rendered page using Playwright.

        Uses "wait for selector" with fallback to just waiting for page load.

        Args:
            url: URL to fetch
            wait_for: CSS selector to wait for before considering page loaded
            timeout_ms: Maximum time to wait for selector in milliseconds
            use_stealth: If True, apply stealth techniques to evade bot detection

        Returns:
            Rendered HTML content, or None if fetch fails
        """
        domain = self._get_domain(url)

        async with self._semaphore:
            await rate_limiter.acquire(domain)

            try:
                browser = await self._get_browser()
                
                context = await browser.new_context(
                    user_agent=get_default_headers()["User-Agent"],
                    viewport={"width": 1920, "height": 1080},
                    locale="en-US",
                    timezone_id="America/New_York",
                )

                page: Page = await context.new_page()

                # Apply stealth techniques if requested (for Cloudflare, etc.)
                if use_stealth:
                    stealth = Stealth()
                    await stealth.apply_stealth_async(page)

                try:
                    # Navigate to the page
                    await page.goto(url, wait_until="networkidle", timeout=timeout_ms)

                    # Try to wait for the specific selector, but don't fail if not found
                    try:
                        await page.wait_for_selector(wait_for, timeout=10000)
                    except Exception:
                        # Selector not found, try fallback selectors
                        logger.warning(f"Primary selector '{wait_for}' not found, trying fallbacks...")
                        fallback_selectors = [
                            "main",
                            "[class*='listing']",
                            "[class*='result']",
                            "[class*='inventory']",
                            "[class*='vehicle']",
                            "article",
                            ".container",
                            "body",
                        ]
                        for fallback in fallback_selectors:
                            try:
                                await page.wait_for_selector(fallback, timeout=3000)
                                logger.info(f"Found fallback selector: {fallback}")
                                break
                            except Exception:
                                continue

                    # Wait a bit more for dynamic content
                    await random_delay(2.0, 3.0)

                    content = await page.content()
                    
                    # Log page info for debugging
                    title = await page.title()
                    logger.info(f"Page loaded: '{title}' ({len(content)} bytes)")
                    
                    return content

                finally:
                    await page.close()
                    await context.close()

            except Exception as e:
                logger.error(f"Playwright fetch failed for {url}: {e}")
                return None

    async def fetch_stealth(
        self,
        url: str,
        wait_for: str,
        timeout_ms: int = 30000,
    ) -> Optional[str]:
        """Fetch a page with full stealth mode for bot-protected sites.

        Wrapper around fetch_dynamic with stealth enabled.
        Use this for sites like CarGurus, AutoTrader that have Cloudflare protection.

        Args:
            url: URL to fetch
            wait_for: CSS selector to wait for before considering page loaded
            timeout_ms: Maximum time to wait for selector in milliseconds

        Returns:
            Rendered HTML content, or None if fetch fails
        """
        return await self.fetch_dynamic(
            url=url,
            wait_for=wait_for,
            timeout_ms=timeout_ms,
            use_stealth=True,
        )

    async def fetch_many(
        self,
        urls: list[str],
        dynamic: bool = False,
        wait_for: Optional[str] = None,
    ) -> list[tuple[str, Optional[str]]]:
        """Fetch multiple URLs concurrently.

        Args:
            urls: List of URLs to fetch
            dynamic: If True, use Playwright for JavaScript rendering
            wait_for: CSS selector for dynamic pages (required if dynamic=True)

        Returns:
            List of (url, html) tuples
        """
        if dynamic and not wait_for:
            raise ValueError("wait_for selector required for dynamic fetching")

        async def fetch_one(url: str) -> tuple[str, Optional[str]]:
            if dynamic:
                html = await self.fetch_dynamic(url, wait_for)
            else:
                html = await self.fetch(url)
            return (url, html)

        tasks = [fetch_one(url) for url in urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Filter out exceptions and return valid results
        return [
            r if isinstance(r, tuple) else (urls[i], None)
            for i, r in enumerate(results)
        ]


@asynccontextmanager
async def get_scraper_engine():
    """Convenience context manager for getting a ScraperEngine instance."""
    engine = ScraperEngine(
        max_retries=3,
        timeout=settings.request_timeout,
        max_concurrent=settings.max_concurrent_requests,
    )
    async with engine:
        yield engine
