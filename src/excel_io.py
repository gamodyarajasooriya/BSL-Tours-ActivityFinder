"""Excel workbook parsing and enriched report generation for BSL Tours."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import re
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill("solid", fgColor="0F3D32")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
STATUS_FILLS = {
    "Found (Contact + Price)": PatternFill("solid", fgColor="DCFCE7"),
    "Partial (Contact Only)": PatternFill("solid", fgColor="FEF9C3"),
    "Partial (Price Only)": PatternFill("solid", fgColor="FEF3C7"),
    "Needs Call": PatternFill("solid", fgColor="FEE2E2"),
}
STOPWORDS = {
    "and",
    "the",
    "of",
    "in",
    "to",
    "at",
    "by",
    "for",
    "with",
    "from",
    "sri",
    "lanka",
    "tour",
    "tours",
    "activity",
    "activities",
    "experience",
    "day",
    "trip",
    "walk",
}


@dataclass(frozen=True)
class ActivityRow:
    """Represents a single row extracted from the BSL Activities tab."""

    row_number: int
    area: str
    activity: str
    duration: str
    group_size: str
    included: str
    page_path: str
    slug_hints: tuple[str, ...] = field(default_factory=tuple)

    @property
    def search_query(self) -> str:
        """Build a focused search query for the activity in Sri Lanka."""
        parts = [self.activity]
        if self.slug_hints:
            parts.extend(self.slug_hints[:2])
        if self.area.lower() not in self.activity.lower():
            parts.append(self.area)
        parts.append("Sri Lanka")
        return " ".join(parts)


@dataclass
class EnrichedActivity:
    """Enriched lookup result for a single ActivityRow."""

    source: ActivityRow
    matched_name: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    website: str = ""
    source_url: str = ""
    public_price: str = ""
    currency: str = ""
    price_notes: str = ""
    search_query_used: str = ""
    provider: str = ""
    confidence: str = "Low"
    error: str = ""

    @property
    def has_contact(self) -> bool:
        return bool(self.email or self.phone)

    @property
    def has_price(self) -> bool:
        return bool(self.public_price)

    @property
    def status(self) -> str:
        if self.has_contact and self.has_price:
            return "Found (Contact + Price)"
        if self.has_contact:
            return "Partial (Contact Only)"
        if self.has_price:
            return "Partial (Price Only)"
        return "Needs Call"

    @property
    def needs_call(self) -> bool:
        return not (self.has_contact and self.has_price)


def extract_slug_hints(page_path: str, area: str, activity: str) -> tuple[str, ...]:
    """Extract extra operator or location tokens present in the URL slug but not the title."""
    if not page_path:
        return ()
    slug = page_path.rstrip("/").split("/")[-1]
    slug_tokens = [tok for tok in re.split(r"[^a-zA-Z0-9]+", slug.lower()) if len(tok) >= 3]
    existing_words = set(re.split(r"[^a-zA-Z0-9]+", f"{area} {activity}".lower()))
    hints: list[str] = []
    for token in slug_tokens:
        if token in existing_words or token in STOPWORDS:
            continue
        if token not in hints:
            hints.append(token)
    return tuple(hints)


def _find_activities_sheet(wb: openpyxl.Workbook) -> openpyxl.worksheet.worksheet.Worksheet:
    for name in wb.sheetnames:
        if name.strip().lower() == "activities":
            return wb[name]
    raise ValueError("Could not find an 'Activities' sheet in the uploaded Excel workbook.")


def _detect_header_row(ws: openpyxl.worksheet.worksheet.Worksheet) -> tuple[int, dict[str, int]]:
    for row_idx in range(1, min(ws.max_row, 15) + 1):
        col_map: dict[str, int] = {}
        for col_idx in range(1, ws.max_column + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if isinstance(val, str):
                cleaned = val.strip().lower()
                if cleaned:
                    col_map[cleaned] = col_idx
        if "area" in col_map and "activity" in col_map:
            return row_idx, col_map
    raise ValueError("Could not locate header columns ('Area', 'Activity') in the Activities sheet.")


def _cell_str(ws: openpyxl.worksheet.worksheet.Worksheet, row_idx: int, col_idx: int | None) -> str:
    if col_idx is None:
        return ""
    val = ws.cell(row=row_idx, column=col_idx).value
    return str(val).strip() if val is not None else ""


def load_activities(source: str | Path | bytes | BytesIO) -> list[ActivityRow]:
    """Load activity rows from a BSL Tours Excel workbook."""
    if isinstance(source, (bytes, bytearray)):
        stream = BytesIO(source)
        wb = openpyxl.load_workbook(stream, data_only=True, read_only=False)
    elif isinstance(source, BytesIO):
        source.seek(0)
        wb = openpyxl.load_workbook(source, data_only=True, read_only=False)
    else:
        wb = openpyxl.load_workbook(Path(source), data_only=True, read_only=False)

    try:
        ws = _find_activities_sheet(wb)
        header_row, col_map = _detect_header_row(ws)

        area_col = col_map["area"]
        activity_col = col_map["activity"]
        duration_col = col_map.get("duration")
        group_col = col_map.get("group size")
        included_col = col_map.get("what our page says is included")
        page_col = col_map.get("page on our website")

        rows: list[ActivityRow] = []
        for row_idx in range(header_row + 1, ws.max_row + 1):
            area = _cell_str(ws, row_idx, area_col)
            activity = _cell_str(ws, row_idx, activity_col)
            if not area and not activity:
                continue
            if not activity:
                continue
            page_path = _cell_str(ws, row_idx, page_col)
            rows.append(
                ActivityRow(
                    row_number=row_idx,
                    area=area,
                    activity=activity,
                    duration=_cell_str(ws, row_idx, duration_col),
                    group_size=_cell_str(ws, row_idx, group_col),
                    included=_cell_str(ws, row_idx, included_col),
                    page_path=page_path,
                    slug_hints=extract_slug_hints(page_path, area, activity),
                )
            )
        return rows
    finally:
        wb.close()


def _style_sheet(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    headers: list[str],
    rows_data: list[list[Any]],
    status_col_idx: int | None = None,
) -> None:
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    for r_offset, row_values in enumerate(rows_data, start=2):
        ws.append(row_values)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r_offset, column=col_idx)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if status_col_idx is not None:
            status_cell = ws.cell(row=r_offset, column=status_col_idx)
            fill = STATUS_FILLS.get(str(status_cell.value or ""))
            if fill is not None:
                status_cell.fill = fill

    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows_data) + 1)}"

    for col_idx, header in enumerate(headers, start=1):
        max_len = len(header)
        for row in rows_data[:200]:
            val = str(row[col_idx - 1] or "")
            max_len = max(max_len, min(len(val), 48))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, min(max_len + 3, 45))


def build_enriched_workbook(
    original_source: str | Path | bytes | BytesIO | None,
    results: list[EnrichedActivity],
) -> bytes:
    """Create an enriched .xlsx workbook preserving original tabs and adding lookup sheets."""
    if original_source is None:
        wb = openpyxl.Workbook()
        # Remove default empty sheet when creating standalone output
        wb.remove(wb.active)
    elif isinstance(original_source, (bytes, bytearray)):
        wb = openpyxl.load_workbook(BytesIO(original_source))
    elif isinstance(original_source, BytesIO):
        original_source.seek(0)
        wb = openpyxl.load_workbook(original_source)
    else:
        wb = openpyxl.load_workbook(Path(original_source))

    for tab_name in ("Activity Public Data", "Needs Call List", "Area Summary"):
        if tab_name in wb.sheetnames:
            del wb[tab_name]

    # 1. Activity Public Data
    ws_data = wb.create_sheet(title="Activity Public Data", index=0)
    data_headers = [
        "Excel Row",
        "Area",
        "Activity",
        "Duration",
        "Group Size",
        "Status",
        "Matched Business / Venue",
        "Email",
        "Telephone / WhatsApp",
        "Address",
        "Website",
        "Public Cost Found",
        "Currency",
        "Price Context / Notes",
        "Source URL",
        "Search Query Used",
        "Provider",
        "Confidence",
    ]
    data_rows = [
        [
            r.source.row_number,
            r.source.area,
            r.source.activity,
            r.source.duration,
            r.source.group_size,
            r.status,
            r.matched_name,
            r.email,
            r.phone,
            r.address,
            r.website,
            r.public_price,
            r.currency,
            r.price_notes or r.error,
            r.source_url,
            r.search_query_used,
            r.provider,
            r.confidence,
        ]
        for r in results
    ]
    _style_sheet(ws_data, data_headers, data_rows, status_col_idx=6)

    # 2. Needs Call List
    ws_call = wb.create_sheet(title="Needs Call List", index=1)
    call_headers = [
        "Excel Row",
        "Area",
        "Activity",
        "Status",
        "Missing Info",
        "Matched Business / Venue",
        "Telephone / WhatsApp",
        "Email",
        "Website",
        "What We Know (Address / Notes)",
        "Call Outcome / Net Rate",
        "Called By / Date",
    ]
    call_rows: list[list[Any]] = []
    for r in results:
        if not r.needs_call:
            continue
        missing_parts: list[str] = []
        if not r.has_contact:
            missing_parts.append("Contact (Phone/Email)")
        elif not r.phone:
            missing_parts.append("Phone")
        if not r.has_price:
            missing_parts.append("Cost/Rate")
        call_rows.append(
            [
                r.source.row_number,
                r.source.area,
                r.source.activity,
                r.status,
                ", ".join(missing_parts),
                r.matched_name,
                r.phone,
                r.email,
                r.website,
                r.address or r.price_notes or r.source.included,
                "",
                "",
            ]
        )
    _style_sheet(ws_call, call_headers, call_rows, status_col_idx=4)

    # 3. Area Summary
    ws_summary = wb.create_sheet(title="Area Summary", index=2)
    summary_headers = [
        "Area",
        "Total Activities",
        "Found (Contact + Price)",
        "Partial (Contact Only)",
        "Partial (Price Only)",
        "Needs Call (No Contact/Price)",
        "Emails Found",
        "Phones Found",
    ]
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in results:
        bucket = counts[r.source.area or "Unknown"]
        bucket["total"] += 1
        bucket[r.status] += 1
        if r.email:
            bucket["emails"] += 1
        if r.phone:
            bucket["phones"] += 1

    summary_rows: list[list[Any]] = []
    for area_name in sorted(counts.keys()):
        b = counts[area_name]
        summary_rows.append(
            [
                area_name,
                b["total"],
                b["Found (Contact + Price)"],
                b["Partial (Contact Only)"],
                b["Partial (Price Only)"],
                b["Needs Call"],
                b["emails"],
                b["phones"],
            ]
        )
    _style_sheet(ws_summary, summary_headers, summary_rows)

    output = BytesIO()
    wb.save(output)
    wb.close()
    return output.getvalue()
