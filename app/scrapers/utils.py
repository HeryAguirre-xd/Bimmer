"""Anti-detection utilities for web scraping."""

import asyncio
import random
from typing import Optional

from app.config import get_settings

settings = get_settings()

# Realistic User-Agent strings from modern browsers
USER_AGENTS = [
    # Chrome on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    # Chrome on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    # Firefox on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) Gecko/20100101 Firefox/120.0",
    # Firefox on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:121.0) Gecko/20100101 Firefox/121.0",
    # Safari on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    # Edge on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
]


def get_random_user_agent() -> str:
    """Return a random User-Agent string."""
    return random.choice(USER_AGENTS)


def get_default_headers(user_agent: Optional[str] = None) -> dict[str, str]:
    """Get default headers that mimic a real browser."""
    return {
        "User-Agent": user_agent or get_random_user_agent(),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
    }


async def random_delay(
    min_delay: Optional[float] = None,
    max_delay: Optional[float] = None,
) -> None:
    """Sleep for a random duration to appear more human-like."""
    min_d = min_delay if min_delay is not None else settings.scrape_delay_min
    max_d = max_delay if max_delay is not None else settings.scrape_delay_max
    delay = random.uniform(min_d, max_d)
    await asyncio.sleep(delay)


class RateLimiter:
    """Per-domain rate limiter to prevent overwhelming servers."""

    def __init__(self, requests_per_second: float = 1.0):
        self._requests_per_second = requests_per_second
        self._min_interval = 1.0 / requests_per_second
        self._last_request: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, domain: str) -> None:
        """Wait until it's safe to make a request to the given domain."""
        async with self._lock:
            import time

            now = time.monotonic()
            last = self._last_request.get(domain, 0)
            elapsed = now - last

            if elapsed < self._min_interval:
                wait_time = self._min_interval - elapsed
                # Add jitter to avoid predictable patterns
                jitter = random.uniform(0, 0.5)
                await asyncio.sleep(wait_time + jitter)

            self._last_request[domain] = time.monotonic()


# Global rate limiter instance
rate_limiter = RateLimiter(requests_per_second=0.5)  # 1 request per 2 seconds
