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
each, so `--limit 500` takes at least 17 minutes and `--limit 5000` at least 3 hours. In practice allow
about 2.5 seconds a page.

`search`, `compare` and `deals` ignore prices more than 14 days old, so fetch at least 2,000 pages per
shop each day to keep the whole of Winstanleys current.

### On a Windows PC

1. Download the code: Code, then Download ZIP, on the GitHub page. Unzip it.
2. Open the `windows` folder and double-click `setup.cmd`. It installs Python if needed.

It then fetches 1,000 pages per shop at 06:00 and 18:00, while you are signed in (a locked screen is
fine). A run missed while the PC was off or asleep starts when it is next on. Everything, including the
database `bikes.db`, is in the `BikeScraper` folder in your user folder. Nothing backs it up. In PowerShell:

    cd ~\BikeScraper
    .\bikescraper status
    .\bikescraper search shimano cassette
    Start-ScheduledTask "Bike price scraper"        # run now, in the background
    Unregister-ScheduledTask "Bike price scraper"   # stop the timed runs

To update, download the code and run `setup.cmd` again. It keeps the database.

### On a server

Use any host that offers Ubuntu 24.04 and startup scripts (cloud-init). 1 GB of
memory is enough. On DigitalOcean, for example:

1. Create an account and choose Create, then Droplets.
2. Region: London. Image: Ubuntu 24.04. Size: Basic, 1 GB.
3. Authentication: a password or an SSH key.
4. Under Additional Options, turn on Startup scripts and paste in all of `deploy/cloud-init.yaml`.
5. Create it. Setup takes a few minutes after the server starts.

The repository must be public for step 4 to work. The setup:

- fetches 1,000 pages per shop at about 06:00 and 18:00 UK time
- keeps the database in Postgres on the server, with a backup each night for the last 7 days. The backups
  are on the same server, so they do not cover losing the server itself.

On the server, as root:

    bikescraper status                      # and search, compare, deals
    systemctl start --no-block bikescraper  # run now
    systemctl list-timers                   # next runs
    journalctl -u bikescraper               # what past runs printed
    cd /opt/bikescraper && git pull && deploy/setup.sh   # update the code

Change the times in `deploy/bikescraper.timer`, and the page limit in `deploy/bikescraper.service`.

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
