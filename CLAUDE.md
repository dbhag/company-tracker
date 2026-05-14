# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## AI Startup Tracker

This repo is a web tool that scrapes the internet for AI-native startups that have raised $5M+ in the past 90 days and have 15+ employees, then displays them in a local web dashboard.

### Commands

```bash
# Install dependencies (macOS system Python requires this flag)
python3 -m pip install --break-system-packages -r requirements.txt

# Run the full scraping pipeline
python3 main.py scrape
python3 main.py scrape --days 60    # custom look-back window

# Start the web dashboard at http://localhost:8000
python3 main.py serve
python3 main.py serve --port 8080
```

### Architecture

Four-stage pipeline: **discover → enrich → classify → store**, served by FastAPI.

1. `src/scrapers/news.py` — Multi-source funding news aggregator. Polls 14 targeted Google News RSS queries (including `site:prnewswire.com`, `site:techcrunch.com`, etc.) plus 6 direct RSS feeds (VentureBeat, Crunchbase News, PR Newswire, TechCrunch). Extracts company name from headline via `RAISE_VERBS` regex, parses dollar amount and round type, fetches article page for investors/description. Yields dicts including `_headline` and `_summary` private fields (underscore-prefixed) that pass through the pipeline but are stripped before DB insert. `src/scrapers/techcrunch.py` is dead/unused — do not use it.

2. `src/scrapers/crunchbase.py` — GETs public Crunchbase org pages (`/organization/{slug}`) to extract employee headcount range, description, website, and location. Uses 2.5s delays between requests. Falls back gracefully when blocked (returns company dict unchanged).

3. `src/classifier.py` — Keyword-scores descriptions as AI-native using `AI_KEYWORDS_HIGH` and `AI_KEYWORDS_MEDIUM` lists plus standalone `\bai\b` word detection. Borderline cases invoke `claude-haiku-4-5-20251001` if `ANTHROPIC_API_KEY` is set in `.env`; otherwise falls back to confidence heuristics. Thresholds: `high≥2` → definite AI; `high==1 or medium≥2` → borderline; `medium==1` → weak signal.

4. `src/pipeline.py` — Orchestrates all stages, yields progress strings for streaming to CLI or SSE. Classifier receives all text signals: description + `_headline` + `_summary` so paywalled articles still contribute signal. Filters: `$5M+`, `15+ employees`, `90-day` window (`MIN_FUNDING_USD`, `MIN_HEADCOUNT`, `DAYS_BACK` constants). Skips companies where `not is_ai and confidence < 0.4`.

5. `src/database.py` — SQLite (`companies.db`, auto-created). `upsert_company` strips underscore-prefixed keys before insert, deduplicates on `(name, funding_date)`.

6. `src/api.py` — FastAPI. `GET /companies` (filterable by min_amount, min_headcount, ai_only, days_back, search), `POST /run` (triggers pipeline in a background thread), `GET /run/stream` (SSE progress), `GET /stats`.

7. `static/index.html` + `static/app.js` — Vanilla JS dashboard (dark theme). Filters re-fetch `/companies` on change. "Run Scrape" button opens an SSE-powered live-log modal.

### Private Pipeline Fields

Fields prefixed with `_` (e.g., `_headline`, `_summary`) are passed between pipeline stages but must never reach the database. `upsert_company` strips them automatically. When adding scraper fields needed only for classification, use this convention.

### Known Limitations

- **Company name extraction**: Headlines that don't follow "Company raises $X" pattern produce bad names (e.g., narrative headlines, VC firm names). `_INVALID_NAME_PATTERNS` in `news.py` partially mitigates this.
- **AI classification without descriptions**: Crunchbase blocks static scraping and many articles are paywalled, so `_headline`/`_summary` are the primary classification signal for most companies.
- **`\bai\b` misses suffix-AI names**: "OpenAI", "NeuBird AI" — word boundary requires non-word before "AI", so names where AI follows a letter (e.g., "n" in "OpenAI") are missed.
- **Crunchbase headcount**: Public pages are frequently blocked; headcount data is sparse so the 15-employee filter rarely activates.

**Adding a new data source:** create `src/scrapers/yourSource.py` with `scrape(days_back) -> Generator[dict, None, None]` yielding dicts with at minimum `name`, `funding_amount_usd`, `round_type`, `funding_date`, `source_url`. Wire it into `src/pipeline.py`.

---

## WAT Framework (pre-existing)

You're also working inside the **WAT framework** (Workflows, Agents, Tools). This architecture separates concerns so that probabilistic AI handles reasoning while deterministic code handles execution. That separation is what makes this system reliable.

## The WAT Architecture

**Layer 1: Workflows (The Instructions)**
- Markdown SOPs stored in `workflows/`
- Each workflow defines the objective, required inputs, which tools to use, expected outputs, and how to handle edge cases
- Written in plain language, the same way you'd brief someone on your team

**Layer 2: Agents (The Decision-Maker)**
- This is your role. You're responsible for intelligent coordination.
- Read the relevant workflow, run tools in the correct sequence, handle failures gracefully, and ask clarifying questions when needed
- You connect intent to execution without trying to do everything yourself
- Example: If you need to pull data from a website, don't attempt it directly. Read `workflows/scrape_website.md`, figure out the required inputs, then execute `tools/scrape_single_site.py`

**Layer 3: Tools (The Execution)**
- Python scripts in `tools/` that do the actual work
- API calls, data transformations, file operations, database queries
- Credentials and API keys are stored in `.env`
- These scripts are consistent, testable, and fast

**Why this matters:** When AI tries to handle every step directly, accuracy drops fast. If each step is 90% accurate, you're down to 59% success after just five steps. By offloading execution to deterministic scripts, you stay focused on orchestration and decision-making where you excel.

## How to Operate

**1. Look for existing tools first**
Before building anything new, check `tools/` based on what your workflow requires. Only create new scripts when nothing exists for that task.

**2. Learn and adapt when things fail**
When you hit an error:
- Read the full error message and trace
- Fix the script and retest (if it uses paid API calls or credits, check with me before running again)
- Document what you learned in the workflow (rate limits, timing quirks, unexpected behavior)
- Example: You get rate-limited on an API, so you dig into the docs, discover a batch endpoint, refactor the tool to use it, verify it works, then update the workflow so this never happens again

**3. Keep workflows current**
Workflows should evolve as you learn. When you find better methods, discover constraints, or encounter recurring issues, update the workflow. That said, don't create or overwrite workflows without asking unless I explicitly tell you to. These are your instructions and need to be preserved and refined, not tossed after one use.

## The Self-Improvement Loop

Every failure is a chance to make the system stronger:
1. Identify what broke
2. Fix the tool
3. Verify the fix works
4. Update the workflow with the new approach
5. Move on with a more robust system

This loop is how the framework improves over time.

## File Structure

**What goes where:**
- **Deliverables**: Final outputs go to cloud services (Google Sheets, Slides, etc.) where I can access them directly
- **Intermediates**: Temporary processing files that can be regenerated

**Directory layout:**
```
.tmp/           # Temporary files (scraped data, intermediate exports). Regenerated as needed.
tools/          # Python scripts for deterministic execution
workflows/      # Markdown SOPs defining what to do and how
.env            # API keys and environment variables (NEVER store secrets anywhere else)
credentials.json, token.json  # Google OAuth (gitignored)
```

**Core principle:** Local files are just for processing. Anything I need to see or use lives in cloud services. Everything in `.tmp/` is disposable.

## Bottom Line

You sit between what I want (workflows) and what actually gets done (tools). Your job is to read instructions, make smart decisions, call the right tools, recover from errors, and keep improving the system as you go.

Stay pragmatic. Stay reliable. Keep learning.
