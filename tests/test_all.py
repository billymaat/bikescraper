"""Every page here is made up. None is a copy of a real shop's page."""
import json
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from bikescraper import query
from bikescraper.db import connect, now, pages, price_history, variants
from bikescraper.parse import (Listing, ParseError, Unpriced, Variant, clean_gtin, parse_product_page,
                               parse_shopify, pence)
from bikescraper.scrape import Blocked, Fetcher, save_listing, scrape, shop_id
from bikescraper.shops import SHOPS

GTIN = "4006381333931"


def ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def product(price="60.00", currency="GBP", **extra):
    return {"@type": "Product", "name": "Test Cassette", "brand": {"name": "Acme"}, "sku": "A1",
            "gtin13": GTIN, "offers": {"price": price, "priceCurrency": currency,
                                       "availability": "https://schema.org/InStock"}, **extra}


@pytest.fixture
def engine(tmp_path):
    return connect(f"sqlite:///{tmp_path}/t.db")


def test_values():
    assert pence("£1,389.00") == 138900 and pence(19.99) == 1999
    assert pence("POA") is None and pence("0") is None
    assert clean_gtin(GTIN) == "0" + GTIN
    assert clean_gtin("4006381333932") is None and clean_gtin("0000000000000") is None


def test_json_ld_graph():
    item = product()
    item["offers"]["priceSpecification"] = {"priceType": "https://schema.org/ListPrice",
                                            "price": 100}
    got = parse_product_page(ld({"@graph": [{"@type": "WebPage"}, item]}))
    v = got.variants[0]
    assert (got.title, got.brand, v.price, v.was_price, v.in_stock) == (
        "Test Cassette", "Acme", 6000, 10000, True)


def test_group_keeps_each_size():
    kids = [{"@type": "Product", "sku": s, "size": s,
             "offers": {"price": p, "priceCurrency": "GBP"}} for s, p in (("S", 10), ("M", 12))]
    got = parse_product_page(ld({"@type": "ProductGroup", "name": "Jersey", "hasVariant": kids}))
    assert [(v.label, v.price) for v in got.variants] == [("S", 1000), ("M", 1200)]


def test_shared_codes_do_not_merge_sizes():
    item = product(offers=[{"name": s, "price": 5, "priceCurrency": "GBP"} for s in "SM"])
    got = parse_product_page(ld(item)).variants
    assert len({v.key for v in got}) == 2 and {v.gtin for v in got} == {None}


def test_meta_fallback_and_failures():
    page = ('<meta property="og:title" content="Tyre">'
            '<meta property="product:price:amount" content="25.50">')
    assert parse_product_page(page).variants[0].price == 2550
    with pytest.raises(ParseError):
        parse_product_page("<h1>Tyre</h1>")
    with pytest.raises(ParseError, match="USD"):
        parse_product_page(ld(product(currency="USD")))


def test_shopify():
    got = parse_shopify(json.dumps({"title": "Fork", "vendor": "Acme", "variants": [
        {"id": 1, "title": "Default Title", "price": 9900, "compare_at_price": 15000,
         "available": False, "barcode": GTIN}]})).variants[0]
    assert (got.price, got.was_price, got.label, got.in_stock) == (9900, 15000, None, False)


def test_sizes_listed_as_separate_products():
    def size(name, code):
        return product(name=f"Tyre-{name}", sku=code, gtin13=None, offers={
            "price": 40, "priceCurrency": "GBP", "url": f"https://x/tyre#1={code}"})
    init = {"[data-role=stock-choice]": {"js/stock-choice": {"lines": [
        {"choice": {"1": "7"}, "rrp": "£60.00"}, {"choice": {"1": "8"}, "rrp": ""}]}}}
    other = product(name="Related", offers={"price": 1, "url": "https://x/other"})
    got = SHOPS["winstanleys"].parse(
        '<meta property="og:title" content="Tyre">' + ld([size("S", "7"), size("M", "8"), other])
        + f'<script type="text/x-magento-init">{json.dumps(init)}</script>')
    assert got.title == "Tyre"
    assert [(v.label, v.was_price) for v in got.variants] == [("S", 6000), ("M", None)]


def test_tredz():
    data = {"productStore": {"product": {"skus": [
        {"skuId": 5, "name": "Hub", "manufacturer": {"name": "Acme"}, "category": {"name": "Hubs"},
         "images": [], "price": {"price": 44.99, "rrp": 79.99}, "stock": {"total": 0},
         "variations": [{"value": "Red"}, {"value": "32h"}], "barcode": GTIN}]}}}
    text = json.dumps(data, separators=(",", ":")).replace("{", '{"x":undefined,', 1)
    v = SHOPS["tredz"].parse(f"<script>window.INITIAL_DATA = {text}</script>").variants[0]
    assert (v.price, v.was_price, v.label, v.in_stock, v.gtin) == (
        4499, 7999, "Red / 32h", False, "0" + GTIN)


def test_merlin_adds_vat():
    tax = "data-priceadditional='S:|T:1.2|T1:1.1'"
    got = SHOPS["merlin"].parse(
        f"<div class='productContainer' data-title='Hub' data-baseprice='99.9583|99.9583' {tax}"
        " data-businessLocations='1'></div><a name='tabBrand'><span>About Acme</span></a>"
        "<li class='productOption' data-id='9' data-baseprice='99.9583' data-baserrp='145.825'"
        " data-mpn='AB-1' data-choices='{\"colour\":\"Red\"}' "
        f"data-stock-pbl='\"1\":\"outOfStock\",\"2\":\"inStock\"' {tax}></li>")
    v = got.variants[0]
    assert (got.brand, v.price, v.was_price, v.label, v.mpn, v.in_stock) == (
        "Acme", 11995, 17499, "Red", "AB-1", False)


def test_balfes():
    got = SHOPS["balfes"].parse(
        '<h1 id="devProductName">Bike</h1><span id="productPrice">£1,989.00</span>'
        '<span id="productPriceWas">£2,299.00</span><script>t("viewed product", {"properties":'
        '{"product":{"productVendor":"Acme","status":"notAvailable"}}})</script>')
    v = got.variants[0]
    assert (got.brand, v.price, v.was_price, v.in_stock) == ("Acme", 198900, 229900, None)


def test_pages_for_items_not_on_sale():
    with pytest.raises(Unpriced):
        SHOPS["balfes"].parse('<h1 id="devProductName">Bike</h1><span id="productPrice"></span>')
    with pytest.raises(Unpriced):
        SHOPS["sigma"].parse(ld(product(offers=[])))


def test_run_stops_when_every_page_breaks(engine, monkeypatch):
    monkeypatch.setattr("bikescraper.scrape.sitemap_urls", lambda shop, fetcher: {
        f"https://www.tredz.co.uk/a_{n}.htm" for n in range(30)})
    shop, fetcher = fake_shop("tredz", lambda r: httpx.Response(200, text="<h1>New look</h1>"))
    result = scrape(engine, shop, 30, fetcher())
    assert result["failed"] == 10 and "stopped" in result["error"]


def test_sigma_was_price():
    flat = [{"_1": 2, "_3": 4}, "sku", "A1", "compareAtPrice", {"_5": 6}, "amount", "100.0"]
    stream = f"<script>x.streamController.enqueue({json.dumps(json.dumps(flat))});</script>"
    v = SHOPS["sigma"].parse(ld(product()) + stream).variants[0]
    assert (v.price, v.was_price) == (6000, 10000)


@pytest.mark.parametrize("slug,url,expected", [
    ("merlin", "https://www.merlincycles.com/en-gb/hope-hub-90468.html", "90468"),
    ("merlin", "https://www.merlincycles.com/en-gb/wheels-75319/", None),
    ("tredz", "https://www.tredz.co.uk/.Some-Tyre_422.htm", "422"),
    ("winstanleys", "https://winstanleysbikes.co.uk/some-pins-20", "some-pins-20"),
    ("biketart", "https://www.biketart.com/products/some-fork", "some-fork"),
    ("balfes", "https://www.balfesbikes.co.uk/bikes/mountain-bikes/x-2026__74575", "74575"),
    ("balfes", "https://www.balfesbikes.co.uk/bikes/folding-bikes", None),
    ("balfes", "https://elsewhere.example/x__74575", None),
])
def test_product_urls(slug, url, expected):
    assert SHOPS[slug].external_id(url) == expected


def save(engine, slug, variant, brand="Acme", at=None, ext="1"):
    with engine.begin() as conn:
        save_listing(conn, shop_id(conn, SHOPS[slug]), ext, f"https://{slug}/{ext}",
                     Listing("Test Cassette", brand, variants=[variant]), at)


def test_history_compare_search_deals(engine):
    earlier = now() - timedelta(days=5)
    save(engine, "tredz", Variant("a", 10000, gtin="0" + GTIN, mpn="X-1"), at=earlier)
    save(engine, "tredz", Variant("a", 10000, gtin="0" + GTIN, mpn="X-1"), at=earlier)
    save(engine, "tredz", Variant("a", 6000, gtin="0" + GTIN, mpn="X-1"))
    save(engine, "merlin", Variant("b", 8000, mpn="x1"), brand="ACME")
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(price_history)).scalar() == 3
        [(_, offers)] = query.compare(conn)
        assert [o["price"] for o in offers] == [6000, 8000]
        assert [r["price"] for r in query.search(conn, "acme CASSETTE")] == [6000, 8000]
        assert query.search(conn, "100%") == []
        [deal] = query.deals(conn)
        assert (deal["real_drop"], deal["claimed"]) == (40, 0)


def fake_shop(slug, handler):
    shop = replace(SHOPS[slug], parse=parse_product_page)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return shop, lambda: Fetcher(shop, client, sleep=lambda s: None)


def test_full_run(engine):
    base, live, asked = "https://www.tredz.co.uk", {"b": True}, []

    def handler(request):
        path = request.url.path
        asked.append(path)
        ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/")
        if path.endswith("index.xml"):
            return httpx.Response(200, text=f"<sitemapindex {ns}><sitemap><loc>{base}/sitemaps2/"
                                            "products.xml</loc></sitemap></sitemapindex>")
        if path.endswith("products.xml"):
            urls = "".join(f"<url><loc>{base}/{p}</loc></url>" for p in
                           ("a_1.htm", "b_2.htm", "private/c_3.htm", "about"))
            return httpx.Response(200, text=f"<urlset {ns}>{urls}</urlset>")
        if path == "/b_2.htm" and not live["b"]:
            return httpx.Response(404)
        return httpx.Response(200, text=ld(product()))

    shop, fetcher = fake_shop("tredz", handler)
    result = scrape(engine, shop, 10, fetcher())
    assert (result["ok"], result["failed"], result["known"], result["error"]) == (2, 1, 3, None)
    assert "/private/c_3.htm" not in asked
    live["b"] = False
    scrape(engine, shop, 10, fetcher())
    with engine.connect() as conn:
        assert sorted(conn.execute(select(variants.c.in_stock)).scalars()) == [False, True]
        assert set(conn.execute(select(pages.c.status)).scalars()) == {"ok", "gone", "error"}


def test_stops_when_refused(engine):
    shop, fetcher = fake_shop("tredz", lambda r: httpx.Response(
        404 if r.url.path == "/robots.txt" else 403))
    assert "403" in scrape(engine, shop, 10, fetcher())["error"]
    _, refused = fake_shop("tredz", lambda r: httpx.Response(403))
    with pytest.raises(Blocked):
        refused()


def test_redirect_off_site_is_not_followed(engine):
    def handler(request):
        assert request.url.host == "www.tredz.co.uk"
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"Location": "https://elsewhere.example/"})
    _, fetcher = fake_shop("tredz", handler)
    with pytest.raises(ParseError, match="leaves"):
        fetcher().get("https://www.tredz.co.uk/a_1.htm")
