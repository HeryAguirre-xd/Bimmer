"""FastAPI application entry point for BimmerScraper."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, Request, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app import __version__
from app.api import listings_router
from app.config import get_settings
from app.database import engine, Base, async_session_maker
from app.models import CarListing, ListingSource

settings = get_settings()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Paths
BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

# Templates
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Scheduler
scheduler = AsyncIOScheduler()
last_scrape_time: Optional[datetime] = None
scrape_in_progress = False


async def run_all_scrapers():
    """Run all scrapers to fetch BMW listings."""
    global last_scrape_time, scrape_in_progress

    if scrape_in_progress:
        logger.warning("Scrape already in progress, skipping...")
        return {"status": "skipped", "reason": "Already in progress"}

    scrape_in_progress = True
    total_scraped = 0

    try:
        from app.scrapers import AutoTraderScraper, CarGurusScraper, EdmundsScraper
        from app.scrapers.scraper_engine import get_scraper_engine

        logger.info("Starting scheduled scrape of all sources...")

        async with get_scraper_engine() as engine:
            async with async_session_maker() as session:
                scrapers = [
                    ("AutoTrader", AutoTraderScraper(db_session=session, engine=engine)),
                    ("CarGurus", CarGurusScraper(db_session=session, engine=engine)),
                    ("Edmunds", EdmundsScraper(db_session=session, engine=engine)),
                ]

                for name, scraper in scrapers:
                    try:
                        logger.info(f"Running {name} scraper...")
                        # Scrape popular BMW models
                        for model in ["M3", "M4", "X5", "330i", "M5"]:
                            try:
                                listings = await scraper.scrape(
                                    model=model,
                                    year_min=2018,
                                    max_pages=2,
                                )
                                total_scraped += len(listings)
                                logger.info(f"{name}: Found {len(listings)} {model} listings")
                            except Exception as e:
                                logger.error(f"{name} error scraping {model}: {e}")
                                continue
                    except Exception as e:
                        logger.error(f"{name} scraper failed: {e}")
                        continue

        last_scrape_time = datetime.now()
        logger.info(f"Scrape complete! Total: {total_scraped} listings")
        return {"status": "success", "total_scraped": total_scraped}

    except Exception as e:
        logger.error(f"Scraping failed: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        scrape_in_progress = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup/shutdown events."""
    # Startup - Create database tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables created successfully!")

    # Start scheduler for daily scraping at 6 AM
    scheduler.add_job(
        run_all_scrapers,
        CronTrigger(hour=6, minute=0),  # Run at 6:00 AM daily
        id="daily_scrape",
        name="Daily BMW Scraper",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("Scheduler started - daily scraping at 6:00 AM")

    yield

    # Shutdown
    scheduler.shutdown()
    await engine.dispose()


app = FastAPI(
    title="BimmerScraper",
    description="BMW Vehicle Aggregation Platform",
    version=__version__,
    lifespan=lifespan,
)

# Mount static files
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routers
app.include_router(listings_router, prefix="/api/v1")


@app.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    page: int = Query(1, ge=1),
    model: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    price_max: Optional[float] = None,
    sort_by: str = "price",
):
    """Render the main dashboard page."""
    limit = 12  # Items per page

    async with async_session_maker() as session:
        # Build query with filters
        query = select(CarListing).options(selectinload(CarListing.sources))

        if model:
            query = query.where(CarListing.model.ilike(f"%{model}%"))
        if year_min:
            query = query.where(CarListing.year >= year_min)
        if year_max:
            query = query.where(CarListing.year <= year_max)
        if price_max:
            query = query.where(CarListing.price <= price_max)

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await session.execute(count_query)
        total = total_result.scalar() or 0

        # Apply sorting
        sort_column = getattr(CarListing, sort_by, CarListing.price)
        query = query.order_by(sort_column.asc().nulls_last())

        # Apply pagination
        offset = (page - 1) * limit
        query = query.offset(offset).limit(limit)

        # Execute query
        result = await session.execute(query)
        listings = result.scalars().all()

        # Get stats
        stats_result = await session.execute(
            select(
                func.count(CarListing.vin),
                func.min(CarListing.price),
                func.max(CarListing.price),
                func.avg(CarListing.price),
                func.min(CarListing.year),
                func.max(CarListing.year),
            )
        )
        stats_row = stats_result.one()

        stats = {
            "total_listings": stats_row[0] or 0,
            "price": {
                "min": stats_row[1],
                "max": stats_row[2],
                "avg": stats_row[3],
            },
            "years": {
                "min": stats_row[4],
                "max": stats_row[5],
            },
            "by_series": {},
        }

    total_pages = (total + limit - 1) // limit if total > 0 else 0

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "listings": listings,
            "stats": stats,
            "page": page,
            "total_pages": total_pages,
            "last_scrape": last_scrape_time.strftime("%Y-%m-%d %H:%M") if last_scrape_time else None,
            "scheduler_running": scheduler.running,
        },
    )


@app.post("/api/scrape")
async def trigger_scrape(
    background: bool = Query(False, description="Run in background"),
):
    """Manually trigger the scraper."""
    global scrape_in_progress

    if scrape_in_progress:
        return {"status": "error", "detail": "Scrape already in progress"}

    # Run scraping synchronously (wait for results)
    result = await run_all_scrapers()

    return {
        "status": result.get("status", "completed"),
        "total_scraped": result.get("total_scraped", 0),
        "message": f"Scraping complete! Found {result.get('total_scraped', 0)} listings.",
    }


@app.get("/api/scrape/status")
async def scrape_status():
    """Get current scrape status."""
    return {
        "in_progress": scrape_in_progress,
        "last_scrape": last_scrape_time.isoformat() if last_scrape_time else None,
        "scheduler_running": scheduler.running,
        "next_run": str(scheduler.get_job("daily_scrape").next_run_time) if scheduler.get_job("daily_scrape") else None,
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "scheduler": "running" if scheduler.running else "stopped"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.debug,
    )
