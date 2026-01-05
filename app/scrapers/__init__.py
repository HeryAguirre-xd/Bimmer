"""Scraper modules for BMW vehicle aggregation."""

from app.scrapers.base import BaseScraper
from app.scrapers.scraper_engine import ScraperEngine, get_scraper_engine
from app.scrapers.autotrader_scraper import AutoTraderScraper
from app.scrapers.cargurus_scraper import CarGurusScraper
from app.scrapers.edmunds_scraper import EdmundsScraper

__all__ = [
    "BaseScraper",
    "ScraperEngine",
    "get_scraper_engine",
    "AutoTraderScraper",
    "CarGurusScraper",
    "EdmundsScraper",
]
