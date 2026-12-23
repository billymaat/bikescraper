"""Page readers for shops whose schema.org data is missing or leaves things out."""
import json
import re
from decimal import Decimal

from bs4 import BeautifulSoup

from .parse import Listing, ParseError, Unpriced, Variant, clean_gtin, parse_product_page, pence


def _was(old: int | None, price: int) -> int | None:
    return old if old and old > price else None


def parse_tredz(html: str) -> Listing:
    """Tredz keeps sizes, RRPs and barcodes in the page's INITIAL_DATA script."""
    start = re.search(r"window\.INITIAL_DATA\s*=\s*", html)
    if not start:
        raise ParseError("no INITIAL_DATA on the page")
    text = html[start.end():html.find("</script>", start.end())]
    text = re.sub(r"(?<=[:,\[])undefined(?=[,}\]])", "null", text)
    try:
        data, _ = json.JSONDecoder().raw_decode(text)
        skus = data["productStore"]["product"]["skus"]
        first = skus[0]
        listing = Listing(title=re.sub(r"\s+", " ", first["name"]).strip(),
                          brand=first["manufacturer"]["name"], category=first["category"]["name"],
                          image_url=next((i["url"] for i in first["images"]), None))
        for sku in skus:
            price = pence(sku["price"]["price"])
            if price:
                labels = [str(v["value"]) for v in sku["variations"] if v.get("value")]
                listing.variants.append(Variant(
                    key=str(sku["skuId"]), sku=str(sku["skuId"]), price=price,
                    was_price=_was(pence(sku["price"]["rrp"]), price),
                    label=" / ".join(labels) or None, in_stock=sku["stock"]["total"] > 0,
                    gtin=clean_gtin(sku.get("barcode"))))
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ParseError(f"unexpected Tredz data: {e!r}") from e
    if not listing.variants:
        raise ParseError("no priced sizes")
    return listing


def parse_merlin(html: str) -> Listing:
    """Merlin's page holds prices without VAT, plus the multiplier for UK tax ("T:1.2")."""
    soup = BeautifulSoup(html, "lxml")
    box = soup.select_one(".productContainer[data-baseprice]")
    if not box:
        raise ParseError("no product box on the page")

    def with_vat(node, name):
        tax = re.search(r"(?:^|\|)T:([\d.]+)", node.get("data-priceadditional") or "")
        amount = (node.get(name) or "").split("|")[0]
        if not tax:
            raise ParseError("no UK tax rate on the page")
        return pence(Decimal(amount) * Decimal(tax[1])) if pence(amount) else None

    places = [p for p in (box.get("data-businesslocations") or "").split(",") if p]

    def in_stock(node):
        stock = dict(re.findall(r'"(\d+)":"(\w+)"', node.get("data-stock-pbl") or ""))
        states = [stock[p] for p in places if p in stock]
        return "inStock" in states if states else None

    about = soup.select_one("a[name=tabBrand]")
    listing = Listing(title=box["data-title"], category=box.get("data-category"),
                      brand=about.get_text(strip=True).removeprefix("About ") if about else None,
                      image_url=box.get("data-basket-image"))
    for node in soup.select("li.productOption[data-baseprice]") or [box]:
        price = with_vat(node, "data-baseprice")
        if not price:
            continue
        try:
            choices = json.loads(node.get("data-choices") or "{}") or {}  # none is "[]"
        except ValueError:
            choices = {}
        listing.variants.append(Variant(
            key=node.get("data-id") or "default", sku=node.get("data-sku"), price=price,
            was_price=_was(with_vat(node, "data-baserrp"), price), in_stock=in_stock(node),
            label=" / ".join(map(str, choices.values())) or None, mpn=node.get("data-mpn")))
    if not listing.variants:
        raise ParseError("no priced sizes")
    return listing


def parse_balfes(html: str) -> Listing:
    """Balfe's shows one price per page. It loads sizes and barcodes separately, so neither is here."""
    soup = BeautifulSoup(html, "lxml")

    def text(selector):
        node = soup.select_one(selector)
        return node.get_text(" ", strip=True) if node else None

    title, price = text("#devProductName"), pence(text("#productPrice"))
    if title and text("#productPrice") == "":
        raise Unpriced("not for sale")
    if not title or not price:
        raise ParseError("no product name and price found")
    viewed = {}
    if start := re.search(r'"viewed product",\s*', html):
        try:
            viewed = json.JSONDecoder().raw_decode(html[start.end():])[0]["properties"]["product"]
        except (ValueError, KeyError, TypeError):
            pass
    image = soup.select_one("meta[property='og:image']")
    # Items with sizes say "notAvailable" until a size is picked, so only "inStock" means anything.
    return Listing(title=title, brand=viewed.get("productVendor") or text("#Brand"),
                   image_url=image.get("content") if image else None,
                   variants=[Variant(key="default", price=price, sku=viewed.get("id"),
                                     was_price=_was(pence(text("#productPriceWas")), price),
                                     in_stock=True if viewed.get("status") == "inStock" else None)])


def parse_sigma(html: str) -> Listing:
    """Standard data plus the was-price, which is only in the page's React data."""
    listing = parse_product_page(html)
    was = _sigma_was_prices(html)
    for v in listing.variants:
        v.was_price = _was(was.get(v.sku), v.price)
    return listing


def _sigma_was_prices(html: str) -> dict[str, int]:
    # The data is one flat list. An object's keys ("_12") and values (34) are positions in it.
    match = re.search(r'streamController\.enqueue\(("\[.*?")\);</script>', html, re.S)
    if not match:
        return {}
    try:
        flat = json.loads(json.loads(match[1]))
    except ValueError:
        return {}

    def field(node, name):
        for key, at in node.items() if isinstance(node, dict) else ():
            if flat[int(key[1:])] == name and isinstance(at, int) and at >= 0:
                return flat[at]

    found = {}
    for node in flat:
        if isinstance(node, dict) and (sku := field(node, "sku")):
            if old := pence(field(field(node, "compareAtPrice"), "amount")):
                found[str(sku)] = old
    return found


def parse_winstanleys(html: str) -> Listing:
    """Standard data plus RRPs, matched on the option codes at the end of each size's link."""
    listing = parse_product_page(html)
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all("script", type="text/x-magento-init"):
        if "js/stock-choice" not in (tag.string or ""):
            continue
        try:
            lines = json.loads(tag.string)["[data-role=stock-choice]"]["js/stock-choice"]["lines"]
            rrps = {frozenset(line["choice"].items()): pence(line.get("rrp")) for line in lines}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        for v in listing.variants:
            codes = (v.url or "").partition("#")[2]
            choice = frozenset(tuple(c.split("=", 1)) for c in codes.split("&") if "=" in c)
            v.was_price = v.was_price or _was(rrps.get(choice), v.price)
    return listing
