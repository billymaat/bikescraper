"""Fetch pages politely and save what they say."""
import gzip
import logging
import random
import re
import threading
import time

import httpx
from lxml import etree
from protego import Protego
from sqlalchemy import func, insert, select, update

from .db import (listings, now, pages, price_history, products, scrape_runs, shops, variants)
from .parse import Listing, ParseError, Unpriced, Variant
from .shops import Shop

log = logging.getLogger(__name__)
USER_AGENT = "PriceCompareBot/0.1"
MAX_FAILURES_IN_A_ROW = 10
# Two shops selling the same new item must not both try to create its product row.
_saving = threading.Lock()


class Blocked(Exception):
    """The shop refused us. Stop, and do not try to get round it."""


class Fetcher:
    def __init__(self, shop: Shop, client: httpx.Client | None = None, sleep=time.sleep):
        self.shop, self.sleep = shop, sleep
        self.client = client or httpx.Client(
            timeout=30, headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB"})
        self.delay = shop.delay
        self.robots = None
        self.last = None
        response = self._request(shop.base_url + "/robots.txt")
        if response.status_code == 200:
            self.robots = Protego.parse(response.text)
            self.delay = max(self.delay, self.robots.crawl_delay(USER_AGENT) or 0)
        elif response.status_code != 404:
            raise Blocked(f"robots.txt returned {response.status_code}")

    def _request(self, url: str) -> httpx.Response:
        if self.last is not None:
            self.sleep(max(0, self.delay - (time.monotonic() - self.last)))
        try:
            return self.client.get(url)
        finally:
            self.last = time.monotonic()

    def get(self, url: str) -> httpx.Response:
        for _ in range(6):
            if not self.shop.owns(url):
                raise ParseError(f"link leaves the shop: {url}")
            if self.robots and not self.robots.can_fetch(url, USER_AGENT):
                raise ParseError(f"robots.txt disallows {url}")
            response = self._request(url)
            if response.status_code in (401, 403, 429):
                raise Blocked(f"{response.status_code} from {url}")
            if not response.is_redirect:
                return response
            url = str(response.next_request.url)
        raise ParseError(f"too many redirects: {url}")


def sitemap_urls(shop: Shop, fetcher: Fetcher) -> set[str]:
    found, queue, seen = set(), [shop.sitemap], set()
    while queue:
        url = queue.pop()
        if url in seen:
            continue
        seen.add(url)
        response = fetcher.get(url)
        response.raise_for_status()
        body = response.content
        if body[:2] == b"\x1f\x8b":
            body = gzip.decompress(body)
        root = etree.fromstring(body, etree.XMLParser(resolve_entities=False, huge_tree=True))
        locs = [t.strip() for t in root.xpath("/*/*/*[local-name()='loc']/text()")]
        if etree.QName(root).localname == "sitemapindex":
            queue += [u for u in locs if re.search(shop.child_sitemap, u)]
        else:
            found.update(u for u in locs if shop.external_id(u))
    return found


def shop_id(conn, shop: Shop) -> int:
    row = conn.execute(select(shops.c.id).where(shops.c.slug == shop.slug)).scalar()
    return row or conn.execute(
        insert(shops).values(slug=shop.slug, name=shop.name)).inserted_primary_key[0]


def _mpn_key(brand, mpn):
    def tidy(s):
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return f"{tidy(brand)}|{tidy(mpn)}" if tidy(brand) and tidy(mpn) else None


def match_product(conn, listing: Listing, v: Variant) -> int | None:
    """Find or create the shared product, by barcode, then brand and part number."""
    key = _mpn_key(listing.brand, v.mpn)
    if not v.gtin and not key:
        return None
    if v.gtin:
        found = conn.execute(select(products).where(products.c.gtin == v.gtin)).first()
        if found:
            if key and not found.mpn_key:
                conn.execute(update(products).where(products.c.id == found.id).values(mpn_key=key))
            return found.id
    if key:
        same = conn.execute(select(products).where(products.c.mpn_key == key)).all()
        if v.gtin:  # only adopt a product whose barcode is still unknown
            same = [p for p in same if p.gtin is None]
        if len(same) == 1:
            if v.gtin:
                conn.execute(update(products).where(products.c.id == same[0].id)
                             .values(gtin=v.gtin))
            return same[0].id
        if same:
            return None  # ambiguous, so leave it unmatched
    name = f"{listing.title} {v.label}" if v.label else listing.title
    return conn.execute(insert(products).values(
        gtin=v.gtin, mpn_key=key, brand=listing.brand, name=name)).inserted_primary_key[0]


def save_listing(conn, sid: int, external_id: str, url: str, listing: Listing, at=None) -> None:
    at = at or now()
    details = dict(url=url, title=listing.title, brand=listing.brand, category=listing.category,
                   image_url=listing.image_url, last_seen=at)
    lid = conn.execute(select(listings.c.id).where(
        listings.c.shop_id == sid, listings.c.external_id == external_id)).scalar()
    if lid:
        conn.execute(update(listings).where(listings.c.id == lid).values(**details))
    else:
        lid = conn.execute(insert(listings).values(
            shop_id=sid, external_id=external_id, first_seen=at, **details)).inserted_primary_key[0]
    old = {r.variant_key: r for r in
           conn.execute(select(variants).where(variants.c.listing_id == lid))}
    for v in listing.variants:
        state = dict(price=v.price, was_price=v.was_price, in_stock=v.in_stock)
        values = dict(product_id=match_product(conn, listing, v), label=v.label, sku=v.sku,
                      last_seen=at, **state)
        before = old.pop(v.key, None)
        if before:
            vid = before.id
            conn.execute(update(variants).where(variants.c.id == vid).values(**values))
        else:
            vid = conn.execute(insert(variants).values(
                listing_id=lid, variant_key=v.key, **values)).inserted_primary_key[0]
        if not before or any(getattr(before, k) != x for k, x in state.items()):
            conn.execute(insert(price_history).values(variant_id=vid, seen_at=at, **state))
    _mark_unavailable(conn, old.values(), at)


def _mark_unavailable(conn, rows, at) -> None:
    for r in rows:
        if r.in_stock is not False:
            conn.execute(update(variants).where(variants.c.id == r.id).values(in_stock=False))
            conn.execute(insert(price_history).values(
                variant_id=r.id, seen_at=at, price=r.price, was_price=r.was_price, in_stock=False))


def _parse(shop: Shop, body: str) -> Listing:
    try:
        return shop.parse(body)
    except ParseError:
        raise
    except Exception as e:  # one odd page must not end the run
        raise ParseError(f"could not read the page: {e!r}") from e


def scrape(engine, shop: Shop, limit: int, fetcher: Fetcher | None = None) -> dict:
    """Refresh the product list, then fetch the `limit` pages not seen for longest."""
    with engine.begin() as conn:
        sid = shop_id(conn, shop)
        run = conn.execute(insert(scrape_runs).values(
            shop_id=sid, started_at=now())).inserted_primary_key[0]
    ok = failed = in_a_row = 0
    error = None
    try:
        fetcher = fetcher or Fetcher(shop)
        urls = sitemap_urls(shop, fetcher)
        if not urls:
            raise ParseError("the sitemap had no product pages")
        with engine.begin() as conn:
            known = set(conn.execute(select(pages.c.url).where(pages.c.shop_id == sid)).scalars())
            new = [dict(shop_id=sid, url=u) for u in urls - known]
            random.shuffle(new)  # so the first runs cover every kind of product
            if new:
                conn.execute(insert(pages), new)
            queue = conn.execute(
                select(pages.c.id, pages.c.url).where(pages.c.shop_id == sid)
                .order_by(pages.c.last_fetched.asc().nulls_first(), pages.c.id).limit(limit)).all()
        for page in queue:
            status = message = listing = None
            try:
                response = fetcher.get(shop.data_url(page.url))
                if response.status_code in (404, 410):
                    status = "gone"
                else:
                    response.raise_for_status()
                    listing, status = _parse(shop, response.text), "ok"
            except Unpriced:
                status = "unpriced"
            except (ParseError, httpx.HTTPError) as e:
                status, message = "error", str(e)
                log.warning("%s: %s: %s", shop.slug, page.url, e)
            with _saving, engine.begin() as conn:
                external_id = shop.external_id(page.url)
                if listing:
                    save_listing(conn, sid, external_id, page.url, listing)
                elif status in ("gone", "unpriced"):
                    _mark_unavailable(conn, conn.execute(select(variants).join(listings).where(
                        listings.c.shop_id == sid,
                        listings.c.external_id == external_id)).all(), now())
                conn.execute(update(pages).where(pages.c.id == page.id).values(
                    last_fetched=now(), status=status, error=message))
            ok += status in ("ok", "gone", "unpriced")
            failed += status == "error"
            # A long run without a single price means the shop has changed its pages.
            in_a_row = 0 if status in ("ok", "gone") else in_a_row + 1
            if in_a_row >= MAX_FAILURES_IN_A_ROW:
                raise ParseError(f"stopped after {in_a_row} pages without a price; "
                                 f"last: {message or status}")
    except (Blocked, ParseError, httpx.HTTPError, etree.XMLSyntaxError, OSError) as e:
        error = f"{type(e).__name__}: {e}"
    finally:
        with engine.begin() as conn:
            conn.execute(update(scrape_runs).where(scrape_runs.c.id == run).values(
                finished_at=now(), pages_ok=ok, pages_failed=failed, error=error))
            total = conn.execute(select(func.count()).select_from(pages)
                                 .where(pages.c.shop_id == sid)).scalar()
    return dict(ok=ok, failed=failed, known=total, error=error)
