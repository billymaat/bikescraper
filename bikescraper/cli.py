import argparse
import ctypes
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import func, select

from . import query
from .db import connect, scrape_runs, shops
from .scrape import scrape
from .shops import SHOPS


def money(p):
    return f"£{p / 100:,.2f}"


def show(row, extra=""):
    label = f" ({row['label']})" if row["label"] else ""
    title, brand = row["title"], row["brand"] or ""
    if not title.lower().startswith(brand.lower()):
        title = f"{brand} {title}"
    print(f"{money(row['price']):>10}  {row['shop']:<18} {title}{label}{extra}\n"
          f"{'':12}{row['url']}")


def keep_awake():
    """Stop Windows going to sleep partway through a run. It ends when this program does."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # continuous, system required


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bikescraper")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("scrape", help="fetch prices")
    p.add_argument("shops", nargs="*", metavar="shop", help=f"any of: {', '.join(SHOPS)}")
    p.add_argument("--limit", type=int, default=500, help="pages per shop (default 500)")
    p = sub.add_parser("search", help="find items across every shop")
    p.add_argument("words", nargs="+")
    sub.add_parser("compare", help="same item, different prices")
    p = sub.add_parser("deals", help="biggest discounts")
    p.add_argument("--min", type=int, default=30, help="minimum percent off (default 30)")
    sub.add_parser("status", help="last run for each shop")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if args.command == "scrape" and (bad := set(args.shops) - set(SHOPS)):
        parser.error(f"unknown shop: {', '.join(sorted(bad))}")
    engine = connect()

    if args.command == "scrape":
        problems = False
        keep_awake()
        slugs = list(dict.fromkeys(args.shops)) or list(SHOPS)
        # Shops run side by side. Each is still asked for only one page at a time.
        with ThreadPoolExecutor(len(slugs)) as pool:
            jobs = {pool.submit(scrape, engine, SHOPS[s], args.limit): s for s in slugs}
            for job in as_completed(jobs):
                slug, r = jobs[job], job.result()
                print(f"{slug}: {r['ok']} read, {r['failed']} failed, {r['known']} pages known"
                      + (f". Stopped: {r['error']}" if r["error"] else ""), flush=True)
                problems |= bool(r["error"] or r["failed"])
        return int(problems)

    with engine.connect() as conn:
        if args.command == "search":
            rows = query.search(conn, " ".join(args.words))
            for row in rows:
                show(row)
        elif args.command == "compare":
            rows = query.compare(conn)
            for name, offers in rows:
                print(name)
                for row in offers:
                    show(row)
        elif args.command == "deals":
            rows = query.deals(conn, args.min)
            for row in rows:
                show(row, f"  [{row['real_drop']}% below our recorded high, "
                          f"shop claims {row['claimed']}% off]")
        else:
            latest = select(func.max(scrape_runs.c.id)).group_by(scrape_runs.c.shop_id)
            rows = conn.execute(select(shops.c.name, scrape_runs).join(
                scrape_runs, scrape_runs.c.shop_id == shops.c.id)
                .where(scrape_runs.c.id.in_(latest))).mappings().all()
            for r in rows:
                print(f"{r['name']}: started {r['started_at']:%Y-%m-%d %H:%M} UTC, "
                      f"{r['pages_ok']} read, {r['pages_failed']} failed. {r['error'] or ''}")
        if not rows:
            print("Nothing found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
