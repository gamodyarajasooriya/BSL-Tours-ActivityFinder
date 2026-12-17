"""Unit tests for HTML email, phone, JSON-LD, address, and price extractors."""

from src.extractors import extract_emails, extract_from_html, extract_prices
from src.providers import _is_excluded, verify_gemini_grounding


SAMPLE_HTML = """
<!doctype html>
<html>
<head>
  <title>Flying Ravana Adventure Park | Ella Sri Lanka</title>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "TouristAttraction",
    "name": "Flying Ravana Mega Zip Line",
    "telephone": "+94 77 888 9999",
    "email": "bookings@flyingravana.com",
    "address": {
      "@type": "PostalAddress",
      "streetAddress": "Ella-Passara Road",
      "addressLocality": "Ella",
      "addressRegion": "Badulla"
    },
    "offers": {
      "@type": "Offer",
      "price": "27.50",
      "priceCurrency": "USD"
    }
  }
  </script>
</head>
<body>
  <header>
    <a href="/contact-us">Contact Us</a>
    <a href="/rates">Ticket Prices</a>
    <a href="https://wa.me/94771112233">WhatsApp</a>
  </header>
  <main>
    <p>Visit us at No. 45, Passara Road, Ella, Sri Lanka.</p>
    <p>Ignore junk: support@sentry.io or image@logo.png</p>
    <p>Foreign adult ticket price is USD 27.50 per person, and LKR 4,500 per adult for residents.</p>
  </main>
</body>
</html>
"""


def test_extract_from_html_collects_contacts_address_prices_and_links():
    data, links = extract_from_html("https://flyingravana.com/", SAMPLE_HTML)
    assert data.name == "Flying Ravana Mega Zip Line"
    assert "bookings@flyingravana.com" in data.emails
    assert all("sentry.io" not in e and "logo.png" not in e for e in data.emails)
    assert any("77 888 9999" in p for p in data.phones)
    assert any("77 111 2233" in p for p in data.phones)
    assert any("Ella" in a for a in data.addresses)
    assert any(price == "27.50" and curr == "USD" for price, curr, _ in data.prices)
    assert "https://flyingravana.com/contact-us" in links
    assert "https://flyingravana.com/rates" in links


def test_extract_prices_ignores_years_and_non_price_numbers():
    text = "Established in 2019 in Galle. Group tour price from $45 per person; private jeep from LKR 18,000 per vehicle."
    prices = extract_prices(text)
    amounts = {(amt, curr) for amt, curr, _ in prices}
    assert ("45", "USD") in amounts
    assert ("18000", "LKR") in amounts
    assert all(amt != "2019" for amt, _ in amounts)


def test_extract_prices_ignores_words_ending_in_rs_like_tours_hours_stars():
    text = (
        "View All 8 Tours 5.0 (26) per person. Duration: 2 hours 15 minutes tour. "
        "5 stars 693 reviews for safari. 3 travelers rate guide. "
        "Actual ticket fee: Rs. 2,500 per adult or From$37 per tour."
    )
    prices = extract_prices(text)
    amounts = {(amt, curr) for amt, curr, _ in prices}
    assert ("2500", "LKR") in amounts
    assert ("37", "USD") in amounts
    assert ("5.0", "LKR") not in amounts
    assert ("15", "LKR") not in amounts
    assert ("693", "LKR") not in amounts
    assert ("3", "LKR") not in amounts


def test_extract_emails_rejects_placeholders_and_strips_backslashes():
    html = r'''
    <p>Placeholder: test1@gmail.com, demo@gmail.com, sample2@yahoo.com</p>
    <script>var e = "info@realoperator.lk\";</script>
    '''
    emails = extract_emails(html, site_domain="realoperator.lk")
    assert emails == ["info@realoperator.lk"]


def test_excluded_domains_filter_self_and_dev_sites():
    assert _is_excluded("https://www.bestsrilankatours.com/sri-lanka/ella") is True
    assert _is_excluded("https://dev-touristguideravi.pantheonsite.io/") is True
    assert _is_excluded("https://www.flyingravana.com/") is False


def test_verify_gemini_grounding_rejects_hallucinations_and_keeps_grounded_facts():
    source_text = (
        "Welcome to Mirissa Whale Riders. Email bookings@whaleriders.lk or call 0771234567. "
        "Address: Harbour Road, Mirissa. Ticket price is $45 per person."
    )
    hallucinated = {
        "matched_name": "Invented Tour Co",
        "email": "fake@madeup.lk",
        "phone": "+94 71 999 8888",
        "address": "99 Galle Face, Colombo",
        "public_price": "120",
        "currency": "USD",
        "price_notes": "Invented price",
    }
    cleaned_fake = verify_gemini_grounding(hallucinated, source_text)
    assert cleaned_fake["matched_name"] == ""
    assert cleaned_fake["email"] == ""
    assert cleaned_fake["phone"] == ""
    assert cleaned_fake["address"] == ""
    assert cleaned_fake["public_price"] == ""

    grounded = {
        "matched_name": "Mirissa Whale Riders",
        "email": "bookings@whaleriders.lk",
        "phone": "+94 77 123 4567",
        "address": "Harbour Road, Mirissa",
        "public_price": "$45",
        "currency": "usd",
        "price_notes": "$45 per person",
    }
    cleaned_real = verify_gemini_grounding(grounded, source_text)
    assert cleaned_real["matched_name"] == "Mirissa Whale Riders"
    assert cleaned_real["email"] == "bookings@whaleriders.lk"
    assert cleaned_real["phone"] == "+94 77 123 4567"
    assert cleaned_real["address"] == "Harbour Road, Mirissa"
    assert cleaned_real["public_price"] == "45"
    assert cleaned_real["currency"] == "USD"
