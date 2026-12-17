"""Endpoint tests for the FastAPI web interface."""

from io import BytesIO
import time

from fastapi.testclient import TestClient
import openpyxl

import app as web_app
from src.excel_io import EnrichedActivity


def _make_sample_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Activities"
    for col_idx, header in enumerate(["Area", "Activity", "Page on our website"], start=1):
        ws.cell(row=4, column=col_idx, value=header)
    ws.cell(row=5, column=1, value="Mirissa")
    ws.cell(row=5, column=2, value="Blue Whale Watching Tour")
    ws.cell(row=5, column=3, value="/sri-lanka/mirissa/activities/blue-whale-watching-tour-raja")
    ws.cell(row=6, column=1, value="Ella")
    ws.cell(row=6, column=2, value="Flying Ravana Mega Zip Line")
    ws.cell(row=6, column=3, value="/sri-lanka/ella/activities/flying-ravana-mega-zip-line")
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_index_and_inspect_workbook():
    client = TestClient(web_app.app)
    res = client.get("/")
    assert res.status_code == 200
    assert "BSL Tours" in res.text

    xlsx_bytes = _make_sample_xlsx()
    inspect_res = client.post(
        "/api/inspect",
        files={"file": ("sample.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert inspect_res.status_code == 200
    payload = inspect_res.json()
    assert payload["total_activities"] == 2
    assert {a["area"] for a in payload["areas"]} == {"Mirissa", "Ella"}


def test_job_lifecycle_and_download(monkeypatch):
    def fake_enrich(rows, config, use_cache=True, progress_callback=None, **kwargs):
        results = []
        for idx, row in enumerate(rows, start=1):
            item = EnrichedActivity(
                source=row,
                matched_name="Test Operator",
                email="info@test.lk",
                phone="+94 77 000 0000",
                public_price="50",
                currency="USD",
                provider="Mock",
                confidence="High",
            )
            results.append(item)
            if progress_callback:
                progress_callback(idx, len(rows), item)
        return results

    monkeypatch.setattr(web_app, "enrich_activities", fake_enrich)

    client = TestClient(web_app.app)
    xlsx_bytes = _make_sample_xlsx()
    start_res = client.post(
        "/api/jobs",
        files={"file": ("sample.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"areas_json": '["Mirissa"]', "limit_rows": "0"},
    )
    assert start_res.status_code == 200
    job_id = start_res.json()["job_id"]

    job_data = {}
    for _ in range(20):
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        job_data = poll.json()
        if job_data["done"]:
            break
        time.sleep(0.05)

    assert job_data["done"] is True
    assert job_data["completed"] == 1
    assert job_data["results"][0]["area"] == "Mirissa"

    dl_res = client.get(f"/api/jobs/{job_id}/download")
    assert dl_res.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(dl_res.content))
    assert "Activity Public Data" in wb.sheetnames
    assert "Needs Call List" in wb.sheetnames
    wb.close()
