"""Batch pipeline with disk caching and progress reporting."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import threading
from typing import Any, Callable

import httpx

from .excel_io import ActivityRow, EnrichedActivity
from .providers import DEFAULT_HEADERS, SearchConfig, run_single_lookup


class LookupCache:
    """Thread-safe JSON disk cache keyed by search query and provider mode."""

    def __init__(self, cache_path: Path | str = Path("cache/lookup_cache.json")) -> None:
        self.path = Path(cache_path)
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._data = {}

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            return self._data.get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")


def _provider_mode_key(config: SearchConfig) -> str:
    if config.google_places_api_key:
        return "google_places"
    if config.serper_api_key:
        return "serper"
    return "free_web"


def enrich_activities(
    rows: list[ActivityRow],
    config: SearchConfig,
    cache_path: Path | str = Path("cache/lookup_cache.json"),
    use_cache: bool = True,
    max_workers: int | None = None,
    progress_callback: Callable[[int, int, EnrichedActivity], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> list[EnrichedActivity]:
    """Enrich a list of ActivityRow records with public contact and pricing data."""
    cache = LookupCache(cache_path) if use_cache else None
    mode = _provider_mode_key(config)
    workers = max_workers or (4 if mode != "free_web" else 2)

    ordered_results: list[EnrichedActivity | None] = [None] * len(rows)

    def _process(idx: int, row: ActivityRow) -> tuple[int, EnrichedActivity]:
        query = row.search_query
        cache_key = f"{mode}::{query.lower()}"
        cached = cache.get(cache_key) if cache else None
        if cached is not None:
            payload = cached
        else:
            with httpx.Client(headers=DEFAULT_HEADERS) as client:
                payload = run_single_lookup(
                    query=query,
                    activity_name=row.activity,
                    area=row.area,
                    config=config,
                    client=client,
                )
            if cache and payload.get("provider") != "None (No public match)":
                cache.set(cache_key, payload)

        enriched = EnrichedActivity(
            source=row,
            matched_name=payload.get("matched_name", ""),
            email=payload.get("email", ""),
            phone=payload.get("phone", ""),
            address=payload.get("address", ""),
            website=payload.get("website", ""),
            source_url=payload.get("source_url", ""),
            public_price=payload.get("public_price", ""),
            currency=payload.get("currency", ""),
            price_notes=payload.get("price_notes", ""),
            search_query_used=query,
            provider=payload.get("provider", ""),
            confidence=payload.get("confidence", "Low"),
        )
        return idx, enriched

    completed_count = 0
    total = len(rows)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_process, idx, row) for idx, row in enumerate(rows)]
        for future in as_completed(futures):
            if should_stop and should_stop():
                for pending in futures:
                    pending.cancel()
                break
            idx, enriched = future.result()
            ordered_results[idx] = enriched
            completed_count += 1
            if progress_callback:
                progress_callback(completed_count, total, enriched)

    return [item for item in ordered_results if item is not None]
