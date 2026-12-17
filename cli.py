"""Command-line runner for the BSL Tours Activity Finder."""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

from src.excel_io import EnrichedActivity, build_enriched_workbook, load_activities
from src.pipeline import enrich_activities
from src.providers import SearchConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Look up public contact details and prices for activities in a BSL Tours Excel file."
    )
    parser.add_argument("--input", "-i", required=True, help="Path to the input BSL Tours .xlsx file")
    parser.add_argument("--output", "-o", default="", help="Path for the enriched .xlsx output file")
    parser.add_argument("--areas", nargs="*", default=[], help="Optional area filter (e.g. --areas Ella Mirissa)")
    parser.add_argument("--limit", type=int, default=0, help="Max rows to process (0 = all)")
    parser.add_argument("--no-scrape", action="store_true", help="Skip visiting matched websites")
    parser.add_argument("--no-cache", action="store_true", help="Ignore cached lookups")
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Input file not found: {input_path}")
        return 1

    output_path = Path(args.output) if args.output else input_path.with_name(f"{input_path.stem}_enriched.xlsx")
    rows = load_activities(input_path)
    if args.areas:
        allowed = {a.strip().lower() for a in args.areas}
        rows = [r for r in rows if r.area.strip().lower() in allowed]
    if args.limit > 0:
        rows = rows[: args.limit]

    print(f"Loaded {len(rows)} activities from {input_path.name}")
    config = SearchConfig.from_env()
    config.scrape_websites = not args.no_scrape

    def _progress(done: int, total: int, item: EnrichedActivity) -> None:
        print(f"[{done}/{total}] {item.source.area} | {item.source.activity} -> {item.status} ({item.matched_name or 'No match'})")

    results = enrich_activities(
        rows=rows,
        config=config,
        use_cache=not args.no_cache,
        progress_callback=_progress,
    )

    out_bytes = build_enriched_workbook(input_path, results)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(out_bytes)

    needs_call = sum(1 for r in results if r.needs_call)
    print(f"\nSaved enriched workbook to: {output_path}")
    print(f"Summary: {len(results)} processed | {len(results) - needs_call} complete | {needs_call} need follow-up call")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
