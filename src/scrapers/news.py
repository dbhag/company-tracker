"""
Multi-source funding news aggregator.

Sources (in order of priority):
  1. Google News RSS — targeted queries hitting TechCrunch, PR Newswire, Business Wire,
     GlobeNewswire, Reuters, Bloomberg, VentureBeat, and VC firm announcements
  2. VentureBeat AI RSS — direct feed, AI-specific coverage
  3. PR Newswire RSS — direct press release feed
  4. TechCrunch startups/venture RSS — direct feeds
"""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Generator
from urllib.parse import quote_plus

import feedparser
import httpx
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Feed sources
# ---------------------------------------------------------------------------

GOOGLE_NEWS_BASE = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"

GOOGLE_NEWS_QUERIES = [
    # General AI startup funding
    'AI startup raises funding million 2026',
    'artificial intelligence company "Series A" OR "Series B" raises 2026',
    'LLM generative AI startup raises Series 2026',
    'AI agent platform raises venture capital 2026',
    'foundation model AI company funding 2026',
    # Site-specific press release queries (as requested)
    'site:prnewswire.com raises "$" "Series A" AI startup',
    'site:prnewswire.com raises "$" "Series B" AI startup',
    'site:businesswire.com raises "$" startup AI 2026',
    'site:techcrunch.com raised "$" startup AI 2026',
    'site:news.crunchbase.com raises funding startup AI 2026',
    'site:globenewswire.com raises "$" AI startup funding 2026',
    # VC firm portfolio announcements
    '"Andreessen Horowitz" OR "a16z" OR "Sequoia" AI startup raises funding 2026',
    '"Y Combinator" OR "First Round" OR "Lightspeed" AI company raises 2026',
    '"General Catalyst" OR "Accel" OR "Index Ventures" AI funding 2026',
]

DIRECT_RSS_FEEDS = [
    "https://venturebeat.com/category/ai/feed/",
    "https://news.crunchbase.com/rss/",
    "https://www.prnewswire.com/rss/news-releases-list.rss",
    "https://techcrunch.com/category/venture/feed/",
    "https://techcrunch.com/category/startups/feed/",
    "https://techcrunch.com/tag/funding/feed/",
]

# ---------------------------------------------------------------------------
# Parsing patterns
# ---------------------------------------------------------------------------

AMOUNT_PATTERNS = [
    re.compile(r"\$\s*([\d,.]+)\s*billion", re.I),
    re.compile(r"\$\s*([\d,.]+)\s*million", re.I),
    re.compile(r"\$\s*([\d,.]+)\s*[Bb]\b"),
    re.compile(r"\$\s*([\d,.]+)\s*[Mm]\b"),
    re.compile(r"\$\s*([\d,.]+)\s*[Kk]\b"),
]

ROUND_KEYWORDS = {
    "pre_seed": ["pre-seed"],
    "seed": ["seed round", "seed funding", " seed "],
    "series_a": ["series a"],
    "series_b": ["series b"],
    "series_c": ["series c"],
    "series_d": ["series d", "series e", "series f"],
    "growth": ["growth round", "growth equity"],
    "extension": ["extension"],
    "venture": ["venture round", "venture funding"],
}

RAISE_VERBS = re.compile(
    r"(raises?|raised|secures?|secured|closes?|closed|lands?|landed|nets?|netted"
    r"|announces?|announced|completes?|completed)\s+(?:a\s+)?\$",
    re.I,
)
FUNDING_CONTEXT = re.compile(r"(?:in\s+(?:a\s+)?\$|with\s+\$|of\s+\$)\s*[\d,.]", re.I)

# Titles that indicate VC fund closes or homepage hits rather than startup rounds
EXCLUDE_TITLE_PATTERNS = re.compile(
    r"\b(vc fund|venture fund|new fund|fund of funds|fund close|press release distribution"
    r"|investor relations|news distribution)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_amount(text: str) -> float | None:
    b = AMOUNT_PATTERNS[0].search(text) or AMOUNT_PATTERNS[2].search(text)
    if b:
        return float(b.group(1).replace(",", "")) * 1_000_000_000
    m = AMOUNT_PATTERNS[1].search(text) or AMOUNT_PATTERNS[3].search(text)
    if m:
        return float(m.group(1).replace(",", "")) * 1_000_000
    k = AMOUNT_PATTERNS[4].search(text)
    if k:
        return float(k.group(1).replace(",", "")) * 1_000
    return None


def _parse_round_type(text: str) -> str:
    lower = text.lower()
    for round_type, keywords in ROUND_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return round_type
    return "unknown"


# Prefixes that appear in headlines but aren't part of the company name
_STRIP_PREFIXES = re.compile(
    r"^(?:exclusive\s*:\s*|breaking\s*:\s*|report\s*:\s*|"
    r"(?:ai|tech|chips?|saas|fintech|health(?:care)?|crypto|web3)\s+(?:startup|company|firm|platform)\s+)",
    re.I,
)

# Reject names that are clearly not company names
_INVALID_NAME_PATTERNS = re.compile(
    r"\b(startup|company|firm|executive|alum|investor|founder|former|report|here are|"
    r"these are|exclusive|breaking)\b",
    re.I,
)


def _extract_company_name(title: str) -> str | None:
    """
    Handles patterns like:
      "Acme raises $10M in Series A"
      "Acme, an AI platform, secures $5M seed"
      "Acme closes $20M Series B round"
      "Exclusive: Acme Raises $160 Million to Expand AI Infrastructure"
    """
    # Strip leading article prefixes ("Exclusive: ", "AI startup ")
    clean_title = _STRIP_PREFIXES.sub("", title).strip()

    match = RAISE_VERBS.search(clean_title)
    if match:
        name = clean_title[: match.start()].strip().rstrip(",-;:")
        # Drop trailing comma-clause like ", a New York company,"
        name = re.sub(r",\s+[a-z].*$", "", name).strip()
        if 2 <= len(name) <= 60 and not _INVALID_NAME_PATTERNS.search(name):
            return name
    return None


def _parse_investors(text: str) -> str:
    patterns = [
        re.compile(r"led by ([A-Z][^\n,.]{2,60}(?:,\s*[A-Z][^\n,.]{2,40})*)"),
        re.compile(r"investors?\s+(?:include|including)\s+([A-Z][^\n,.]{2,60})"),
        re.compile(r"backed by ([A-Z][^\n,.]{2,60})"),
        re.compile(r"participation (?:from|by) ([A-Z][^\n,.]{2,60})"),
        re.compile(r"co-led by ([A-Z][^\n,.]{2,60})"),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(1).strip()[:200]
    return ""


def _is_funding_article(title: str, summary: str) -> bool:
    if EXCLUDE_TITLE_PATTERNS.search(title):
        return False
    combined = title + " " + summary
    return (bool(RAISE_VERBS.search(combined)) or bool(FUNDING_CONTEXT.search(combined))) and "$" in combined


def _fetch_article(url: str, client: httpx.Client) -> dict:
    """Fetch an article page and extract amount, investors, and description."""
    try:
        resp = client.get(url, timeout=15, follow_redirects=True)
        resp.raise_for_status()
    except Exception:
        return {}

    soup = BeautifulSoup(resp.text, "lxml")
    container = soup.find("article") or soup.find("main") or soup
    text = container.get_text(" ", strip=True)[:4000]

    title_tag = soup.find("title")
    title_text = title_tag.get_text() if title_tag else ""

    # og:description is usually the best one-liner about the company
    og_desc = soup.find("meta", attrs={"property": "og:description"})
    meta_desc = soup.find("meta", attrs={"name": "description"})
    description = ""
    for tag in [og_desc, meta_desc]:
        if tag and tag.get("content"):
            description = tag["content"][:400]
            break

    return {
        "text": text,
        "amount": _parse_amount(text) or _parse_amount(title_text),
        "investors": _parse_investors(text),
        "description": description,
    }


def _iter_feeds(feed_urls: list[str], cutoff: datetime) -> Generator[dict, None, None]:
    seen_urls: set[str] = set()
    for feed_url in feed_urls:
        try:
            feed = feedparser.parse(feed_url)
        except Exception:
            continue

        for entry in feed.entries:
            url = entry.get("link", "")
            if url in seen_urls:
                continue
            seen_urls.add(url)

            pub_str = entry.get("published", "")
            try:
                pub_date = parsedate_to_datetime(pub_str)
                if pub_date.tzinfo is None:
                    pub_date = pub_date.replace(tzinfo=timezone.utc)
            except Exception:
                continue

            if pub_date < cutoff:
                continue

            title = entry.get("title", "")
            summary = BeautifulSoup(entry.get("summary", ""), "lxml").get_text(" ", strip=True)

            if not _is_funding_article(title, summary):
                continue

            yield {"title": title, "summary": summary, "url": url, "pub_date": pub_date}


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def scrape(days_back: int = 90) -> Generator[dict, None, None]:
    """Yield FundingEvent dicts from all configured news sources."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)

    google_feeds = [GOOGLE_NEWS_BASE.format(query=quote_plus(q)) for q in GOOGLE_NEWS_QUERIES]
    all_feeds = google_feeds + DIRECT_RSS_FEEDS

    seen_names: set[str] = set()

    with httpx.Client(
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        },
        timeout=20,
    ) as client:
        for item in _iter_feeds(all_feeds, cutoff):
            title = item["title"]
            pub_date = item["pub_date"]
            url = item["url"]

            company_name = _extract_company_name(title)
            if not company_name:
                continue

            key = company_name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)

            headline_amount = _parse_amount(title) or _parse_amount(item["summary"])
            round_type = _parse_round_type(title + " " + item["summary"])

            article = _fetch_article(url, client)
            amount = headline_amount or article.get("amount")

            if amount is None:
                continue

            yield {
                "name": company_name,
                "funding_amount_usd": amount,
                "round_type": round_type,
                "funding_date": pub_date.date().isoformat(),
                "source_url": url,
                "investors": article.get("investors", ""),
                "description": article.get("description", ""),
                # Keep headline + summary so the classifier has text even when
                # the article page is paywalled or Crunchbase returns nothing.
                "_headline": title,
                "_summary": item["summary"],
            }
