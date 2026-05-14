"""
Discovers funding events from multiple news RSS feeds.

Primary: Google News RSS (aggregates TechCrunch, VentureBeat, Reuters, etc.)
Secondary: TechCrunch venture/funding category feeds.
"""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Generator
from urllib.parse import quote_plus

import feedparser
import httpx
from bs4 import BeautifulSoup

# Google News RSS queries — each targets a different angle on recent AI funding
GOOGLE_NEWS_QUERIES = [
    "AI startup raises funding million 2026",
    "artificial intelligence startup Series A Series B 2026",
    "LLM startup raises million seed funding",
    "generative AI company funding round 2026",
    "AI company raises venture capital 2026",
]

GOOGLE_NEWS_BASE = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"

TECHCRUNCH_FEEDS = [
    "https://techcrunch.com/category/venture/feed/",
    "https://techcrunch.com/tag/funding/feed/",
    "https://techcrunch.com/category/startups/feed/",
]

# Matches "$5M", "$1.2B", "$500K", "$10 million", "$2.5 billion"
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

# Also catch patterns like "with $Xm in funding" or "in a $Xm round"
FUNDING_CONTEXT = re.compile(r"(?:in\s+(?:a\s+)?\$|with\s+\$|of\s+\$)\s*[\d,.]", re.I)


def _parse_amount(text: str) -> float | None:
    b_match = AMOUNT_PATTERNS[0].search(text) or AMOUNT_PATTERNS[2].search(text)
    if b_match:
        return float(b_match.group(1).replace(",", "")) * 1_000_000_000
    m_match = AMOUNT_PATTERNS[1].search(text) or AMOUNT_PATTERNS[3].search(text)
    if m_match:
        return float(m_match.group(1).replace(",", "")) * 1_000_000
    k_match = AMOUNT_PATTERNS[4].search(text)
    if k_match:
        return float(k_match.group(1).replace(",", "")) * 1_000
    return None


def _parse_round_type(text: str) -> str:
    lower = text.lower()
    for round_type, keywords in ROUND_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return round_type
    return "unknown"


def _extract_company_name(title: str) -> str | None:
    """
    Headlines follow patterns like:
      "Acme raises $10M in Series A"
      "Acme, an AI company, secures $5M seed"
      "Acme closes $20M Series B"
    """
    match = RAISE_VERBS.search(title)
    if match:
        name = title[: match.start()].strip().rstrip(",-;:")
        # Strip trailing parenthetical or comma-clause
        name = re.sub(r",\s+[a-z].*$", "", name).strip()
        if 2 <= len(name) <= 60:
            return name
    return None


def _parse_investors(text: str) -> str:
    patterns = [
        re.compile(r"led by ([A-Z][^\n,.]{2,60}(?:,\s*[A-Z][^\n,.]{2,40})*)"),
        re.compile(r"investors?\s+(?:include|including)\s+([A-Z][^\n,.]{2,60})"),
        re.compile(r"backed by ([A-Z][^\n,.]{2,60})"),
        re.compile(r"participation from ([A-Z][^\n,.]{2,60})"),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(1).strip()[:200]
    return ""


def _is_funding_article(title: str, summary: str) -> bool:
    combined = title + " " + summary
    has_verb = bool(RAISE_VERBS.search(combined)) or bool(FUNDING_CONTEXT.search(combined))
    has_dollar = "$" in combined
    # Exclude articles about VC funds raising (not startups)
    fund_patterns = re.compile(r"\b(vc fund|venture fund|new fund|fund of|fund close)\b", re.I)
    if fund_patterns.search(title):
        return False
    return has_verb and has_dollar


def _fetch_article(url: str, client: httpx.Client) -> dict:
    try:
        resp = client.get(url, timeout=15, follow_redirects=True)
        resp.raise_for_status()
    except Exception:
        return {}

    soup = BeautifulSoup(resp.text, "lxml")
    # Try <article> first, then full page text
    article = soup.find("article") or soup.find("main") or soup
    text = article.get_text(" ", strip=True)[:4000]

    title_tag = soup.find("title")
    title_text = title_tag.get_text() if title_tag else ""

    amount = _parse_amount(text) or _parse_amount(title_text)
    return {
        "full_text": text,
        "amount": amount,
        "investors": _parse_investors(text),
        "description": _extract_blurb(soup),
    }


def _extract_blurb(soup: BeautifulSoup) -> str:
    meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if meta and meta.get("content"):
        return meta["content"][:400]
    return ""


def _iter_feeds(feed_urls: list[str], cutoff: datetime) -> Generator[dict, None, None]:
    seen: set[str] = set()
    for feed_url in feed_urls:
        try:
            feed = feedparser.parse(feed_url)
        except Exception:
            continue

        for entry in feed.entries:
            url = entry.get("link", "")
            if url in seen:
                continue
            seen.add(url)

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
            summary = BeautifulSoup(entry.get("summary", ""), "lxml").get_text()

            if not _is_funding_article(title, summary):
                continue

            yield {
                "title": title,
                "summary": summary,
                "url": url,
                "pub_date": pub_date,
            }


def scrape(days_back: int = 90) -> Generator[dict, None, None]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)

    google_feeds = [
        GOOGLE_NEWS_BASE.format(query=quote_plus(q)) for q in GOOGLE_NEWS_QUERIES
    ]
    all_feeds = google_feeds + TECHCRUNCH_FEEDS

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

            if company_name in seen_names:
                continue
            seen_names.add(company_name)

            headline_amount = _parse_amount(title) or _parse_amount(item["summary"])
            round_type = _parse_round_type(title + " " + item["summary"])

            # Fetch the full article for better data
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
            }
