"""One scraper per shop. Each says how to find product pages and read them."""
import re
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from .parse import Listing, parse_product_page, parse_shopify
from .shop_pages import (parse_balfes, parse_merlin, parse_sigma, parse_tredz,
                         parse_winstanleys)


@dataclass(frozen=True)
class Shop:
    slug: str
    name: str
    base_url: str
    sitemap: str
    product_url: str                  # regex; group 1 is the shop's own id
    child_sitemap: str = r"."         # regex; which sitemaps in an index to open
    delay: float = 2.0                # seconds between requests
    data_url: Callable[[str], str] = lambda url: url
    parse: Callable[[str], Listing] = parse_product_page

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname.removeprefix("www.")

    def owns(self, url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme == "https" and (parts.hostname or "").removeprefix("www.") == self.host

    def external_id(self, url: str) -> str | None:
        match = re.search(self.product_url, url)
        return match.group(1) if match and self.owns(url) else None


SHOPS = {shop.slug: shop for shop in [
    Shop("merlin", "Merlin Cycles", "https://www.merlincycles.com",
         "https://www.merlincycles.com/sitemapindex.xml", r"-(\d+)\.html$",
         child_sitemap=r"/en-gb/sitemap(?!Static)", parse=parse_merlin),
    Shop("sigma", "Sigma Sports", "https://www.sigmasports.com",
         "https://www.sigmasports.com/sitemap.xml", r"\.com/(?:.*/)?([^/?]+)/?$",
         child_sitemap=r"/products\.xml", parse=parse_sigma),
    Shop("tredz", "Tredz", "https://www.tredz.co.uk",
         "https://www.tredz.co.uk/sitemaps2/sitemap-index.xml", r"_(\d+)\.htm$",
         child_sitemap=r"/products\.xml", parse=parse_tredz),
    Shop("winstanleys", "Winstanleys Bikes", "https://winstanleysbikes.co.uk",
         "https://winstanleysbikes.co.uk/sitemap.xml", r"\.co\.uk/([^/?]+)$",
         child_sitemap=r"/sitemap-products-", parse=parse_winstanleys),
    Shop("biketart", "Biketart", "https://www.biketart.com",
         "https://www.biketart.com/sitemap.xml", r"/products/([^/?]+)$",
         child_sitemap=r"/sitemap_products_",
         data_url=lambda url: url + ".js", parse=parse_shopify),
    Shop("balfes", "Balfe's Bikes", "https://www.balfesbikes.co.uk",
         "https://www.balfesbikes.co.uk/sitemap.xml", r"__(\d+)/?$",
         parse=parse_balfes),
]}
