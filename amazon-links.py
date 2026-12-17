"""
STEP 1 of 2: collect product links from Amazon search results.

What it does:
  1. Opens a real browser (Scrapling StealthySession) - ONE browser for all pages.
  2. Visits search result pages one by one (slow, with a pause between pages).
  3. Collects every product link, cleans it to https://www.amazon.com/dp/ASIN
  4. Saves to product_links.csv after EVERY page.
  5. If Amazon shows a CAPTCHA / robot check / blocked page, it STOPS and tells you.
     It does NOT try to solve or bypass it. Links already saved stay saved.

Run:  python amazon_links.py
"""

from __future__ import annotations

import csv
import logging
import re
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import unquote

from scrapling.fetchers import StealthySession

# =============================================================================
# >>> CHANGE THESE (everything you need to edit is in this box) <<<
# =============================================================================
KEYWORD = "furniture dolly"          # CHANGE: what you search for on Amazon
DOMAIN = "www.amazon.com"           # CHANGE only for other Amazon countries
PAGES = 2                           # CHANGE: how many result pages (keep small!)
OUTPUT_FILE = "product_links.csv"   # file that script 2 will read
DELAY_SECONDS = 6                   # pause between pages (do not go lower)
SKIP_SPONSORED = True               # True = ignore sponsored ads, False = keep them

# Leave EMPTY for now. After you send me one result card's HTML, I will give you
# the exact value (it limits link-collecting to real search results only).
RESULT_CARD_SELECTOR = ""

# Search URL. {page} is replaced with 1, 2, 3... UNVERIFIED on live Amazon -
# see "check page 2 URL" in the instructions.
SEARCH_URL_TEMPLATE = "https://{domain}/s?k={keyword}&page={page}"
# =============================================================================

MAX_PAGES_HARD_LIMIT = 5            # safety cap, cannot be exceeded
BROWSER_TIMEOUT_SECONDS = 45

# Text that appears on Amazon's "robot check" / blocked pages.
BLOCK_MARKERS = (
    "enter the characters you see below",
    "type the characters you see in this image",
    "sorry, we just need to make sure you're not a robot",
    "/errors/validatecaptcha",
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
)

ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)")

log = logging.getLogger("amazon_links")
log.setLevel(logging.INFO)
log.propagate = False
_h = logging.StreamHandler()
_h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log.addHandler(_h)


class BlockedError(Exception):
    """Amazon showed a CAPTCHA / robot check / blocked page."""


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


def extract_links(page, skip_sponsored: bool, card_selector: str = "") -> List[dict]:
    """Return [{'asin':..., 'url':...}] found on one search page (no duplicates)."""
    scope = page.css(card_selector) if card_selector else [page]
    found, seen = [], set()
    for area in scope:
        for a in area.css("a"):
            href = a.attrib.get("href") or ""
            if skip_sponsored and "/sspa/" in href:      # Amazon's sponsored redirect
                continue
            match = ASIN_RE.search(unquote(href))
            if not match:
                continue
            asin = match.group(1)
            if asin in seen:
                continue
            seen.add(asin)
            found.append({"asin": asin, "url": f"https://{DOMAIN}/dp/{asin}"})
    return found


def fetch(session, url: str):
    """Load one page in the browser. Returns the page or None on error."""
    try:
        return session.fetch(
            url,
            network_idle=True,
            timeout=BROWSER_TIMEOUT_SECONDS * 1000,   # browser timeout is in ms
        )
    except Exception as exc:
        log.error("Could not load %s: %s", url, exc)
        return None


def main() -> None:
    pages = min(PAGES, MAX_PAGES_HARD_LIMIT)
    keyword = KEYWORD.strip().replace(" ", "+")
    columns = ["asin", "url", "page", "keyword"]

    # Start a fresh file with just the header.
    with Path(OUTPUT_FILE).open("w", newline="", encoding="utf-8-sig") as fh:
        csv.DictWriter(fh, fieldnames=columns).writeheader()

    all_asins: set = set()
    total = 0
    try:
        with StealthySession(headless=True,
                             timeout=BROWSER_TIMEOUT_SECONDS * 1000,
                             network_idle=True) as session:
            for page_no in range(1, pages + 1):
                url = SEARCH_URL_TEMPLATE.format(domain=DOMAIN, keyword=keyword, page=page_no)
                log.info("Page %d/%d: %s", page_no, pages, url)

                page = fetch(session, url)
                if page is None:
                    log.error("Stopping: page could not be loaded.")
                    break

                check_blocked(page)   # raises BlockedError -> handled below

                links = extract_links(page, SKIP_SPONSORED, RESULT_CARD_SELECTOR)
                new = [l for l in links if l["asin"] not in all_asins]
                if not new:
                    log.warning("No new product links on this page. Stopping.")
                    break

                with Path(OUTPUT_FILE).open("a", newline="", encoding="utf-8-sig") as fh:
                    writer = csv.DictWriter(fh, fieldnames=columns)
                    for l in new:
                        all_asins.add(l["asin"])
                        writer.writerow({**l, "page": page_no, "keyword": KEYWORD})
                total += len(new)
                log.info("Saved +%d links (total %d) -> %s", len(new), total, OUTPUT_FILE)

                if page_no < pages:
                    time.sleep(DELAY_SECONDS)

    except BlockedError as exc:
        log.error("=" * 60)
        log.error("STOPPED: Amazon blocked this session. %s", exc)
        log.error("This script does not try to bypass it.")
        log.error("Links collected so far (%d) are saved in %s", total, OUTPUT_FILE)
        log.error("Wait a long time (hours), then try again with fewer pages.")
        log.error("=" * 60)
        return
    except KeyboardInterrupt:
        log.warning("Stopped by you (Ctrl+C). Links so far are saved.")

    if total == 0:
        log.error("0 links collected. Send me the page HTML (see instructions).")
    else:
        log.info("Done. %d links in %s", total, Path(OUTPUT_FILE).resolve())


if __name__ == "__main__":
    main()