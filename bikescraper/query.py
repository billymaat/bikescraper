"""Questions to ask the database. The website can use these too."""
from datetime import timedelta

from sqlalchemy import and_, func, or_, select

from .db import listings, now, price_history, products, shops, variants

_base = (select(shops.c.name.label("shop"), listings.c.title, listings.c.brand, variants.c.label,
                variants.c.price, variants.c.was_price, variants.c.in_stock, listings.c.url,
                variants.c.id.label("variant_id"), variants.c.product_id, variants.c.last_seen)
         .select_from(variants.join(listings).join(shops)))


def _buyable(max_age_days):
    return and_(variants.c.in_stock.is_not(False),
                variants.c.last_seen >= now() - timedelta(days=max_age_days))


def search(conn, text: str, limit=20, max_age_days=14):
    """Cheapest first, across every shop. All words must appear."""
    query = _base.where(_buyable(max_age_days))
    for word in text.lower().split():
        query = query.where(or_(*(func.lower(c).contains(word, autoescape=True) for c in
                                  (listings.c.title, listings.c.brand, variants.c.label))))
    return conn.execute(query.order_by(variants.c.price).limit(limit)).mappings().all()


def compare(conn, limit=20, max_age_days=14):
    """The same item at two or more shops, biggest price gap first."""
    gap = func.max(variants.c.price) - func.min(variants.c.price)
    ids = conn.execute(
        select(variants.c.product_id).join(listings, listings.c.id == variants.c.listing_id)
        .where(variants.c.product_id.is_not(None), _buyable(max_age_days))
        .group_by(variants.c.product_id)
        .having(func.count(listings.c.shop_id.distinct()) > 1, gap > 0)
        .order_by(gap.desc()).limit(limit)).scalars().all()
    result = []
    for pid in ids:
        name = conn.execute(select(products.c.name).where(products.c.id == pid)).scalar()
        offers = conn.execute(_base.where(variants.c.product_id == pid, _buyable(max_age_days))
                              .order_by(variants.c.price)).mappings().all()
        result.append((name, offers))
    return result


def deals(conn, min_percent=30, limit=20, days=90, max_age_days=14):
    """Biggest discounts, one row per listing.

    `real_drop` compares with the highest price we recorded ourselves, which a
    shop cannot inflate. `claimed` compares with the shop's own was-price.
    """
    peak = (select(price_history.c.variant_id, func.max(price_history.c.price).label("peak"))
            .where(price_history.c.seen_at >= now() - timedelta(days=days))
            .group_by(price_history.c.variant_id).subquery())
    rows = conn.execute(_base.add_columns(peak.c.peak)
                        .outerjoin(peak, peak.c.variant_id == variants.c.id)
                        .where(_buyable(max_age_days),
                               or_(variants.c.was_price.is_not(None),
                                   peak.c.peak > variants.c.price))).mappings()
    best = {}
    for row in rows:
        def off(old):
            return round(100 * (old - row["price"]) / old) if old and old > row["price"] else 0
        deal = dict(row, real_drop=off(row["peak"]), claimed=off(row["was_price"]))
        rank = (max(deal["real_drop"], deal["claimed"]), deal["real_drop"])
        if rank[0] >= min_percent and rank > best.get(row["url"], ((0, 0),))[0]:
            best[row["url"]] = (rank, deal)
    ordered = sorted(best.values(), key=lambda pair: pair[0], reverse=True)
    return [deal for _, deal in ordered[:limit]]
