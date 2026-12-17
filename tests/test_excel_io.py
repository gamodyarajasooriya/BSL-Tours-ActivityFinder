"""Unit tests for Excel loading, slug hint extraction, and workbook export."""

from io import BytesIO

import openpyxl

from src.excel_io import (
    ActivityRow,
    EnrichedActivity,
    build_enriched_workbook,
    extract_slug_hints,
    load_activities,
)


def _sample_workbook_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Activities"
    ws.cell(row=1, column=1, value="Activities")
    headers = [
        "Area",
        "Activity",
        "Duration",
        "Group size",
        "What our page says is included",
        "Can you arrange it?",
        "Page on our website",
    ]
    for col_idx, header in enumerate(headers, start=1):
        ws.cell(row=4, column=col_idx, value=header)

    ws.cell(row=5, column=1, value="Mirissa")
    ws.cell(row=5, column=2, value="Blue Whale Watching Tour")
    ws.cell(row=5, column=3, value="4 hours")
    ws.cell(row=5, column=4, value="8-15")
    ws.cell(row=5, column=5, value="Captain and guide; Life jackets")
    ws.cell(row=5, column=7, value="/sri-lanka/mirissa/activities/blue-whale-watching-tour-raja")

    ws.cell(row=6, column=1, value="Ella")
    ws.cell(row=6, column=2, value="Flying Ravana Mega Zip Line")
    ws.cell(row=6, column=3, value="2 hours")
    ws.cell(row=6, column=4, value="max 20")
    ws.cell(row=6, column=5, value="Safety equipment; One zip line ride")
    ws.cell(row=6, column=7, value="/sri-lanka/ella/activities/flying-ravana-mega-zip-line")

    # Add an extra sheet to verify preservation
    ws_ref = wb.create_sheet("Read me")
    ws_ref.cell(row=1, column=1, value="Keep me intact")

    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_extract_slug_hints_finds_operator_token():
    hints = extract_slug_hints(
        "/sri-lanka/mirissa/activities/blue-whale-watching-tour-raja",
        "Mirissa",
        "Blue Whale Watching Tour",
    )
    assert hints == ("raja",)


def test_load_activities_reads_rows():
    raw_bytes = _sample_workbook_bytes()
    rows = load_activities(raw_bytes)
    assert len(rows) == 2
    assert rows[0].area == "Mirissa"
    assert rows[0].slug_hints == ("raja",)
    assert "raja" in rows[0].search_query.lower()
    assert rows[1].row_number == 6


def test_build_enriched_workbook_preserves_original_and_adds_call_list():
    raw_bytes = _sample_workbook_bytes()
    rows = load_activities(raw_bytes)

    r1 = EnrichedActivity(
        source=rows[0],
        matched_name="Raja and the Whales",
        email="info@rajaandthewhales.com",
        phone="+94 77 123 4567",
        address="Mirissa Harbor, Sri Lanka",
        website="https://rajaandthewhales.com",
        public_price="65",
        currency="USD",
        price_notes="Adult ticket $65 per person",
        provider="Test",
        confidence="High",
    )
    r2 = EnrichedActivity(
        source=rows[1],
        matched_name="Flying Ravana",
        website="https://flyingravana.com",
        provider="Test",
        confidence="Low",
    )

    out_bytes = build_enriched_workbook(raw_bytes, [r1, r2])
    wb = openpyxl.load_workbook(BytesIO(out_bytes))
    assert "Activity Public Data" in wb.sheetnames
    assert "Needs Call List" in wb.sheetnames
    assert "Area Summary" in wb.sheetnames
    assert "Read me" in wb.sheetnames
    assert wb["Read me"].cell(row=1, column=1).value == "Keep me intact"

    call_ws = wb["Needs Call List"]
    # Header + 1 row needing call (r2)
    assert call_ws.max_row == 2
    assert call_ws.cell(row=2, column=3).value == "Flying Ravana Mega Zip Line"
    wb.close()
