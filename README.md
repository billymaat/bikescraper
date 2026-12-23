# Bike price scrapers

Collects prices from Merlin, Sigma Sports, Tredz, Winstanleys, Biketart and Balfe's into one database.

Tested on live pages from all six shops on 23 December 2026. Shops change their pages now and then:
a run that finds no prices on 10 pages in a row stops and says so, and `status` shows it.

## Use

Needs Python 3.11 or later.

    pip install -e ".[postgres,dev]"
    bikescraper scrape tredz --limit 20     # one shop, 20 pages
    bikescraper scrape                      # every shop, 500 pages each
    bikescraper status
    bikescraper search shimano cassette
    bikescraper compare
    bikescraper deals --min 40
    pytest

Data goes to `bikes.db` in the current folder. Set `DATABASE_URL` to a `postgresql://` address to use
Postgres instead.

## Timed runs

The six shops list about 74,000 product pages, from 4,000 at Balfe's to 25,000 at Winstanleys. Each run
fetches the pages it has not seen for longest. Shops run side by side, at one request every two seconds
each, so `--limit 500` takes at least 17 minutes and `--limit 5000` at least 3 hours.

`search`, `compare` and `deals` ignore prices more than 14 days old, so fetch at least 2,000 pages per
shop each day to keep the whole of Winstanleys current. For example, with cron:

    0 6,18 * * * cd /path/to/bikescraper && .venv/bin/bikescraper scrape --limit 1000

## Tables

- `shops`, `scrape_runs`: who and when
- `pages`: every product address found, and when it was last fetched
- `listings`: a product page at one shop
- `variants`: each size or colour on it, with the current price in pence
- `price_history`: a row whenever a price or stock level changes
- `products`: links the same item across shops, by barcode, then by brand and part number

## Known gaps

- Balfe's pages give one price and no barcode, part number or size list, so its items appear in `search`
  and `deals` but not `compare`.
- Merlin gives part numbers but no barcodes, so it matches only shops that give part numbers too. So far
  that is Sigma Sports.

## Behaviour towards shops

It obeys robots.txt, waits between requests, and stops a shop's run if it answers 401, 403 or 429.

Checked 23 December 2026: Sigma Sports' terms ban commercial use of its site, and Biketart's ask for
written consent before linking to it. Get permission, or use affiliate feeds, before a public website
shows their data.

## Adding a shop

Add an entry to `bikescraper/shops.py` with its sitemap and the pattern of its product addresses.
If the standard reader misses anything, add one to `shop_pages.py`.
