"""
Enriches a company dict with data from Crunchbase public organization pages.
Uses respectful scraping: 2-3s delays, single requests per company.
"""

import json
import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup

# Crunchbase employee range strings → (min, max)
HEADCOUNT_MAP = {
    "1-10": (1, 10),
    "11-50": (11, 50),
    "51-200": (51, 200),
    "201-500": (201, 500),
    "501-1000": (501, 1000),
    "1001-5000": (1001, 5000),
    "5001-10000": (5001, 10000),
    "10001+": (10001, 999999),
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _slug_from_name(name: str) -> str:
    slug = name.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug


def _parse_headcount(text: str) -> tuple[int, int] | tuple[None, None]:
    for label, (lo, hi) in HEADCOUNT_MAP.items():
        if label in text:
            return lo, hi
    # Try bare numbers like "42 employees"
    m = re.search(r"(\d+)\s+employees?", text, re.I)
    if m:
        n = int(m.group(1))
        return n, n
    return None, None


def _extract_json_ld(soup: BeautifulSoup) -> dict[str, Any]:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
            if isinstance(data, dict) and data.get("@type") in ("Organization", "Corporation"):
                return data
        except Exception:
            pass
    return {}


def enrich(company: dict, client: httpx.Client, delay: float = 2.5) -> dict:
    """
    Fetch the Crunchbase public page for a company and merge headcount,
    description, location, and website into the company dict.
    Returns the (potentially enriched) company dict.
    """
    name = company.get("name", "")
    slug = company.get("crunchbase_slug") or _slug_from_name(name)
    url = f"https://www.crunchbase.com/organization/{slug}"

    time.sleep(delay)
    try:
        resp = client.get(url, timeout=20, follow_redirects=True)
        if resp.status_code == 404:
            return company
        resp.raise_for_status()
    except Exception:
        return company

    soup = BeautifulSoup(resp.text, "lxml")
    page_text = soup.get_text(" ", strip=True)

    # Try structured JSON-LD first; fall back to whatever the news article had.
    ld = _extract_json_ld(soup)
    cb_desc = ld.get("description") or _scrape_description(soup)
    description = cb_desc or company.get("description") or ""
    website = ld.get("url") or company.get("website") or _scrape_website(soup)
    location = ld.get("address", {}).get("addressLocality") or _scrape_location(soup)

    headcount_min, headcount_max = _parse_headcount(page_text)

    return {
        **company,
        "description": description or "",
        "website": website or "",
        "location": location or "",
        "headcount_min": headcount_min,
        "headcount_max": headcount_max,
        "crunchbase_slug": slug,
    }


def _scrape_description(soup: BeautifulSoup) -> str:
    # Crunchbase puts the org description in a <meta name="description"> or a specific div
    meta = soup.find("meta", attrs={"name": "description"})
    if meta and meta.get("content"):
        return meta["content"]
    # Look for common description containers
    for selector in [
        {"data-testid": "description"},
        {"class": re.compile(r"description", re.I)},
    ]:
        el = soup.find(attrs=selector)
        if el:
            text = el.get_text(" ", strip=True)
            if len(text) > 20:
                return text[:500]
    return ""


def _scrape_website(soup: BeautifulSoup) -> str:
    # External website link often has rel="nofollow noopener"
    for a in soup.find_all("a", rel=re.compile(r"nofollow")):
        href = a.get("href", "")
        if href.startswith("http") and "crunchbase.com" not in href:
            return href
    return ""


def _scrape_location(soup: BeautifulSoup) -> str:
    el = soup.find(attrs={"data-testid": "location"}) or soup.find(
        class_=re.compile(r"location", re.I)
    )
    if el:
        return el.get_text(" ", strip=True)[:100]
    return ""
