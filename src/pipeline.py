"""
Orchestrates: discover → enrich (Crunchbase) → classify → store.
Emits progress strings via a generator so callers (CLI or SSE endpoint) can stream them.
"""

from typing import Generator

import httpx

from src import classifier, database
from src.scrapers import crunchbase, news as news_scraper

MIN_FUNDING_USD = 5_000_000
MIN_HEADCOUNT = 15
DAYS_BACK = 90


def run(days_back: int = DAYS_BACK) -> Generator[str, None, None]:
    database.init_db()

    yield "Initialised database."
    yield f"Discovering funding events across news sources (last {days_back} days)…"

    events = list(news_scraper.scrape(days_back=days_back))
    yield f"Found {len(events)} funding events. Filtering by ${MIN_FUNDING_USD/1e6:.0f}M+ threshold…"

    candidates = [e for e in events if (e.get("funding_amount_usd") or 0) >= MIN_FUNDING_USD]
    yield f"{len(candidates)} companies passed the funding threshold. Starting Crunchbase enrichment…"

    inserted = 0
    updated = 0
    skipped_headcount = 0
    skipped_ai = 0

    with httpx.Client(
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        },
        timeout=25,
    ) as client:
        for i, company in enumerate(candidates, 1):
            name = company["name"]
            yield f"[{i}/{len(candidates)}] Enriching: {name}"

            enriched = crunchbase.enrich(company, client)

            hmin = enriched.get("headcount_min")
            hmax = enriched.get("headcount_max")
            has_headcount = hmin is not None or hmax is not None
            meets_headcount = (hmax is not None and hmax >= MIN_HEADCOUNT) or (
                hmin is not None and hmin >= MIN_HEADCOUNT
            )

            if has_headcount and not meets_headcount:
                skipped_headcount += 1
                yield f"  → Skipped {name}: headcount {hmin}-{hmax} < {MIN_HEADCOUNT}"
                continue

            # Use every text signal available: description, article headline, RSS summary.
            # Headlines are the most reliable source when articles are paywalled.
            desc = " ".join(filter(None, [
                enriched.get("description", ""),
                company.get("_headline", ""),
                company.get("_summary", ""),
            ]))
            is_ai, confidence = classifier.classify(name, desc)
            enriched["is_ai_native"] = 1 if is_ai else 0
            enriched["ai_confidence"] = round(confidence, 3)

            if not is_ai and confidence < 0.4:
                skipped_ai += 1
                yield f"  → Skipped {name}: not AI-native (confidence {confidence:.0%})"
                continue

            _, was_inserted = database.upsert_company(enriched)
            if was_inserted:
                inserted += 1
                ai_label = "AI-native" if is_ai else "non-AI"
                yield f"  ✓ Added {name} ({ai_label}, confidence {confidence:.0%})"
            else:
                updated += 1
                yield f"  ↻ Updated {name}"

    yield (
        f"\nDone. {inserted} new companies added, {updated} updated, "
        f"{skipped_headcount} skipped (headcount), {skipped_ai} skipped (not AI-native)."
    )
