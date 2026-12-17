"""
PRICE ALERT - step 3: compare today's prices with yesterday's.

Run this AFTER amazon_details.py, every day, in this order:
    1. python amazon_details.py     -> fresh product_details.csv
    2. python price_alert.py        -> this script

What it does:
  1. Reads today's product_details.csv (brand + price per product).
  2. Reads price_history.csv - ONLY 2 columns: brand, price.
     That file is yesterday's copy. On the very first run it does
     not exist yet, so this script just creates it and sends no email.
  3. Compares by BRAND name (exact name, case-insensitive).
     A brand is "changed" when yesterday's price and today's price
     are different.
  4. If any brand changed, emails the list: brand, seller, old price,
     new price, change in $ and change in %.
     If nothing changed, it sends NO email.
  5. THEN it updates price_history.csv with today's brand + price,
     so tomorrow compares against today. The old history is replaced,
     not appended - one row per brand, always yesterday's prices.

Notes:
  - A brand with no price today (empty price cell) is skipped: it
    cannot be compared, and it is not written to the history.
  - A brand seen for the first time today has no yesterday price,
    so it is listed as "new" in the email, not as a price change.
  - If the same brand appears on 2+ products, this script keeps the
    first price it sees for that brand. Brand must be unique per
    product for the comparison to be exact. If you later need
    per-product tracking, compare by ASIN instead - ask Muse.

Email setup (Gmail):
  - SENDER_EMAIL: your Gmail address.
  - APP_PASSWORD: a Gmail App Password, NOT your normal Gmail
    password. Create it at Google Account > Security > 2-Step
    Verification > App passwords. Keep it secret, never share it
    or put it in a public repo.
  - RECEIVER_EMAIL: where the alert goes (can be the same address).

Run:  python price_alert.py
"""

from __future__ import annotations

import csv
import logging
import re
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional

# =============================================================================
# >>> CHANGE THESE (everything you need to edit is in this box) <<<
# =============================================================================
PRODUCT_FILE = "product_details.csv"  # fresh file from amazon_details.py
HISTORY_FILE = "price_history.csv"    # only 2 columns: brand, price
SENDER_EMAIL = "xmarkmubashir@gmail.com"  # your Gmail address
RECEIVER_EMAIL = "mubashirnawaz1942@gmail.com"  # where the alert goes
APP_PASSWORD = "qhnu obgy ydva ezdk"  # Gmail App Password, not your password
# =============================================================================

SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 465  # SSL

log = logging.getLogger("price_alert")
log.setLevel(logging.INFO)
log.propagate = False
_h = logging.StreamHandler()
_h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log.addHandler(_h)


def parse_price(value) -> Optional[float]:
    """'$1,234.99' -> 1234.99, 24.99 -> 24.99, '' / None -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = str(value).strip()
    if not text:
        return None
    # Keep digits, dot and minus; drop $, commas, spaces, letters.
    text = re.sub(r"[^\d.\-]", "", text)
    if not text or text in (".", "-"):
        return None
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def money(value: Optional[float]) -> str:
    """24.99 -> '$24.99', None -> '-'."""
    return f"${value:.2f}" if value is not None else "-"


def clean_brand(value) -> str:
    """Brand name, one line, no extra spaces. '' if missing."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def load_today(path: str) -> List[dict]:
    """Today's products from product_details.csv.

    Returns one dict per product with a price:
    {brand, price, asin, sold_by}
    Products with no brand or no price are skipped (logged).
    """
    file = Path(path)
    if not file.exists():
        raise FileNotFoundError(
            f"{path} not found. Run amazon_details.py first."
        )
    with file.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return []
    for needed in ("brand", "price"):
        if needed not in (rows[0].keys() if rows else []):
            raise ValueError(f"{path} has no '{needed}' column.")

    today: List[dict] = []
    seen_brands: set = set()
    for row in rows:
        brand = clean_brand(row.get("brand"))
        price = parse_price(row.get("price"))
        if not brand:
            continue
        if price is None:
            log.warning("Skipped '%s': no price today.", brand)
            continue
        key = brand.lower()
        if key in seen_brands:
            log.warning(
                "Brand '%s' appears on 2+ products - keeping the first "
                "price only (see the note at the top of this file).", brand
            )
            continue
        seen_brands.add(key)
        today.append({
            "brand": brand,
            "price": price,
            "asin": (row.get("asin") or "").strip(),
            "sold_by": clean_brand(row.get("sold_by")),
        })
    return today


def load_history(path: str) -> Dict[str, dict]:
    """Yesterday's brand -> price, from price_history.csv.

    Returns {brand_lower: {brand, price}}. Empty dict if the file
    does not exist yet (first run).
    """
    file = Path(path)
    if not file.exists():
        return {}
    with file.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return {}
    if "brand" not in rows[0] or "price" not in rows[0]:
        raise ValueError(f"{path} must have 'brand' and 'price' columns.")

    history: Dict[str, dict] = {}
    for row in rows:
        brand = clean_brand(row.get("brand"))
        price = parse_price(row.get("price"))
        if not brand or price is None:
            continue
        history.setdefault(brand.lower(), {"brand": brand, "price": price})
    return history


def save_history(path: str, today: List[dict]) -> None:
    """Overwrite price_history.csv with today's brand + price only."""
    with Path(path).open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=["brand", "price"])
        writer.writeheader()
        for item in today:
            writer.writerow({"brand": item["brand"], "price": f"{item['price']:.2f}"})


def find_changes(today: List[dict], history: Dict[str, dict]):
    """Split today into changed, unchanged, and new brands."""
    changed, new = [], []
    for item in today:
        old = history.get(item["brand"].lower())
        if old is None:
            new.append(item)
        elif old["price"] != item["price"]:
            diff = round(item["price"] - old["price"], 2)
            pct = round(diff / old["price"] * 100, 2) if old["price"] else 0.0
            changed.append({**item, "old_price": old["price"],
                            "diff": diff, "pct": pct})
    return changed, new


def build_email_body(changed: List[dict], new: List[dict], run_date: str) -> str:
    """Plain-text email listing every changed brand."""
    lines = [
        f"Amazon price changes - {run_date}",
        "",
        f"{len(changed)} brand(s) changed price since yesterday:",
        "",
    ]
    for c in changed:
        arrow = "up" if c["diff"] > 0 else "down"
        lines.append(
            f"- {c['brand']} (seller: {c['sold_by'] or '-'}, ASIN: {c['asin'] or '-'})"
        )
        lines.append(
            f"  {money(c['old_price'])} -> {money(c['price'])} "
            f"({c['diff']:+.2f}, {c['pct']:+.2f}%, {arrow})"
        )
    if new:
        lines += ["", f"{len(new)} new brand(s) (no yesterday price):"]
        for item in new:
            lines.append(f"- {item['brand']}: {money(item['price'])}")
    lines += ["", "Compared with price_history.csv (yesterday's prices)."]
    return "\n".join(lines)


def send_email(subject: str, body: str) -> None:
    """Send one plain-text email through Gmail."""
    if "@" not in SENDER_EMAIL or APP_PASSWORD.startswith("xxxx"):
        raise ValueError(
            "Fill in SENDER_EMAIL, RECEIVER_EMAIL and APP_PASSWORD at the "
            "top of price_alert.py first (Gmail App Password, not your "
            "normal Gmail password)."
        )
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECEIVER_EMAIL
    msg.set_content(body)
    with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
        server.login(SENDER_EMAIL, APP_PASSWORD)
        server.send_message(msg)


def main() -> None:
    today = load_today(PRODUCT_FILE)
    log.info("%d brands with a price in %s.", len(today), PRODUCT_FILE)
    if not today:
        log.warning("No brands with a price today - nothing to compare.")
        return

    history = load_history(HISTORY_FILE)
    if not history:
        save_history(HISTORY_FILE, today)
        log.info("First run: %s did not exist, so it was created from "
                 "today's prices (%d brands). No email sent - tomorrow "
                 "this file is yesterday's price to compare against.",
                 HISTORY_FILE, len(today))
        return

    changed, new = find_changes(today, history)
    run_date = date.today().isoformat()

    if changed:
        body = build_email_body(changed, new, run_date)
        send_email(f"Amazon price changes: {len(changed)} brand(s) - {run_date}", body)
        log.info("Email sent to %s: %d brand(s) changed.", RECEIVER_EMAIL, len(changed))
        for c in changed:
            log.info("  %s: %s -> %s (%+.2f, %+.2f%%)",
                     c["brand"], money(c["old_price"]), money(c["price"]),
                     c["diff"], c["pct"])
    else:
        log.info("No price changes since yesterday - no email sent.")
        if new:
            log.info("%d new brand(s) today (no yesterday price).", len(new))

    # Update the history AFTER comparing, so tomorrow compares
    # against today. Do this even when nothing changed.
    save_history(HISTORY_FILE, today)
    log.info("%s updated with today's prices (%d brands).",
             HISTORY_FILE, len(today))


if __name__ == "__main__":
    main()
