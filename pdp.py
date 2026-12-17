"""
STEP 2 of 2: scrape product details for the links collected in step 1.

What it does:
  1. Reads product_links.csv (made by amazon_links.py: asin, url, page, keyword).
  2. Opens ONE real browser (Scrapling StealthySession) for all products.
  3. Visits each product page slowly (pause + small random extra pause).
  4. Extracts brand, price, list price, rating, review count,
     bought-in-past-month, Best Sellers Rank, availability, seller
     and category, and saves ONE row per product to
     product_details.csv - saved after EVERY product, so a stop loses
     nothing. Only products scraped successfully are saved: a product
     whose page fails to load (or has no title) gets NO row, so the
     next run retries it automatically.
  5. If Amazon shows a CAPTCHA / robot check / blocked page, it STOPS
     and tells you. It does NOT try to solve or bypass it.

DAILY PRICE TRACKING - why this file is fresh every run:
  For price comparison, tomorrow's run must re-scrape every product
  and get today's prices. So this script does NOT skip products
  already saved. Every run deletes the old product_details.csv and
  starts a fresh one. Run price_alert.py AFTER this script - it
  compares this fresh CSV file with price_history.csv (brand +
  price only, from yesterday), emails any price changes, then
  updates price_history.csv with today's prices.

  Daily order:
    1. python amazon_details.py
    2. python price_alert.py

About "sales": Amazon does NOT publish exact sales numbers anywhere
on the product page. The two closest things it does show are:
  - Best Sellers Rank (BSR), e.g. "#1,234 in Furniture Dollies" -
    the standard proxy for sales volume.
  - "2K+ bought in past month" - shown on many (not all) products.
Both are saved when present. If a product shows neither, those
columns stay empty - that is normal, not an error.

About reviews: the star rating and total ratings count are on the
page. Full review TEXT is not shown to logged-out visitors on
amazon.com, so this script does not collect it.

Run:  python amazon_details.py
"""

from __future__ import annotations

import csv
import logging
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from scrapling.fetchers import StealthySession
from scrapling.parser import Selector

# =============================================================================
# >>> CHANGE THESE (everything you need to edit is in this box) <<<
# =============================================================================
INPUT_FILE = "product_links.csv"    # made by amazon_links.py - do not rename
OUTPUT_FILE = "product_details.csv"  # fresh file every run (see note above)
MAX_PRODUCTS = 5                    # 0 = scrape every link in the file.
                                    # FIRST RUN: set to 5 to test, then 0.
DELAY_SECONDS = 6                   # pause between products (do not go lower)
DELAY_JITTER_SECONDS = 3            # extra random pause 0-3s (looks less robotic)
RETRY_ATTEMPTS = 2                  # retries for ONE product page that fails
RETRY_DELAY_SECONDS = 10            # pause before each retry
# =============================================================================

BROWSER_TIMEOUT_SECONDS = 45        # same as step 1

# Text that appears on Amazon's "robot check" / blocked pages.
BLOCK_MARKERS = (
    "enter the characters you see below",
    "type the characters you see in this image",
    "sorry, we just need to make sure you're not a robot",
    "/errors/validatecaptcha",
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
)

OUTPUT_COLUMNS = [
    "asin", "url", "keyword", "page",
    "brand", "price", "list_price",
    "rating", "review_count",
    "bought_past_month", "best_sellers_rank",
    "availability", "sold_by", "category",
]

log = logging.getLogger("amazon_details")
log.setLevel(logging.INFO)
log.propagate = False
_h = logging.StreamHandler()
_h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log.addHandler(_h)


class BlockedError(Exception):
    """Amazon showed a CAPTCHA / robot check / blocked page."""


# -----------------------------------------------------------------------------
# Small text helpers
# -----------------------------------------------------------------------------

def clean(text: Optional[str]) -> str:
    """One line, single spaces, no leading/trailing space. '' if missing."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def all_text(element: Selector) -> str:
    """All text inside an element, including text in nested tags.

    Scrapling's `.text` only returns an element's OWN text, so for a
    container like an <li> it comes back empty - get_all_text() is the
    one that includes the children.
    """
    return clean(element.get_all_text())


def first_text(page: Selector, selectors: List[str]) -> str:
    """First non-empty text found from a list of CSS selectors (in order).

    Scrapling: page.css('sel::text').get() returns the first matching
    text, or None when nothing matches.
    """
    for selector in selectors:
        value = clean(page.css(f"{selector}::text").get())
        if value:
            return value
    return ""


def parse_rating(text: str) -> str:
    """'4.5 out of 5 stars' -> '4.5'. Returns '' when it cannot parse."""
    match = re.search(r"(\d+(?:\.\d+)?)\s+out of 5", text)
    return match.group(1) if match else ""


def parse_count(text: str) -> str:
    """'1,234 ratings' -> '1234'. Returns '' when it cannot parse."""
    match = re.search(r"([\d,]+)\s+ratings?", text)
    return match.group(1).replace(",", "") if match else ""


def page_text(page) -> str:
    """Whole page as lowercase text (works with Scrapling Response/Selector)."""
    body = getattr(page, "body", None)
    if isinstance(body, bytes):
        return body.decode("utf-8", "ignore").lower()
    if isinstance(body, str) and body:
        return body.lower()
    return str(getattr(page, "html_content", "")).lower()


def check_blocked(page) -> None:
    """Raise BlockedError if this looks like a CAPTCHA / blocked page."""
    status = getattr(page, "status", 200)
    if status in (429, 503):
        raise BlockedError(f"Amazon answered with HTTP {status} (usually a block).")
    text = page_text(page)
    for marker in BLOCK_MARKERS:
        if marker in text:
            raise BlockedError(f"Robot-check page detected (found: '{marker}').")


# -----------------------------------------------------------------------------
# Field parsers (each returns '' when the field is not on the page)
# -----------------------------------------------------------------------------

def parse_brand(page: Selector) -> str:
    """Brand from the byline under the title, e.g. 'Visit the VEVOR Store'."""
    byline = first_text(page, ["#bylineInfo", "#bylineInfo_feature_div"])
    match = re.search(r"Visit the (.+?) Store", byline)
    if match:
        return match.group(1)
    match = re.search(r"Brand:\s*(.+)", byline)
    if match:
        return match.group(1)
    # Fallback: the "Brand" row in the product-details table.
    for row in page.css("#productDetails_detailBullets_sections1 tr"):
        cells = [all_text(c) for c in row.css("th, td")]
        if len(cells) >= 2 and cells[0].lower() == "brand":
            return cells[1]
    return ""


def parse_bsr(page: Selector) -> str:
    """Best Sellers Rank line, e.g. '#1,234 in Furniture Dollies'."""
    areas = list(page.css("#detailBulletsWrapper_feature_div li"))
    areas += list(page.css("#detailBullets_feature_div li"))
    areas += list(page.css("#productDetails_detailBullets_sections1 tr"))
    for area in areas:
        text = all_text(area)
        if "Best Sellers Rank" in text:
            # Keep everything from the '#' onwards, drop the label itself.
            match = re.search(r"(#.*)", text)
            return match.group(1) if match else text
    return ""


def parse_bought_past_month(page: Selector) -> str:
    """'2K+ bought in past month' (only shown on some products)."""
    faceout = first_text(page, ["#socialProofingAsinFaceout_feature_div"])
    match = re.search(r"([\d,]+K?\+?\s*bought in past month)", faceout, re.I)
    if match:
        return match.group(1)
    # Fallback: scan spans anywhere on the page.
    for span in page.css("span"):
        match = re.search(
            r"([\d,]+K?\+?\s*bought in past month)", all_text(span), re.I
        )
        if match:
            return match.group(1)
    return ""


def parse_category(page: Selector) -> str:
    """Breadcrumb trail, e.g. 'Tools & Home Improvement > ... > Dollies'."""
    crumbs = [
        clean(t)
        for t in page.css(
            "#wayfinding-breadcrumbs_feature_div li a::text"
        ).getall()
    ]
    return " > ".join(c for c in crumbs if c)


def parse_product(page: Selector) -> Dict[str, str]:
    """Extract every field from one loaded product page.

    The title is still read here, but only to check the page really
    loaded (no title = no product data) and for the log line - it is
    NOT saved to the CSV.
    """
    title = first_text(page, ["#productTitle"])
    price = first_text(page, [
        "#corePriceDisplay_desktop_feature_div span.a-price span.a-offscreen",
        "#priceblock_ourprice",
        "#priceblock_dealprice",
        "span.a-price span.a-offscreen",
    ])
    list_price = first_text(page, [
        "#listPrice",
        "#priceblock_listprice",
        "span.a-text-price span.a-offscreen",
    ])
    rating = parse_rating(first_text(page, [
        "#acrPopover span.a-icon-alt",
        "#averageCustomerReviews span.a-icon-alt",
    ]))
    review_count = parse_count(first_text(page, ["#acrCustomerReviewText"]))
    availability = first_text(page, ["#availability span"])
    sold_by = first_text(page, ["#merchant-info"])

    return {
        "title": title,
        "brand": parse_brand(page),
        "price": price,
        "list_price": list_price,
        "rating": rating,
        "review_count": review_count,
        "bought_past_month": parse_bought_past_month(page),
        "best_sellers_rank": parse_bsr(page),
        "availability": availability,
        "sold_by": sold_by,
        "category": parse_category(page),
    }


# -----------------------------------------------------------------------------
# CSV helpers (fresh file every run - see the note at the top)
# -----------------------------------------------------------------------------

def load_input_links() -> List[dict]:
    """Read product_links.csv. Needs at least 'asin' and 'url' columns."""
    path = Path(INPUT_FILE)
    if not path.exists():
        raise FileNotFoundError(
            f"{INPUT_FILE} not found in this folder. Run amazon_links.py first."
        )
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    links = [r for r in rows if (r.get("asin") or "").strip()
             and (r.get("url") or "").strip()]
    return links


def ensure_output_file() -> None:
    """Start a FRESH product_details.csv with only the header row.

    Yesterday's file is deleted first - price_alert.py already saved
    yesterday's brand + price into price_history.csv, so nothing is
    lost.
    """
    path = Path(OUTPUT_FILE)
    if path.exists():
        path.unlink()
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        csv.DictWriter(fh, fieldnames=OUTPUT_COLUMNS).writeheader()


def append_row(row: dict) -> None:
    """Append ONE row immediately (so a stop never loses finished work)."""
    with Path(OUTPUT_FILE).open("a", newline="", encoding="utf-8-sig") as fh:
        csv.DictWriter(fh, fieldnames=OUTPUT_COLUMNS).writerow(
            {c: row.get(c, "") for c in OUTPUT_COLUMNS}
        )


# -----------------------------------------------------------------------------
# Fetching
# -----------------------------------------------------------------------------

def fetch(session, url: str):
    """Load one page in the browser, with retries. None if it never loads."""
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            return session.fetch(
                url,
                network_idle=True,
                timeout=BROWSER_TIMEOUT_SECONDS * 1000,  # browser timeout is ms
            )
        except Exception as exc:
            log.warning("Load failed (attempt %d/%d) %s: %s",
                        attempt, RETRY_ATTEMPTS, url, exc)
            if attempt < RETRY_ATTEMPTS:
                time.sleep(RETRY_DELAY_SECONDS)
    return None


def main() -> None:
    links = load_input_links()
    if MAX_PRODUCTS > 0:
        links = links[:MAX_PRODUCTS]
    ensure_output_file()
    log.info("%d links in %s, fresh %s started (re-scraping all).",
             len(links), INPUT_FILE, OUTPUT_FILE)
    if not links:
        log.info("Nothing to do - no links in %s.", INPUT_FILE)
        return

    scraped = failed = 0
    try:
        with StealthySession(headless=True,
                             timeout=BROWSER_TIMEOUT_SECONDS * 1000,
                             network_idle=True) as session:
            for i, link in enumerate(links, 1):
                asin = (link.get("asin") or "").strip()
                url = (link.get("url") or "").strip()
                log.info("[%d/%d] %s", i, len(links), asin)

                page = fetch(session, url)
                base = {
                    "asin": asin, "url": url,
                    "keyword": link.get("keyword", ""),
                    "page": link.get("page", ""),
                }
                if page is None:
                    # No row is saved, so this product is retried next run.
                    failed += 1
                    log.error("  -> error: page did not load (not saved, will "
                              "retry next run).")
                else:
                    check_blocked(page)  # raises BlockedError -> handled below
                    fields = parse_product(page)
                    if not fields["title"]:
                        # No row is saved, so this product is retried next run.
                        failed += 1
                        log.warning("  -> no data: no title found on the page "
                                    "(not saved).")
                    else:
                        append_row({**base, **fields})
                        scraped += 1
                        log.info("  -> ok: %s | %s | rating %s (%s)",
                                 fields["title"][:60], fields["price"],
                                 fields["rating"] or "?",
                                 fields["review_count"] or "?")

                if i < len(links):
                    time.sleep(DELAY_SECONDS
                               + random.uniform(0, DELAY_JITTER_SECONDS))

    except BlockedError as exc:
        log.error("=" * 60)
        log.error("STOPPED: Amazon blocked this session. %s", exc)
        log.error("This script does not try to bypass it.")
        log.error("Products saved so far are in %s - just re-run the", OUTPUT_FILE)
        log.error("script later and it will re-scrape all products.")
        log.error("Wait a long time (hours), then try again with fewer products.")
        log.error("=" * 60)
        return
    except KeyboardInterrupt:
        log.warning("Stopped by you (Ctrl+C). Products so far are saved.")

    log.info("Done. %d scraped, %d failed, in %s",
             scraped, failed, Path(OUTPUT_FILE).resolve())
    log.info("Next step: python price_alert.py")


if __name__ == "__main__":
    main()
