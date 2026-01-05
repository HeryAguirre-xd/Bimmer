"""Initial tables for car listings and sources.

Revision ID: 001
Revises:
Create Date: 2024-01-05 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create car_listings table
    op.create_table(
        "car_listings",
        sa.Column("vin", sa.String(17), primary_key=True),
        sa.Column("model", sa.String(50), nullable=False, index=True),
        sa.Column("series", sa.String(50), nullable=True),
        sa.Column("year", sa.Integer(), nullable=False, index=True),
        sa.Column("mileage", sa.Integer(), nullable=True),
        sa.Column("price", sa.Float(), nullable=True, index=True),
        sa.Column("exterior_color", sa.String(50), nullable=True),
        sa.Column("interior_color", sa.String(50), nullable=True),
        sa.Column("engine_code", sa.String(20), nullable=True),
        sa.Column("package", sa.String(100), nullable=True),
        sa.Column("image_urls", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
    )

    # Create index on VIN
    op.create_index("ix_car_listings_vin", "car_listings", ["vin"])

    # Create listing_sources table
    op.create_table(
        "listing_sources",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "vin",
            sa.String(17),
            sa.ForeignKey("car_listings.vin", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("source_name", sa.String(50), nullable=False, index=True),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.Column("source_price", sa.Float(), nullable=True),
        sa.Column(
            "last_scraped",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    # Create unique constraint on vin + source_name to prevent duplicate sources
    op.create_unique_constraint(
        "uq_listing_sources_vin_source",
        "listing_sources",
        ["vin", "source_name"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_listing_sources_vin_source", "listing_sources")
    op.drop_table("listing_sources")
    op.drop_index("ix_car_listings_vin", "car_listings")
    op.drop_table("car_listings")
