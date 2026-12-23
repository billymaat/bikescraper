"""Turn a product page into a Listing."""
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from bs4 import BeautifulSoup


class ParseError(Exception):
    pass


class Unpriced(ParseError):
    """A normal product page with no price, which shops use for items no longer on sale."""


@dataclass
class Variant:
    key: str
    price: int
    label: str | None = None
    sku: str | None = None
    was_price: int | None = None
    in_stock: bool | None = None
    gtin: str | None = None
    mpn: str | None = None
    url: str | None = None  # used while reading a page, not saved


@dataclass
class Listing:
    title: str
    brand: str | None = None
    category: str | None = None
    image_url: str | None = None
    variants: list[Variant] = field(default_factory=list)


def pence(value) -> int | None:
    """'£1,389.00', '1389' and 1389.0 all give 138900."""
    if value is None or isinstance(value, bool):
        return None
    text = re.sub(r"[£,\s]", "", str(value))
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    return int((amount * 100).to_integral_value()) if amount.is_finite() and amount > 0 else None


def clean_gtin(value) -> str | None:
    """Return a 14-digit barcode, or None if the check digit is wrong."""
    digits = re.sub(r"[\s-]", "", str(value or ""))
    if not re.fullmatch(r"\d{8}|\d{12,14}", digits) or not int(digits):
        return None
    digits = digits.zfill(14)
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(digits[:13]))
    return digits if (10 - total % 10) % 10 == int(digits[13]) else None


def _first(value):
    return (value[0] if value else None) if isinstance(value, list) else value


def _list(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _text(value) -> str | None:
    value = _first(value)
    if isinstance(value, dict):
        value = value.get("name") or value.get("url")
    return str(value).strip() or None if value is not None else None


def _is(node, *types) -> bool:
    return isinstance(node, dict) and any(
        str(t).rsplit("/", 1)[-1] in types for t in _list(node.get("@type")))


def _json_ld(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "", strict=False)
        except ValueError:
            continue
        for node in _list(data):
            if isinstance(node, dict):
                yield from _list(node.get("@graph")) or [node]


def _gtin(node):
    for name in ("gtin", "gtin13", "gtin14", "gtin12", "gtin8"):
        if found := clean_gtin(node.get(name)):
            return found


def _stock(value) -> bool | None:
    state = str(value or "").rsplit("/", 1)[-1].lower()
    if state in ("instock", "limitedavailability", "onlineonly"):
        return True
    if state in ("outofstock", "soldout", "discontinued", "preorder", "backorder", "instoreonly"):
        return False
    return None


def _offer_variant(offer, product) -> Variant | None:
    price, was = pence(offer.get("price") or offer.get("lowPrice")), None
    currency = offer.get("priceCurrency")
    for spec in _list(offer.get("priceSpecification")):
        if not isinstance(spec, dict):
            continue
        amount = pence(spec.get("price"))
        if str(spec.get("priceType", "")).endswith(("ListPrice", "StrikethroughPrice", "SRP")):
            was = amount
        else:
            price = price or amount
        currency = currency or spec.get("priceCurrency")
    if price is None:
        return None
    if currency and str(currency).upper() != "GBP":
        raise ParseError(f"price is in {currency}, not GBP")
    sku = _text(offer.get("sku")) or _text(product.get("sku"))
    gtin = _gtin(offer) or _gtin(product)
    label = _text(offer.get("name")) or " / ".join(
        t for t in (_text(product.get("color")), _text(product.get("size"))) if t) or None
    return Variant(key=_text(offer.get("sku")) or sku or gtin or label or "default", price=price,
                   label=label, sku=sku, was_price=was, in_stock=_stock(offer.get("availability")),
                   gtin=gtin, mpn=_text(offer.get("mpn")) or _text(product.get("mpn")),
                   url=_text(offer.get("url")))


def parse_product_page(html: str) -> Listing:
    """Read schema.org data, falling back to microdata and price meta tags."""
    soup = BeautifulSoup(html, "lxml")
    nodes = [n for n in _json_ld(soup) if _is(n, "Product", "ProductGroup")]
    # Related items can also be marked up, so take the page's first product,
    # preferring a group because it holds every size.
    main = next((n for n in nodes if _is(n, "ProductGroup")), nodes[0] if nodes else None)
    listing = None
    if main:
        # Some shops list each size as its own product, with links that differ only after "#".
        sizes = [n for n in nodes if _page(n) and _page(n) == _page(main)]
        if len(sizes) > 1 and not _is(main, "ProductGroup"):
            title = soup.select_one("meta[property='og:title']")
            title = title["content"] if title else _text(main.get("name"))
            for n in sizes:
                name = _text(n.get("name")) or ""
                if name.startswith(title) and not n.get("size"):
                    n["size"], n["color"] = name[len(title):].strip(" -"), None  # already has both
            main = {**main, "name": title, "hasVariant": sizes}
        listing = _from_json_ld(main)
    if not listing or not listing.variants:
        listing = _from_tags(soup)
    if not listing.title or not listing.variants:
        if main:
            raise Unpriced("not for sale")
        raise ParseError("no product name and price found")
    for v in listing.variants:
        if v.was_price and v.was_price <= v.price:
            v.was_price = None
    return listing


def _page(node) -> str | None:
    offer = _first(node.get("offers"))
    url = _text(offer.get("url")) if isinstance(offer, dict) else None
    return url.partition("#")[0] if url else None


def _from_json_ld(main) -> Listing:
    listing = Listing(title=_text(main.get("name")) or "", brand=_text(main.get("brand")),
                      category=_text(main.get("category")), image_url=_text(main.get("image")))
    children = [n for n in _list(main.get("hasVariant")) if isinstance(n, dict)]
    found: dict[str, Variant] = {}
    for product in children or [main]:
        for offer in _list(product.get("offers")):
            if not isinstance(offer, dict):
                continue
            nested = [o for o in _list(offer.get("offers")) if isinstance(o, dict)]
            for one in nested or [offer]:
                if variant := _offer_variant(one, product):
                    if variant.key in found:  # shop reuses one code for every size
                        variant.key = f"{variant.key}:{variant.label or len(found)}"
                    found[variant.key] = variant
    listing.variants = list(found.values())
    # One barcode or part number cannot tell several sizes apart.
    for name in ("gtin", "mpn"):
        values = [getattr(v, name) for v in listing.variants]
        for v in listing.variants:
            if values.count(getattr(v, name)) > 1:
                setattr(v, name, None)
    return listing


def _from_tags(soup) -> Listing:
    def read(*selectors):
        for selector in selectors:
            if tag := soup.select_one(selector):
                if value := (tag.get("content") or tag.get("href") or tag.get_text(" ", strip=True)):
                    return value

    root = "[itemtype$='schema.org/Product'] "
    currency = read("meta[property='product:price:currency']", root + "[itemprop=priceCurrency]")
    if currency and currency.upper() != "GBP":
        raise ParseError(f"price is in {currency}, not GBP")
    price = pence(read("meta[property='product:price:amount']", "meta[property='og:price:amount']",
                       root + "[itemprop=price]"))
    listing = Listing(title=read("meta[property='og:title']", "h1") or "",
                      brand=read("meta[property='product:brand']", root + "[itemprop=brand]"),
                      image_url=read("meta[property='og:image']"))
    if price:
        sku = read(root + "[itemprop=sku]", "meta[property='product:retailer_item_id']")
        listing.variants = [Variant(
            key=sku or "default", price=price, sku=sku,
            in_stock=_stock(read("meta[property='product:availability']",
                                 root + "[itemprop=availability]")),
            gtin=clean_gtin(read(root + "[itemprop=gtin13]", root + "[itemprop=gtin]")),
            mpn=read(root + "[itemprop=mpn]"))]
    return listing


def parse_shopify(body: str) -> Listing:
    """Read Shopify's /products/<name>.js, where prices are already in pence."""
    try:
        data = json.loads(body)
        listing = Listing(title=data["title"], brand=data.get("vendor"), category=data.get("type"),
                          image_url=data.get("featured_image"))
        for v in data["variants"]:
            if not v["price"]:
                continue
            was = v.get("compare_at_price") or 0
            listing.variants.append(Variant(
                key=str(v["id"]), price=int(v["price"]),
                was_price=int(was) if was > v["price"] else None,
                label=None if v["title"] == "Default Title" else v["title"],
                sku=v.get("sku") or None, in_stock=v.get("available"),
                gtin=clean_gtin(v.get("barcode"))))
    except (ValueError, KeyError, TypeError) as e:
        raise ParseError(f"unexpected Shopify data: {e!r}") from e
    if not listing.variants:
        raise ParseError("no priced variants")
    return listing
