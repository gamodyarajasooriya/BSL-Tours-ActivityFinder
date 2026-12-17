"""Extractors for public contact details, addresses, and prices from HTML and text."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup


EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,10}")
JUNK_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "domain.com",
    "yourdomain.com",
    "mysite.com",
    "email.com",
    "test.com",
    "mailinator.com",
    "sentry.io",
    "sentry.wixpress.com",
    "wixpress.com",
    "w3.org",
    "schema.org",
    "googleapis.com",
}
JUNK_EMAIL_LOCAL_RE = re.compile(
    r"^(?:test\d*|demo\d*|sample\d*|example\d*|placeholder|yourname|yourusername|johndoe|janedoe|user\d*|name|email)$",
    re.IGNORECASE,
)
JUNK_EMAIL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")

WA_RE = re.compile(r"(?:wa\.me/|whatsapp\.com/send\?[^\"'\s]*phone=)(\+?\d{9,15})", re.IGNORECASE)
SL_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?94|0094|0)[\s\-./]?(?:7\d|11|21|23|24|25|26|27|31|32|33|34|35|36|37|38|41|45|47|51|52|54|55|57|63|65|66|67|81|91)[\s\-./]?\d{3}[\s\-./]?\d{4}(?!\d)"
)
INTL_PHONE_RE = re.compile(r"(?<!\d)\+\d{1,3}[\s\-]?\(?\d{1,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4}(?!\d)")

PRICE_RE = re.compile(
    r"(?P<prefix>(?<![A-Za-z])(?:US\$|USD|GBP|EUR|LKR|Rs\.?|SLR)|[$£€])\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?![\dA-Za-z])"
    r"|(?<![\dA-Za-z])(?P<num2>\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*(?P<suffix>USD|GBP|EUR|LKR|Rs\.?)(?![A-Za-z])",
    re.IGNORECASE,
)
PRICE_CONTEXT_KEYWORDS = (
    "per person",
    "per pax",
    "per adult",
    "per child",
    "per group",
    "per jeep",
    "per boat",
    "per vehicle",
    "adult",
    "child",
    "foreign",
    "ticket",
    "entry",
    "entrance",
    "price",
    "rate",
    "cost",
    "fee",
    "from",
    "starting",
    "tour",
    "safari",
    "package",
    "hour",
    "pp",
)
CURRENCY_MAP = {
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "£": "GBP",
    "GBP": "GBP",
    "€": "EUR",
    "EUR": "EUR",
    "LKR": "LKR",
    "RS": "LKR",
    "RS.": "LKR",
    "SLR": "LKR",
}

RELEVANT_LINK_KEYWORDS = (
    "contact",
    "about",
    "rate",
    "price",
    "pricing",
    "ticket",
    "fee",
    "book",
    "tour",
    "safari",
    "package",
)


@dataclass
class ExtractedPageData:
    """Structured public details extracted from one or more web pages."""

    name: str = ""
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    prices: list[tuple[str, str, str]] = field(default_factory=list)  # (amount, currency, snippet)


def _clean_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _is_valid_email(email: str) -> bool:
    lowered = email.strip().lower()
    if any(lowered.endswith(ext) for ext in JUNK_EMAIL_EXTS):
        return False
    if "@" not in lowered:
        return False
    local, domain = lowered.rsplit("@", 1)
    if not local or "." not in domain:
        return False
    if domain in JUNK_EMAIL_DOMAINS or any(domain.endswith(f".{d}") for d in JUNK_EMAIL_DOMAINS):
        return False
    if "noreply" in local or "no-reply" in local or "donotreply" in local:
        return False
    if JUNK_EMAIL_LOCAL_RE.match(local):
        return False
    return True


def extract_emails(html: str, text: str = "", site_domain: str = "") -> list[str]:
    """Extract and rank public email addresses from HTML and plain text."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        cleaned = candidate.strip(".,;:<>\"'()[]{}\\ \t\r\n").lower()
        if cleaned and cleaned not in seen and _is_valid_email(cleaned):
            seen.add(cleaned)
            found.append(cleaned)

    if html:
        for match in re.findall(r"mailto:([^\"'?\s>]+)", html, flags=re.IGNORECASE):
            _add(match)
        for match in EMAIL_RE.findall(html):
            _add(match)
    if text:
        for match in EMAIL_RE.findall(text):
            _add(match)

    def _score(email: str) -> tuple[int, int]:
        local, domain = email.split("@", 1)
        domain_match = 0 if (site_domain and site_domain.lower() in domain) else 1
        prefix_rank = 0 if any(local.startswith(p) for p in ("info", "book", "reserv", "hello", "contact", "sales")) else 1
        return (domain_match, prefix_rank)

    return sorted(found, key=_score)


def _normalize_phone(raw: str) -> str:
    cleaned = re.sub(r"[^\d+]", "", raw)
    if cleaned.startswith("0094"):
        cleaned = "+94" + cleaned[4:]
    elif cleaned.startswith("94") and len(cleaned) >= 11:
        cleaned = "+" + cleaned
    elif cleaned.startswith("0") and len(cleaned) == 10:
        cleaned = "+94" + cleaned[1:]
    if len(re.sub(r"\D", "", cleaned)) < 9 or len(re.sub(r"\D", "", cleaned)) > 15:
        return ""
    if cleaned.startswith("+94") and len(cleaned) == 12:
        return f"+94 {cleaned[3:5]} {cleaned[5:8]} {cleaned[8:]}"
    return cleaned


def extract_phones(html: str, text: str = "") -> list[str]:
    """Extract Sri Lankan phone numbers and WhatsApp contacts."""
    found: list[str] = []
    seen_digits: set[str] = set()

    def _add(raw: str) -> None:
        normalized = _normalize_phone(raw)
        if not normalized:
            return
        digits = re.sub(r"\D", "", normalized)
        tail = digits[-9:]
        if tail not in seen_digits:
            seen_digits.add(tail)
            found.append(normalized)

    if html:
        for match in re.findall(r"tel:([+\d\s\-().]{8,22})", html, flags=re.IGNORECASE):
            _add(match)
        for match in WA_RE.findall(html):
            _add(match)

    combined = f"{text}\n{html}"
    for match in SL_PHONE_RE.findall(combined):
        _add(match)
    if not found:
        for match in INTL_PHONE_RE.findall(text):
            _add(match)

    return found


def _parse_json_ld_item(item: Any, out: ExtractedPageData) -> None:
    if isinstance(item, list):
        for sub in item:
            _parse_json_ld_item(sub, out)
        return
    if not isinstance(item, dict):
        return

    if "@graph" in item:
        _parse_json_ld_item(item["@graph"], out)

    item_type = str(item.get("@type", "")).lower()
    if any(k in item_type for k in ("business", "organization", "hotel", "attraction", "product", "event", "trip", "place")):
        if not out.name and isinstance(item.get("name"), str):
            out.name = _clean_whitespace(item["name"])

    email = item.get("email")
    if isinstance(email, str) and _is_valid_email(email):
        cleaned = email.strip().lower()
        if cleaned not in out.emails:
            out.emails.append(cleaned)

    tel = item.get("telephone")
    if isinstance(tel, str):
        norm = _normalize_phone(tel)
        if norm and norm not in out.phones:
            out.phones.append(norm)

    addr = item.get("address")
    if isinstance(addr, str):
        cleaned_addr = _clean_whitespace(addr)
        if cleaned_addr and cleaned_addr not in out.addresses:
            out.addresses.append(cleaned_addr)
    elif isinstance(addr, dict):
        parts = [
            addr.get("streetAddress", ""),
            addr.get("addressLocality", ""),
            addr.get("addressRegion", ""),
            addr.get("postalCode", ""),
        ]
        joined = _clean_whitespace(", ".join(str(p).strip() for p in parts if p))
        if joined and joined not in out.addresses:
            out.addresses.append(joined)

    offers = item.get("offers")
    if isinstance(offers, dict):
        offers = [offers]
    if isinstance(offers, list):
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            price = offer.get("price") or offer.get("lowPrice")
            currency = str(offer.get("priceCurrency", "")).upper()
            if price is not None and str(price).strip():
                out.prices.append((str(price).strip(), currency, "Structured schema.org offer"))


def extract_json_ld(soup: BeautifulSoup) -> ExtractedPageData:
    """Extract schema.org JSON-LD contact and offer metadata."""
    out = ExtractedPageData()
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        _parse_json_ld_item(payload, out)
    return out


def extract_addresses(soup: BeautifulSoup, text: str = "") -> list[str]:
    """Extract street addresses from <address> tags or Sri Lanka address patterns."""
    found: list[str] = []
    for tag in soup.find_all("address"):
        cleaned = _clean_whitespace(tag.get_text(" ", strip=True))
        if 8 <= len(cleaned) <= 220 and cleaned not in found:
            found.append(cleaned)

    addr_pattern = re.compile(
        r"(?:No\.?\s*\d+[A-Za-z0-9/\-]*,\s*[A-Za-z0-9\s,.'\-]{5,90}(?:Road|Rd|Street|St|Lane|Ln|Avenue|Ave|Mawatha|Place|Sri Lanka))",
        re.IGNORECASE,
    )
    for match in addr_pattern.findall(text):
        cleaned = _clean_whitespace(match)
        if 10 <= len(cleaned) <= 180 and cleaned not in found:
            found.append(cleaned)
    return found


def extract_prices(text: str, max_items: int = 4) -> list[tuple[str, str, str]]:
    """Extract candidate public prices along with surrounding context snippets."""
    results: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    clean_text = _clean_whitespace(text)

    for match in PRICE_RE.finditer(clean_text):
        raw_curr = (match.group("prefix") or match.group("suffix") or "").upper().strip()
        currency = CURRENCY_MAP.get(raw_curr, raw_curr)
        amount = (match.group("num") or match.group("num2") or "").replace(",", "").strip()
        if not amount or not currency:
            continue
        try:
            val = float(amount)
        except ValueError:
            continue
        if val <= 0:
            continue
        if currency == "LKR" and val < 100:
            continue
        # Skip likely years mistaken for prices unless clearly LKR
        if currency != "LKR" and 1990 <= val <= 2035 and "." not in amount:
            continue

        start = max(0, match.start() - 60)
        end = min(len(clean_text), match.end() + 70)
        snippet = clean_text[start:end].strip()
        lower_snippet = snippet.lower()
        if not any(kw in lower_snippet for kw in PRICE_CONTEXT_KEYWORDS):
            continue

        key = (amount, currency)
        if key not in seen:
            seen.add(key)
            results.append((amount, currency, snippet))
            if len(results) >= max_items:
                break
    return results


def discover_relevant_links(base_url: str, soup: BeautifulSoup, limit: int = 3) -> list[str]:
    """Find internal contact/pricing/about sub-pages worth scraping."""
    base_parsed = urlparse(base_url)
    candidates: list[tuple[int, str]] = []
    seen: set[str] = {base_url.rstrip("/")}

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full_url = urljoin(base_url, href).split("#")[0]
        parsed = urlparse(full_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if parsed.netloc.lower() != base_parsed.netloc.lower():
            continue
        normalized = full_url.rstrip("/")
        if normalized in seen:
            continue

        link_text = _clean_whitespace(anchor.get_text(" ", strip=True)).lower()
        path_lower = parsed.path.lower()
        if any(ext in path_lower for ext in (".pdf", ".jpg", ".png", ".zip")):
            continue

        score = 99
        if "contact" in path_lower or "contact" in link_text:
            score = 0
        elif any(k in path_lower or k in link_text for k in ("price", "rate", "ticket", "fee", "pricing")):
            score = 1
        elif any(k in path_lower or k in link_text for k in RELEVANT_LINK_KEYWORDS):
            score = 2

        if score < 99:
            seen.add(normalized)
            candidates.append((score, full_url))

    candidates.sort(key=lambda item: item[0])
    return [url for _, url in candidates[:limit]]


def extract_from_html(url: str, html: str) -> tuple[ExtractedPageData, list[str]]:
    """Parse an HTML document and return extracted data plus relevant internal links."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        if tag.name == "script" and tag.get("type") == "application/ld+json":
            continue
        tag.decompose()

    ld_data = extract_json_ld(soup)
    text = _clean_whitespace(soup.get_text(" ", strip=True))
    domain = urlparse(url).netloc

    emails = list(dict.fromkeys(ld_data.emails + extract_emails(html, text, site_domain=domain)))
    phones = list(dict.fromkeys(ld_data.phones + extract_phones(html, text)))
    addresses = list(dict.fromkeys(ld_data.addresses + extract_addresses(soup, text)))
    prices = list(ld_data.prices) + [p for p in extract_prices(text) if p not in ld_data.prices]

    title = ld_data.name
    if not title and soup.title and soup.title.string:
        title = _clean_whitespace(soup.title.string).split("|")[0].split("-")[0].strip()

    relevant_links = discover_relevant_links(url, soup)
    return (
        ExtractedPageData(
            name=title,
            emails=emails,
            phones=phones,
            addresses=addresses,
            prices=prices,
        ),
        relevant_links,
    )
