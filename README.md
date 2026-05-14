# AI Startup Tracker

Scrapes the web for AI-native startups that have raised $5M+ in the past 90 days, enriches them with Crunchbase data, and serves a filterable dashboard at `localhost:8000`.

## Setup

```bash
python3 -m pip install --break-system-packages -r requirements.txt
```

Optionally, add an Anthropic API key to `.env` to improve classification accuracy on borderline companies:

```
ANTHROPIC_API_KEY=sk-ant-...
```

## Usage

```bash
# Run the full scraping pipeline (takes ~10–20 min)
python3 main.py scrape
python3 main.py scrape --days 60   # custom look-back window

# Start the web dashboard
python3 main.py serve              # http://localhost:8000
python3 main.py serve --port 8080
```

Running `scrape` then `serve` is the standard workflow. The scraper populates `companies.db`; the dashboard reads from it.

## Dashboard

Filter by minimum funding amount, headcount, days back, AI-native toggle, and keyword search. The "Run Scrape" button triggers a fresh scrape in the background and streams live progress.

## How It Works

**Discovery** — Polls 14 targeted Google News RSS queries (hitting PR Newswire, Business Wire, TechCrunch, GlobeNewswire, VC firm announcements, etc.) plus 6 direct RSS feeds. Extracts company name, funding amount, round type, and investors from headlines and article pages.

**Enrichment** — Fetches each company's public Crunchbase page to pull headcount, description, website, and location.

**Classification** — Keyword-scores the combined description, headline, and RSS summary against AI signal terms. Borderline cases are escalated to `claude-haiku-4-5-20251001` when `ANTHROPIC_API_KEY` is set.

**Filters applied:** raised $5M+, at least 15 employees (when headcount data is available), funded within the look-back window.

## Data

Stored in `companies.db` (SQLite, auto-created). Deduplicated on `(name, funding_date)`. Run `scrape` multiple times safely — existing records are updated, not duplicated.
