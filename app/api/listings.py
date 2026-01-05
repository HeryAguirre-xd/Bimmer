"""API endpoints for BMW vehicle listings."""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import CarListing
from app.schemas import CarListingListResponse, CarListingResponse

router = APIRouter(prefix="/listings", tags=["listings"])


@router.get("", response_model=CarListingListResponse)
async def get_listings(
    db: AsyncSession = Depends(get_db),
    model: Optional[str] = Query(None, description="Filter by model (e.g., 'M3', 'X5')"),
    year_min: Optional[int] = Query(None, ge=1970, description="Minimum year"),
    year_max: Optional[int] = Query(None, le=2030, description="Maximum year"),
    price_min: Optional[float] = Query(None, ge=0, description="Minimum price"),
    price_max: Optional[float] = Query(None, description="Maximum price"),
    engine_code: Optional[str] = Query(None, description="Filter by engine code (e.g., 'B58', 'S55')"),
    sort_by: str = Query("price", pattern="^(price|year|mileage)$", description="Sort field"),
    sort_order: str = Query("asc", pattern="^(asc|desc)$", description="Sort direction"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Items per page"),
) -> CarListingListResponse:
    """Get BMW vehicle listings with optional filters.

    Supports filtering by:
    - model: Vehicle model (e.g., "M3", "X5", "330i")
    - year_min/year_max: Year range
    - price_min/price_max: Price range
    - engine_code: BMW engine code (e.g., "B58", "S55")

    Results include all sources where each vehicle was found.
    """
    # Build query with filters
    query = select(CarListing).options(selectinload(CarListing.sources))

    if model:
        # Case-insensitive partial match
        query = query.where(CarListing.model.ilike(f"%{model}%"))

    if year_min:
        query = query.where(CarListing.year >= year_min)

    if year_max:
        query = query.where(CarListing.year <= year_max)

    if price_min:
        query = query.where(CarListing.price >= price_min)

    if price_max:
        query = query.where(CarListing.price <= price_max)

    if engine_code:
        query = query.where(CarListing.engine_code.ilike(f"%{engine_code}%"))

    # Get total count for pagination
    count_query = select(func.count()).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Apply sorting
    sort_column = getattr(CarListing, sort_by)
    if sort_order == "desc":
        sort_column = sort_column.desc()
    else:
        sort_column = sort_column.asc()

    # Handle NULL values in sorting (put them at the end)
    query = query.order_by(sort_column.nulls_last())

    # Apply pagination
    offset = (page - 1) * limit
    query = query.offset(offset).limit(limit)

    # Execute query
    result = await db.execute(query)
    listings = result.scalars().all()

    # Calculate total pages
    pages = (total + limit - 1) // limit if total > 0 else 0

    return CarListingListResponse(
        items=[CarListingResponse.model_validate(listing) for listing in listings],
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


@router.get("/{vin}", response_model=CarListingResponse)
async def get_listing_by_vin(
    vin: str,
    db: AsyncSession = Depends(get_db),
) -> CarListingResponse:
    """Get a single vehicle listing by VIN.

    Returns full vehicle details including all sources where it was found.
    """
    from fastapi import HTTPException

    query = (
        select(CarListing)
        .options(selectinload(CarListing.sources))
        .where(CarListing.vin == vin.upper())
    )

    result = await db.execute(query)
    listing = result.scalar_one_or_none()

    if not listing:
        raise HTTPException(status_code=404, detail=f"Listing with VIN {vin} not found")

    return CarListingResponse.model_validate(listing)


@router.get("/models/", response_model=list[str])
async def get_available_models(
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    """Get list of all unique BMW models in the database."""
    query = (
        select(CarListing.model)
        .distinct()
        .where(CarListing.model.isnot(None))
        .order_by(CarListing.model)
    )

    result = await db.execute(query)
    models = result.scalars().all()

    return list(models)


@router.get("/stats/summary")
async def get_listings_summary(
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Get summary statistics for all listings."""
    # Total count
    count_result = await db.execute(select(func.count(CarListing.vin)))
    total_count = count_result.scalar() or 0

    # Price stats
    price_stats = await db.execute(
        select(
            func.min(CarListing.price),
            func.max(CarListing.price),
            func.avg(CarListing.price),
        ).where(CarListing.price.isnot(None))
    )
    min_price, max_price, avg_price = price_stats.one()

    # Year range
    year_stats = await db.execute(
        select(
            func.min(CarListing.year),
            func.max(CarListing.year),
        )
    )
    min_year, max_year = year_stats.one()

    # Listings by series
    series_counts = await db.execute(
        select(CarListing.series, func.count(CarListing.vin))
        .where(CarListing.series.isnot(None))
        .group_by(CarListing.series)
        .order_by(func.count(CarListing.vin).desc())
    )

    return {
        "total_listings": total_count,
        "price": {
            "min": float(min_price) if min_price else None,
            "max": float(max_price) if max_price else None,
            "avg": round(float(avg_price), 2) if avg_price else None,
        },
        "years": {
            "min": min_year,
            "max": max_year,
        },
        "by_series": {row[0]: row[1] for row in series_counts.all()},
    }
