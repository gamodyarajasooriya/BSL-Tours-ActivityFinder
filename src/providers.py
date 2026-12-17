"""Search providers, website scraper, and optional Gemini extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
import httpx

from .extractors import (
    ExtractedPageData,
    _is_valid_email,
    _normalize_phone,
    extract_from_html,
    extract_prices,
)


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

AGGREGATOR_DOMAINS = (
    "tripadvisor.",
    "viator.com",
    "getyourguide.com",
    "klook.com",
    "booking.com",
    "expedia.",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "wikipedia.org",
)
EXCLUDED_DOMAINS = (
    "bestsrilankatours.com",
    "pantheonsite.io",
)


@dataclass
class SearchConfig:
    """Configuration for API keys and scraping behaviour."""

    google_places_api_key: str = ""
    serper_api_key: str = ""
    gemini_api_key: str = ""
    scrape_websites: bool = True
    request_timeout: float = 12.0
    max_subpages: int = 2
    polite_delay_sec: float = 0.8

    @classmethod
    def from_env(cls) -> "SearchConfig":
        return cls(
            google_places_api_key=os.getenv("GOOGLE_PLACES_API_KEY", "").strip(),
            serper_api_key=os.getenv("SERPER_API_KEY", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        )


@dataclass
class CandidateResult:
    """Normalized candidate returned by a search provider."""

    name: str = ""
    address: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    source_url: str = ""
    snippet: str = ""
    provider: str = ""
    extra_urls: list[str] = field(default_factory=list)


def _is_aggregator(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(agg in host for agg in AGGREGATOR_DOMAINS)


def _is_excluded(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(dom in host for dom in EXCLUDED_DOMAINS)


def _merge_extracted(base: ExtractedPageData, incoming: ExtractedPageData) -> ExtractedPageData:
    if not base.name and incoming.name:
        base.name = incoming.name
    for item in incoming.emails:
        if item not in base.emails:
            base.emails.append(item)
    for item in incoming.phones:
        if item not in base.phones:
            base.phones.append(item)
    for item in incoming.addresses:
        if item not in base.addresses:
            base.addresses.append(item)
    for item in incoming.prices:
        if item not in base.prices:
            base.prices.append(item)
    return base


class WebsiteScraper:
    """Fetches a candidate website and its key subpages to extract contacts & prices."""

    def __init__(self, timeout: float = 12.0, max_subpages: int = 2) -> None:
        self.timeout = timeout
        self.max_subpages = max_subpages

    def scrape(self, url: str, client: httpx.Client) -> tuple[ExtractedPageData, str]:
        aggregated = ExtractedPageData()
        raw_text_chunks: list[str] = []
        visited: set[str] = set()

        def _fetch_one(target_url: str) -> tuple[ExtractedPageData | None, list[str]]:
            norm = target_url.rstrip("/")
            if norm in visited:
                return None, []
            visited.add(norm)
            try:
                resp = client.get(target_url, timeout=self.timeout, follow_redirects=True)
                if resp.status_code >= 400 or "text/html" not in resp.headers.get("content-type", ""):
                    return None, []
                html = resp.text[:400_000]
                extracted, links = extract_from_html(str(resp.url), html)
                soup = BeautifulSoup(html, "html.parser")
                for tag in soup(["script", "style", "noscript", "svg"]):
                    tag.decompose()
                raw_text_chunks.append(soup.get_text(" ", strip=True)[:6000])
                return extracted, links
            except httpx.HTTPError:
                return None, []

        first_data, sub_links = _fetch_one(url)
        if first_data:
            _merge_extracted(aggregated, first_data)

        for link in sub_links[: self.max_subpages]:
            sub_data, _ = _fetch_one(link)
            if sub_data:
                _merge_extracted(aggregated, sub_data)

        return aggregated, "\n".join(raw_text_chunks)


def search_google_places(query: str, api_key: str, client: httpx.Client, timeout: float = 12.0) -> CandidateResult | None:
    """Query Google Places API (New) Text Search."""
    endpoint = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.displayName,places.formattedAddress,"
            "places.internationalPhoneNumber,places.nationalPhoneNumber,"
            "places.websiteUri,places.googleMapsUri"
        ),
    }
    resp = client.post(endpoint, headers=headers, json={"textQuery": query, "maxResultCount": 3}, timeout=timeout)
    resp.raise_for_status()
    places = resp.json().get("places", [])
    if not places:
        return None
    for top in places:
        site_uri = top.get("websiteUri", "")
        if site_uri and _is_excluded(site_uri):
            continue
        display_name = (top.get("displayName") or {}).get("text", "")
        phone = top.get("internationalPhoneNumber") or top.get("nationalPhoneNumber") or ""
        return CandidateResult(
            name=display_name,
            address=top.get("formattedAddress", ""),
            phone=phone,
            website=site_uri,
            source_url=top.get("googleMapsUri", "") or site_uri,
            provider="Google Places API",
        )
    return None


def search_serper(query: str, api_key: str, client: httpx.Client, timeout: float = 12.0) -> CandidateResult | None:
    """Query Serper.dev Places + Organic Search."""
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    payload = {"q": query, "gl": "lk", "hl": "en"}

    result = CandidateResult(provider="Serper.dev")
    # 1. Try Places endpoint for verified phone/address/website
    try:
        places_resp = client.post("https://google.serper.dev/places", headers=headers, json=payload, timeout=timeout)
        if places_resp.status_code == 200:
            places = places_resp.json().get("places", [])
            for p in places:
                p_site = p.get("website", "")
                if p_site and _is_excluded(p_site):
                    continue
                result.name = p.get("title", "")
                result.address = p.get("address", "")
                result.phone = p.get("phoneNumber", "")
                result.website = p_site
                result.source_url = p_site
                break
    except httpx.HTTPError:
        pass

    # 2. Organic Search for additional websites and public price snippets
    search_resp = client.post("https://google.serper.dev/search", headers=headers, json=payload, timeout=timeout)
    search_resp.raise_for_status()
    organic = search_resp.json().get("organic", [])
    snippets: list[str] = []
    official_urls: list[str] = []
    other_urls: list[str] = []
    for item in organic[:6]:
        link = item.get("link", "")
        title = item.get("title", "")
        snippet = item.get("snippet", "")
        if link and _is_excluded(link):
            continue
        if snippet:
            snippets.append(f"{title}: {snippet}")
        if link:
            if _is_aggregator(link):
                other_urls.append(link)
            else:
                official_urls.append(link)
                if not result.name and title:
                    result.name = title.split("|")[0].split("-")[0].strip()

    if not result.website and official_urls:
        result.website = official_urls[0]
    if not result.source_url:
        result.source_url = result.website or (other_urls[0] if other_urls else "")
    result.extra_urls = official_urls[:3] + other_urls[:2]
    result.snippet = "\n".join(snippets)

    if not (result.name or result.website or result.snippet):
        return None
    return result


def _decode_ddg_link(href: str) -> str:
    if "uddg=" in href:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return "https:" + href
    return href


def search_duckduckgo_html(query: str, client: httpx.Client, timeout: float = 12.0) -> CandidateResult | None:
    """Free search using DuckDuckGo HTML endpoint (no API key required)."""
    resp = client.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query, "kl": "wt-wt"},
        timeout=timeout,
        follow_redirects=True,
    )
    if resp.status_code in (202, 403, 429):
        return None
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    official_urls: list[str] = []
    other_urls: list[str] = []
    snippets: list[str] = []
    best_title = ""

    for block in soup.select(".result, .web-result"):
        a_tag = block.select_one("a.result__a, a.result-link")
        if not a_tag or not a_tag.get("href"):
            continue
        link = _decode_ddg_link(str(a_tag["href"]))
        if not link.startswith("http") or _is_excluded(link):
            continue
        title = a_tag.get_text(" ", strip=True)
        snip_tag = block.select_one(".result__snippet, .result-snippet")
        snip = snip_tag.get_text(" ", strip=True) if snip_tag else ""
        if snip:
            snippets.append(f"{title}: {snip}")
        if _is_aggregator(link):
            other_urls.append(link)
        else:
            official_urls.append(link)
            if not best_title:
                best_title = title.split("|")[0].split("-")[0].strip()

    if not official_urls and not other_urls:
        return None

    website = official_urls[0] if official_urls else ""
    source_url = website or other_urls[0]
    if not best_title and snippets:
        best_title = snippets[0].split(":")[0].strip()

    return CandidateResult(
        name=best_title,
        website=website,
        source_url=source_url,
        snippet="\n".join(snippets[:4]),
        provider="DuckDuckGo Free Search",
        extra_urls=official_urls[:3] + other_urls[:2],
    )


def search_nominatim(query: str, client: httpx.Client, timeout: float = 10.0) -> CandidateResult | None:
    """Fallback place lookup via OpenStreetMap Nominatim."""
    headers = {"User-Agent": "BSLToursActivityFinder/1.0 (contact@bsltours.local)"}
    params = {
        "q": query,
        "format": "jsonv2",
        "addressdetails": 1,
        "extratags": 1,
        "countrycodes": "lk",
        "limit": 2,
    }
    resp = client.get("https://nominatim.openstreetmap.org/search", headers=headers, params=params, timeout=timeout)
    if resp.status_code != 200:
        return None
    items = resp.json()
    if not items:
        return None
    top = items[0]
    extratags = top.get("extratags") or {}
    return CandidateResult(
        name=top.get("name") or top.get("display_name", "").split(",")[0],
        address=top.get("display_name", ""),
        phone=extratags.get("phone") or extratags.get("contact:phone") or "",
        email=extratags.get("email") or extratags.get("contact:email") or "",
        website=extratags.get("website") or extratags.get("contact:website") or "",
        source_url=f"https://www.openstreetmap.org/{top.get('osm_type', 'node')}/{top.get('osm_id', '')}",
        provider="OpenStreetMap Nominatim",
    )


def verify_gemini_grounding(ai_data: dict[str, Any], source_text: str) -> dict[str, str]:
    """Verify that Gemini-extracted fields actually appear in source_text to prevent hallucinations."""
    text_lower = source_text.lower()
    text_no_commas = re.sub(r",(?=\d{3}\b)", "", text_lower)
    text_digits = re.sub(r"\D", "", source_text)

    verified: dict[str, str] = {
        "matched_name": "",
        "email": "",
        "phone": "",
        "address": "",
        "public_price": "",
        "currency": "",
        "price_notes": "",
    }

    name = str(ai_data.get("matched_name") or "").strip()
    if name:
        name_tokens = [tok for tok in re.split(r"[^a-z0-9]+", name.lower()) if len(tok) >= 3]
        if name.lower() in text_lower or (name_tokens and any(tok in text_lower for tok in name_tokens)):
            verified["matched_name"] = name

    email = str(ai_data.get("email") or "").strip().lower()
    if email and _is_valid_email(email) and email in text_lower:
        verified["email"] = email

    phone = str(ai_data.get("phone") or "").strip()
    if phone:
        norm_phone = _normalize_phone(phone)
        phone_digits = re.sub(r"\D", "", norm_phone or phone)
        if len(phone_digits) >= 9 and phone_digits[-9:] in text_digits:
            verified["phone"] = norm_phone or phone

    address = str(ai_data.get("address") or "").strip()
    if address:
        addr_tokens = [tok for tok in re.split(r"[^a-z0-9]+", address.lower()) if len(tok) >= 4]
        if addr_tokens and sum(1 for tok in addr_tokens if tok in text_lower) >= max(1, len(addr_tokens) // 2):
            verified["address"] = address

    raw_price = str(ai_data.get("public_price") or "").strip()
    if raw_price:
        num_match = re.search(r"\d[\d,]*(?:\.\d+)?", raw_price)
        if num_match:
            clean_num = num_match.group(0).replace(",", "")
            int_num = clean_num.split(".")[0]
            if re.search(rf"(?<!\d){re.escape(clean_num)}(?!\d)", text_no_commas) or (
                clean_num.endswith(".00") and re.search(rf"(?<!\d){re.escape(int_num)}(?!\d)", text_no_commas)
            ):
                verified["public_price"] = clean_num
                verified["currency"] = str(ai_data.get("currency") or "").strip().upper()
                verified["price_notes"] = str(ai_data.get("price_notes") or "").strip()

    return verified


def extract_with_gemini(
    activity_name: str,
    area: str,
    scraped_text: str,
    api_key: str,
    client: httpx.Client,
    timeout: float = 15.0,
) -> dict[str, str] | None:
    """Optional Gemini Flash extraction for messy scraped website/snippet text."""
    if not api_key or not scraped_text.strip():
        return None
    context_text = scraped_text[:10000]
    prompt = (
        f"Extract ONLY publicly stated facts from the text below for the Sri Lanka activity "
        f"'{activity_name}' in '{area}'. Do NOT invent or guess any email, phone, address, or price.\n"
        f"Return strict JSON with keys: matched_name, email, phone, address, public_price, currency, price_notes.\n"
        f"Use empty string '' for any field not clearly present in the text.\n\n"
        f"TEXT:\n{context_text}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
    }
    for model_id in ("gemini-flash-latest", "gemini-flash-lite-latest"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
        try:
            resp = client.post(url, json=payload, timeout=timeout)
            if resp.status_code in (429, 503):
                continue
            if resp.status_code != 200:
                return None
            candidates = resp.json().get("candidates", [])
            if not candidates:
                return None
            text_out = candidates[0]["content"]["parts"][0]["text"]
            data = json.loads(text_out)
            return verify_gemini_grounding(data, context_text) if isinstance(data, dict) else None
        except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError):
            continue
    return None


def run_single_lookup(
    query: str,
    activity_name: str,
    area: str,
    config: SearchConfig,
    client: httpx.Client,
) -> dict[str, Any]:
    """Run search + website scraping + optional Gemini extraction for one query."""
    candidate: CandidateResult | None = None

    if config.google_places_api_key:
        try:
            candidate = search_google_places(query, config.google_places_api_key, client, config.request_timeout)
        except httpx.HTTPError:
            candidate = None

    if candidate is None and config.serper_api_key:
        try:
            candidate = search_serper(query, config.serper_api_key, client, config.request_timeout)
        except httpx.HTTPError:
            candidate = None

    if candidate is None:
        time.sleep(config.polite_delay_sec)
        try:
            candidate = search_duckduckgo_html(query, client, config.request_timeout)
        except httpx.HTTPError:
            candidate = None

    if candidate is None or (not candidate.address and not candidate.website):
        try:
            osm = search_nominatim(f"{activity_name} {area}", client, config.request_timeout)
            if osm is not None:
                if candidate is None:
                    candidate = osm
                else:
                    candidate.address = candidate.address or osm.address
                    candidate.phone = candidate.phone or osm.phone
                    candidate.email = candidate.email or osm.email
                    candidate.website = candidate.website or osm.website
        except httpx.HTTPError:
            pass

    if candidate is None:
        return {
            "matched_name": "",
            "email": "",
            "phone": "",
            "address": "",
            "website": "",
            "source_url": "",
            "public_price": "",
            "currency": "",
            "price_notes": "",
            "provider": "None (No public match)",
            "confidence": "Low",
        }

    emails: list[str] = [candidate.email] if candidate.email else []
    phones: list[str] = [candidate.phone] if candidate.phone else []
    addresses: list[str] = [candidate.address] if candidate.address else []
    prices: list[tuple[str, str, str]] = extract_prices(candidate.snippet) if candidate.snippet else []
    matched_name = candidate.name
    raw_text = candidate.snippet

    if config.scrape_websites and candidate.website:
        scraper = WebsiteScraper(timeout=config.request_timeout, max_subpages=config.max_subpages)
        scraped, page_text = scraper.scrape(candidate.website, client)
        if page_text:
            raw_text = f"{raw_text}\n{page_text}".strip()
        if not matched_name and scraped.name:
            matched_name = scraped.name
        for e in scraped.emails:
            if e not in emails:
                emails.append(e)
        for p in scraped.phones:
            if p not in phones:
                phones.append(p)
        for a in scraped.addresses:
            if a not in addresses:
                addresses.append(a)
        for pr in scraped.prices:
            if pr not in prices:
                prices.append(pr)

    # Also check snippet/aggregator URLs for price if still missing price
    if config.scrape_websites and not prices:
        for extra_url in candidate.extra_urls[:1]:
            if extra_url != candidate.website:
                scraper = WebsiteScraper(timeout=config.request_timeout, max_subpages=0)
                scraped_extra, extra_text = scraper.scrape(extra_url, client)
                if scraped_extra.prices:
                    prices.extend(scraped_extra.prices)
                    raw_text = f"{raw_text}\n{extra_text}".strip()
                    break

    public_price = prices[0][0] if prices else ""
    currency = prices[0][1] if prices else ""
    price_notes = prices[0][2] if prices else ""

    if config.gemini_api_key and raw_text:
        ai_data = extract_with_gemini(activity_name, area, raw_text, config.gemini_api_key, client)
        if ai_data:
            if not matched_name and ai_data.get("matched_name"):
                matched_name = ai_data["matched_name"]
            if not emails and ai_data.get("email"):
                emails.append(ai_data["email"])
            if not phones and ai_data.get("phone"):
                phones.append(ai_data["phone"])
            if not addresses and ai_data.get("address"):
                addresses.append(ai_data["address"])
            if ai_data.get("public_price"):
                public_price = ai_data["public_price"]
                currency = ai_data.get("currency") or currency
                price_notes = ai_data.get("price_notes") or price_notes

    has_contact = bool(emails or phones)
    confidence = "High" if (has_contact and public_price and candidate.website) else ("Medium" if (has_contact or public_price) else "Low")

    return {
        "matched_name": matched_name,
        "email": "; ".join(emails[:2]),
        "phone": "; ".join(phones[:2]),
        "address": addresses[0] if addresses else "",
        "website": candidate.website,
        "source_url": candidate.source_url or candidate.website,
        "public_price": public_price,
        "currency": currency,
        "price_notes": price_notes,
        "provider": candidate.provider,
        "confidence": confidence,
    }
