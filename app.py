"""FastAPI web application for the BSL Tours Activity Finder."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import threading
import uuid
import webbrowser

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
import uvicorn

from src.excel_io import EnrichedActivity, build_enriched_workbook, load_activities
from src.pipeline import enrich_activities
from src.providers import SearchConfig


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML = BASE_DIR / "static" / "index.html"

app = FastAPI(title="BSL Tours Activity Finder")


@dataclass
class JobState:
    """In-memory state for an active or completed enrichment job."""

    job_id: str
    filename: str
    source_bytes: bytes
    total: int
    completed: int = 0
    done: bool = False
    last_activity: str = ""
    error: str = ""
    results: list[EnrichedActivity] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


JOBS: dict[str, JobState] = {}


def _serialize_result(item: EnrichedActivity) -> dict[str, object]:
    return {
        "row_number": item.source.row_number,
        "area": item.source.area,
        "activity": item.source.activity,
        "status": item.status,
        "needs_call": item.needs_call,
        "matched_name": item.matched_name,
        "email": item.email,
        "phone": item.phone,
        "address": item.address,
        "website": item.website,
        "source_url": item.source_url,
        "public_price": item.public_price,
        "currency": item.currency,
        "price_notes": item.price_notes,
        "provider": item.provider,
        "confidence": item.confidence,
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    """Serve the browser UI."""
    if not INDEX_HTML.exists():
        raise HTTPException(status_code=500, detail="UI template static/index.html not found.")
    return HTMLResponse(
        INDEX_HTML.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/api/config-status")
def config_status() -> dict[str, bool]:
    """Return whether optional API keys are configured in .env (booleans only)."""
    cfg = SearchConfig.from_env()
    return {
        "google_places": bool(cfg.google_places_api_key),
        "serper": bool(cfg.serper_api_key),
        "gemini": bool(cfg.gemini_api_key),
    }


@app.post("/api/inspect")
async def inspect_workbook(file: UploadFile = File(...)) -> dict[str, object]:
    """Parse an uploaded .xlsx file and return activity counts by area."""
    content = await file.read()
    try:
        rows = load_activities(content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Excel workbook: {exc}") from exc

    area_counts = Counter(r.area or "Unknown" for r in rows)
    areas = [{"area": name, "count": area_counts[name]} for name in sorted(area_counts.keys())]
    return {
        "filename": file.filename or "workbook.xlsx",
        "total_activities": len(rows),
        "areas": areas,
    }


@app.post("/api/jobs")
async def start_job(
    file: UploadFile = File(...),
    areas_json: str = Form("[]"),
    limit_rows: int = Form(0),
    google_places_api_key: str = Form(""),
    serper_api_key: str = Form(""),
    gemini_api_key: str = Form(""),
    scrape_websites: bool = Form(True),
    use_cache: bool = Form(True),
) -> dict[str, object]:
    """Start a background public-data lookup job for the uploaded workbook."""
    content = await file.read()
    try:
        all_rows = load_activities(content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid Excel workbook: {exc}") from exc

    try:
        selected_areas = json.loads(areas_json)
        if not isinstance(selected_areas, list):
            selected_areas = []
    except json.JSONDecodeError:
        selected_areas = []

    target_rows = [r for r in all_rows if not selected_areas or r.area in selected_areas]
    if limit_rows > 0:
        target_rows = target_rows[:limit_rows]
    if not target_rows:
        raise HTTPException(status_code=400, detail="No activities matched the selected area filter.")

    env_cfg = SearchConfig.from_env()
    config = SearchConfig(
        google_places_api_key=google_places_api_key.strip() or env_cfg.google_places_api_key,
        serper_api_key=serper_api_key.strip() or env_cfg.serper_api_key,
        gemini_api_key=gemini_api_key.strip() or env_cfg.gemini_api_key,
        scrape_websites=scrape_websites,
    )

    job_id = uuid.uuid4().hex[:12]
    job = JobState(
        job_id=job_id,
        filename=file.filename or "bsl_activities.xlsx",
        source_bytes=content,
        total=len(target_rows),
    )
    JOBS[job_id] = job

    def _run() -> None:
        try:
            def _on_progress(done: int, total: int, item: EnrichedActivity) -> None:
                with job.lock:
                    job.completed = done
                    job.last_activity = f"{item.source.area} - {item.source.activity}"
                    job.results.append(item)

            final_results = enrich_activities(
                rows=target_rows,
                config=config,
                use_cache=use_cache,
                progress_callback=_on_progress,
            )
            with job.lock:
                job.results = final_results
                job.completed = len(final_results)
                job.done = True
        except Exception as exc:
            with job.lock:
                job.error = str(exc)
                job.done = True

    threading.Thread(target=_run, daemon=True).start()
    return {"job_id": job_id, "total": len(target_rows)}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, object]:
    """Return live progress and results for a job."""
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    with job.lock:
        return {
            "job_id": job.job_id,
            "total": job.total,
            "completed": job.completed,
            "done": job.done,
            "last_activity": job.last_activity,
            "error": job.error,
            "results": [_serialize_result(item) for item in job.results],
        }


@app.get("/api/jobs/{job_id}/download")
def download_job_excel(job_id: str) -> Response:
    """Export the completed job results as an enriched Excel workbook."""
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    with job.lock:
        if not job.done:
            raise HTTPException(status_code=409, detail="Job is still running.")
        out_bytes = build_enriched_workbook(job.source_bytes, job.results)
        out_name = f"enriched_{Path(job.filename).stem}.xlsx"

    return Response(
        content=out_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
    )


if __name__ == "__main__":
    url = "http://127.0.0.1:8000"
    print(f"Starting BSL Tours Activity Finder at {url}")
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=8000)
