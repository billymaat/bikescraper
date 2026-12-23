"""Shared tables for every shop. Prices are whole pence."""
import os
from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Index, Integer, MetaData, String,
                        Table, Text, UniqueConstraint, create_engine)

metadata = MetaData()

shops = Table(
    "shops", metadata,
    Column("id", Integer, primary_key=True),
    Column("slug", String(50), unique=True, nullable=False),
    Column("name", String(100), nullable=False),
)

# Every product URL found in a shop's sitemap. The oldest are fetched first.
pages = Table(
    "pages", metadata,
    Column("id", Integer, primary_key=True),
    Column("shop_id", ForeignKey("shops.id"), nullable=False),
    Column("url", Text, nullable=False),
    Column("last_fetched", DateTime),
    Column("status", String(20)),  # ok, gone, unpriced, error
    Column("error", Text),
    UniqueConstraint("shop_id", "url"),
    Index("ix_pages_queue", "shop_id", "last_fetched"),
)

# One real-world item, whichever shop sells it.
products = Table(
    "products", metadata,
    Column("id", Integer, primary_key=True),
    Column("gtin", String(14), unique=True),
    Column("mpn_key", String(200), index=True),  # "brand|part number", normalised
    Column("brand", String(100)),
    Column("name", Text, nullable=False),
)

# A product page at one shop.
listings = Table(
    "listings", metadata,
    Column("id", Integer, primary_key=True),
    Column("shop_id", ForeignKey("shops.id"), nullable=False),
    Column("external_id", String(300), nullable=False),
    Column("url", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("brand", String(100)),
    Column("category", Text),
    Column("image_url", Text),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    UniqueConstraint("shop_id", "external_id"),
)

# A size or colour on that page, with its current price.
variants = Table(
    "variants", metadata,
    Column("id", Integer, primary_key=True),
    Column("listing_id", ForeignKey("listings.id"), nullable=False),
    Column("product_id", ForeignKey("products.id"), index=True),
    Column("variant_key", String(300), nullable=False),
    Column("label", Text),
    Column("sku", String(200)),
    Column("price", Integer, nullable=False),
    Column("was_price", Integer),
    Column("in_stock", Boolean),  # null means the shop did not say
    Column("last_seen", DateTime, nullable=False),
    UniqueConstraint("listing_id", "variant_key"),
)

# A row is added only when the price, was-price or stock changes.
price_history = Table(
    "price_history", metadata,
    Column("id", Integer, primary_key=True),
    Column("variant_id", ForeignKey("variants.id"), nullable=False),
    Column("seen_at", DateTime, nullable=False),
    Column("price", Integer, nullable=False),
    Column("was_price", Integer),
    Column("in_stock", Boolean),
    Index("ix_history_variant", "variant_id", "seen_at"),
)

scrape_runs = Table(
    "scrape_runs", metadata,
    Column("id", Integer, primary_key=True),
    Column("shop_id", ForeignKey("shops.id"), nullable=False),
    Column("started_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    Column("pages_ok", Integer, nullable=False, default=0),
    Column("pages_failed", Integer, nullable=False, default=0),
    Column("error", Text),
)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def connect(url: str | None = None):
    url = url or os.environ.get("DATABASE_URL") or "sqlite:///bikes.db"
    # Hosted Postgres services hand out URLs without the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    engine = create_engine(url)
    metadata.create_all(engine)
    return engine
