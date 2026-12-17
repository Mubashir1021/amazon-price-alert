# Amazon Price Tracker

A Python web scraper that searches Amazon for a keyword, collects product data, and emails you when a brand's price changes.

Instead of checking Amazon manually every day, you run the tracker once a day. It compares today's prices with yesterday's prices and sends one email listing only the brands that changed — old price, new price, and the change in dollars and percent.

## What it does

1. **Search** — `amazon_links.py` searches amazon.com for your keyword and saves every product page (PDP) link to `product_links.csv`.
2. **Scrape** — `amazon_details.py` opens each PDP one by one and saves brand, price, list price, rating, review count, bought in past month, Best Sellers Rank, availability, seller and category to a fresh `product_details.csv`.
3. **Compare and alert** — `price_alert.py` compares today's prices by brand with yesterday's prices in `price_history.csv`. If any price changed, it emails the list. If nothing changed, it sends no email. Then it updates `price_history.csv` with today's prices.

```text
keyword
   |
   v
amazon_links.py  ->  product_links.csv
   |
   v
amazon_details.py  ->  product_details.csv  (fresh every run)
   |
   v
price_alert.py  +  price_history.csv  (yesterday: brand, price only)
   |
   +--> price changed?  ->  email: brand, seller, old -> new, $ and % change
   +--> no change?      ->  no email
   |
   v
price_history.csv updated with today's prices
```

## Features

- Keyword search on amazon.com (USA market, prices in USD)
- One row per product in a clean CSV that opens in Excel
- Daily price comparison by brand name
- Email alert only when a price changes — no daily spam
- Change shown as old price, new price, dollar change and percent change
- `price_history.csv` keeps only 2 columns: `brand`, `price`
- Slow, paced requests with a real browser session (Scrapling `StealthySession`)
- Stops and reports on a CAPTCHA / robot-check page instead of trying to bypass it
- Save-as-you-go: every finished product is written to the CSV immediately

## Project structure

```text
amazon-price-tracker/
├── amazon_links.py          # Step 1: keyword search -> product_links.csv
├── amazon_details.py        # Step 2: PDP scrape -> product_details.csv
├── price_alert.py           # Step 3: compare + email + update history
├── requirements.txt
├── .gitignore
├── sample_product_details.csv
├── sample_price_history.csv
└── README.md
```

Files created when you run it (not committed to GitHub):

```text
product_links.csv     # links from step 1
product_details.csv   # today's product data from step 2
price_history.csv     # yesterday's brand + price, from step 3
```

## Setup

```bash
git clone https://github.com/Mubashir1021/amazon-price-tracker.git
cd amazon-price-tracker
python -m venv venv
```

Activate the virtual environment:

```powershell
# Windows PowerShell
venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Configuration

Fill in the config box at the top of `price_alert.py`:

```python
SENDER_EMAIL = "your-email@gmail.com"
RECEIVER_EMAIL = "your-email@gmail.com"
APP_PASSWORD = "xxxx xxxx xxxx xxxx"
```

`APP_PASSWORD` is a Gmail App Password, not your normal Gmail password. Create it in Google Account → Security → 2-Step Verification → App passwords.

Never commit your real email password to GitHub. The copy in this repo contains placeholders only, and `.gitignore` keeps your local CSV data out of the repo.

In `amazon_details.py`, set `MAX_PRODUCTS = 5` for a first test run, then set it back to `0` to scrape every link.

## How to run

Run the three scripts in order, once a day:

```bash
python amazon_links.py
python amazon_details.py
python price_alert.py
```

**First run:** `price_history.csv` does not exist yet, so `price_alert.py` creates it from today's prices and sends no email.

**From tomorrow:** `price_alert.py` compares today's fresh prices with yesterday's `price_history.csv`, emails any changes, then updates the history file.

Example alert email:

```text
Amazon price changes - 2026-12-07

2 brand(s) changed price since yesterday:

- VEVOR (seller: Sold by VEVOR, ASIN: B001)
  $24.99 -> $29.99 (+5.00, +20.01%, up)
- Cosco (seller: Sold by Cosco, ASIN: B003)
  $39.99 -> $34.99 (-5.00, -12.50%, down)
```

## Output

`product_details.csv` — one row per product:

| Column | Notes |
| --- | --- |
| `asin`, `url`, `keyword`, `page` | Copied from `product_links.csv` |
| `brand` | Product brand |
| `price` | Current price, e.g. `$24.99` |
| `list_price` | Struck-through price, when shown |
| `rating` | e.g. `4.5` |
| `review_count` | Number of ratings |
| `bought_past_month` | e.g. `2K+ bought in past month`, when shown |
| `best_sellers_rank` | e.g. `#1,234 in Furniture Dollies` |
| `availability` | e.g. `In Stock` |
| `sold_by` | Seller name |
| `category` | Breadcrumb trail |

See `sample_product_details.csv` for an example.

`price_history.csv` — only 2 columns, always yesterday's prices:

```csv
brand,price
VEVOR,24.99
MaxxHaul,19.99
Cosco,39.99
```

See `sample_price_history.csv` for an example.

## Notes

- Amazon does not publish exact sales numbers on product pages. Best Sellers Rank and "bought in past month" are the closest signals shown, so the tracker saves both when present.
- Comparison is by brand name. If the same brand appears on two or more products, the first price for that brand is kept.
- A brand with no price today is skipped. A brand seen for the first time is listed as new in the email, not as a price change.
- Keep the delay between products. Do not run step 1 and step 2 at the same time.

## Tech stack

- Python
- Scrapling (`StealthySession`)
- CSV output
- Gmail SMTP for email alerts

## Author

Built by Mubashir — Python web scraping for e-commerce price monitoring, product research and competitor tracking.
