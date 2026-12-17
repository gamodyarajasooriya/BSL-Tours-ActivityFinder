# BSL Tours — Activity Public Data Finder

A practical local web app and CLI tool built for **BSL Tours** to save hours of manual research. Upload your rate-request Excel workbook, and the app goes through the **Activities** sheet, searches online for publicly available contact details (**email, phone/WhatsApp, address, website**) and **public prices**, and exports an enriched Excel file—separating everything still missing into a ready-to-use **Needs Call List**.

---

## What It Generates

Your original Excel workbook—including all existing tabs and grey `BSL ref` columns—stays completely untouched. The exported `.xlsx` adds three summary tabs at the front:

1. **`Activity Public Data`** — Matched business/venue name, email, phone/WhatsApp, address, website, public cost, currency, price context snippet, source URL, provider used, and status (`Found (Contact + Price)`, `Partial (Contact Only)`, `Partial (Price Only)`, or `Needs Call`).
2. **`Needs Call List`** — Filtered list of every activity missing a contact or price, with blank columns (`Call Outcome / Net Rate`, `Called By / Date`) ready for your team to call directly.
3. **`Area Summary`** — Quick count of total activities, found contacts, emails, phones, and remaining calls per area.

---

## Quick Start (Clone & Run)

### 1. Clone the repository

```powershell
git clone https://github.com/gamodyarajasooriya/BSL-Tours-ActivityFinder.git
cd BSL-Tours-ActivityFinder
```

### 2. Create a virtual environment & install dependencies

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. (Optional) Add API keys for higher accuracy

The app works **out of the box with zero API keys** using free search and scraping. However, for full 400+ row batches, adding a free **Serper.dev** key (no credit card required) and an optional **Gemini** key gives much cleaner results.

Create a `.env` file by copying the template:
```powershell
Copy-Item .env.example .env
```
Then open `.env` and fill in the keys you want to use:
```env
GOOGLE_PLACES_API_KEY=
SERPER_API_KEY=your_serper_api_key_here
GEMINI_API_KEY=your_gemini_api_key_here
```
> Note: `.env` is listed in `.gitignore`, so your keys stay private on your machine.

### 4. Run the Web App

```powershell
python app.py
```
This starts a local server at **http://127.0.0.1:8000** and opens it automatically in your browser.

### 5. (Alternative) Run from the Command Line (CLI)

```powershell
# Test on one area with a 10-row limit
python cli.py --input "path\to\bsl_rates.xlsx" --areas Ella --limit 10

# Process the entire Activities sheet
python cli.py --input "path\to\bsl_rates.xlsx" --output "output\bsl_enriched.xlsx"
```
Useful CLI flags: `--areas`, `--limit`, `--no-scrape`, `--no-cache`.

---

## How to Use the Website

1. **Upload your Excel file:** Click **Choose file** under *1. Upload & Configure* and select your BSL Tours `.xlsx` workbook. The app reads the `Activities` tab and lists all available Sri Lankan areas with their row counts.
2. **Filter & test first:** Select one area (e.g., `Ella` or `Mirissa`) and keep **Max rows to process** at `15` for a quick test run, or set it to `0` to process all rows in the selected areas.
3. **API Keys (Optional):** If you already saved keys in `.env`, the sidebar shows `Active from .env: ...` automatically—you can leave the override boxes blank.
4. **Options:**
   - **Scrape matched websites for emails & prices** — keeps website scraping on so the app checks `/contact`, `/rates`, and `/prices` pages.
   - **Use local cache** — keeps caching on so previously found rows are reused instantly without spending API credits.
5. **Run & Review:** Click **Start Public Data Lookup**. Watch the live progress bar and preview results in the **All Processed** or **Needs Call List** tabs (you can also filter the table using the search box).
6. **Download:** Once complete, click **Download Enriched Excel (.xlsx)** to save the workbook.

---

## Tech Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Web Backend** | FastAPI + Uvicorn | Serves the local UI, handles `.xlsx` uploads, runs background lookup jobs |
| **Frontend UI** | Vanilla HTML / CSS / JS (`static/index.html`) | Zero-build browser dashboard with live progress polling and table filtering |
| **Excel Processing** | `openpyxl` | Reads `Activities` sheet, extracts URL slug hints, writes styled multi-tab `.xlsx` |
| **Web Scraping** | `httpx` + `BeautifulSoup4` + Regex | Fetches landing/contact/pricing pages; parses `mailto:`, `tel:`, `wa.me/`, Sri Lankan numbers, `schema.org` JSON-LD, and currency snippets |
| **Search & Places** | Serper.dev, Google Places API, DuckDuckGo HTML, OpenStreetMap Nominatim | Finds official websites, addresses, phones, and snippets |
| **AI Extraction (Optional)** | Google Gemini Flash (`gemini-flash-latest` / `gemini-flash-lite-latest`) | Structures messy scraped page text into clean JSON fields |
| **Config & Tests** | `python-dotenv`, `pytest` | Loads `.env` keys and runs the automated test suite (`python -m pytest -v`) |

---

## Search Priority & Automatic Fallback

When looking up an activity (building smart queries from `Activity` + `Area` + extra operator clues hidden in the website URL slug), the app follows this automatic chain:

1. **Google Places API (New)** — used first if `GOOGLE_PLACES_API_KEY` is set.
2. **Serper.dev (Google Places + Organic Search)** — used if Google Places isn't set (or fails).
3. **Free Fallback Mode (Automatic)** — if no API keys are provided **or if your Serper/Google credits run out**, the app automatically catches the HTTP error and falls back to:
   - **DuckDuckGo HTML Search** (finds official websites & snippets without an API key)
   - **OpenStreetMap Nominatim** (fills missing Sri Lankan addresses, phones, and websites)
4. **Website Scraping + Optional Gemini** — visits the matched official website (plus up to 2 relevant internal links like `/contact` or `/rates`) to extract emails, WhatsApp/phone numbers, addresses, and public prices.

You can check the **`Provider`** column in the output Excel to see whether a row came from `Serper.dev`, `Google Places API`, `DuckDuckGo Free Search`, or `OpenStreetMap Nominatim`.

---

## Comparison: Google Places vs. Serper.dev vs. Free Mode

| Feature | Free Mode (No API Key)<br>*(DuckDuckGo + OSM + Scraping)* | **Serper.dev** *(Recommended)*<br>*(Google Search + Places)* | **Google Places API (New)**<br>*(Official Google Maps)* |
|---|---|---|---|
| **Cost / Credit Card** | Free / No card required | **Free 2,500 queries** / **No card required** | 1,000 free Enterprise calls/month / **Card required** |
| **Coverage for 422 Rows** | Unlimited, but risks throttling | **Covers all 422 rows** (~850 queries used) | Covers all 422 rows within monthly free cap |
| **Phone & Address Accuracy** | Low–Medium (depends on website) | **High** (Google Places + Search) | **Highest** (Official Google Maps database) |
| **Finding Public Prices** | Only if official site loads cleanly | **Best** (Google search snippets + websites) | Does not return prices (relies on scraping) |
| **Rate-Limit / Block Risk** | Higher on large batches (`0.8s` delay) | Very low | Very low |

---

## Smart Caching (Saves Time & API Credits)

Results are saved locally to `cache/lookup_cache.json`, keyed by **`provider_mode::search_query`** (not by Excel row number). This gives you several practical benefits:

* **Re-uploading the same Excel doesn't waste credits:** Already-matched rows load instantly from the local cache without calling Serper or scraping again.
* **Adding new rows or re-sorting works cleanly:** If you add 20 new activities to your Excel file and re-upload it, old rows load from cache and **only the new rows** are searched online.
* **Unmatched rows get a second chance:** Rows that returned `None (No public match)` are **not** saved to the cache, so re-uploading lets the app try them again.
* **Upgrading from Free Mode to an API key:** Because cache keys include the mode prefix (`free_web::...` vs. `serper::...`), adding a Serper or Google Places key automatically runs fresh, higher-accuracy lookups instead of reusing old free-mode results.
* **Force a fresh check anytime:** Simply untick **"Use local cache"** in the Web UI (or pass `--no-cache` in the CLI) to re-fetch everything live from the internet.

---

## How Gemini API Prevents Hallucinations

Because this data is used for real supplier outreach and quoting, the app enforces strict guardrails so Gemini **never makes up** fake phone numbers, emails, or prices:

1. **Grounded Context Only:** Gemini is never asked open-ended questions from memory—it only runs when `raw_text` (actual search snippets + scraped website text) exists.
2. **Strict Prompt + `temperature: 0.0`:** Uses deterministic decoding (`temperature: 0.0`, strict JSON output) with explicit instructions to return `""` for any field not clearly stated in the text.
3. **Deterministic Sources Take Priority:** Emails, phones, and addresses already found by Places API, `schema.org` JSON-LD, or HTML regex are never overwritten by Gemini.
4. **Python Post-Verification (`verify_gemini_grounding`):** Before accepting any value returned by Gemini, Python verifies it directly against the scraped source text:
   - **Email:** Must be valid (filtering out dummy addresses like `test1@gmail.com` or `demo@`) and appear verbatim in the scraped text.
   - **Phone:** The last 9 digits must actually exist in the scraped text's digits.
   - **Address & Name:** Key words must match the scraped text.
   - **Price:** The exact numeric price must appear in the scraped text (rejecting invented numbers).

---

## Current Limitations

* **Public Selling Prices vs. DMC Net Rates:** Websites display public retail prices (e.g., per adult or per jeep), not contracted B2B/DMC net rates. Use the extracted public cost as a reference, and use the **Needs Call List** to request net rates.
* **Generic Tour Ideas vs. Specific Venues:** Named places (e.g., *Flying Ravana*, *Pedro Tea Estate*, *Wilpattu Safari*) match cleanly to official operators. Very generic activities (e.g., *Sunset Beach Walk*, *Street Food Tour*) may match a representative local operator or end up on the **Needs Call List**.
* **JavaScript-Only Websites:** Scraping uses lightweight `httpx` + `BeautifulSoup4` for speed (no headless browser). Sites that require JavaScript to render contact details or prices may miss some fields unless picked up via Google/Serper snippets.
* **Free Mode Throttling:** Running hundreds of rows without a Serper or Google Places key may hit DuckDuckGo bot limits; use an Area filter or a free Serper key for full-sheet runs.
* **Local Execution:** The app runs locally on `127.0.0.1:8000` and keeps active job status in memory—restarting the server clears the active UI table (though your cached lookups stay safe in `cache/lookup_cache.json`).

---

## Running Tests

```powershell
python -m pytest -v
```
