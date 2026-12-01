"""Exercise the registered report handlers and real SQLite without opening a socket."""

import io
from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from openpyxl import load_workbook

from backend.analytics import Filters
from backend.app import ReportRequest, SummaryRequest, create_app
from backend.source import CandidateAPI
from backend.storage import ReportStore


def test_offline_demo_reopens_matching_preview_and_workbook(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    path = tmp_path / "talent.sqlite3"
    # The HTTP app calls this initializer during ASGI lifespan startup.
    ReportStore(
        path, ("no-live-authorization", "synthetic-fixtures")
    ).initialize()

    def handlers():
        app = create_app(sqlite_path=path, candidate_api=CandidateAPI())
        return {
            route.name: route.endpoint
            for route in app.routes
            if isinstance(route, APIRoute)
        }

    api = handlers()
    assert api["status"]()["snapshot"] is None
    snap = api["demo"]()
    pool = api["create_report"](ReportRequest())
    assert snap["source"] == "demo"
    assert pool["count"] == 268 < snap["records"]
    assert sum(role["count"] for role in pool["roles"]) == pool["count"]
    assert pool["metrics"]["available"] is None
    assert pool["metrics"]["current"]["p50"] is not None
    role = api["create_report"](
        ReportRequest(
            filters=Filters(role="Security Engineer", targetDate=date.today())
        )
    )
    assert role["count"] == 8 and role["metrics"]["current"]["p50"] is None
    edited = api["update_summary"](
        role["id"], SummaryRequest(summary="Analyst-approved summary.")
    )
    with pytest.raises(HTTPException):
        api["refresh"]()
    restored = handlers()
    assert restored["status"]()["snapshot"]["id"] == snap["id"]
    assert restored["get_report"](role["id"]) == edited
    download = restored["export_report"](role["id"], "xlsx")
    book = load_workbook(io.BytesIO(download.body), read_only=True)
    overview = {r[0]: r[1] for r in book.worksheets[0].values}
    assert overview["Confirmed matches"] == 8
    assert overview["Executive summary"] == "Analyst-approved summary."
    assert overview["Snapshot ID"] == snap["id"]
    assert overview["Median expected hike (%)"] == "Insufficient sample"


def test_dashboard_refresh_runs_after_request_and_keeps_previous_snapshot_on_failure(
    tmp_path,
):
    import httpx
    from fastapi import BackgroundTasks

    database = tmp_path / "reports.sqlite3"
    ReportStore(database, ("test", "synthetic-fixtures")).initialize()
    fail = False

    def upstream(request):
        if fail:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "records": [
                    {
                        "_id": "fixture",
                        "currentDesignation": "Accountant",
                        "createdAt": datetime.now(UTC)
                        .replace(hour=0, minute=0, second=0, microsecond=0)
                        .isoformat(),
                    }
                ]
            },
        )

    app = create_app(
        sqlite_path=database,
        candidate_api=CandidateAPI(
            url="https://fixture.example/list", token="fixture"
        ),
        candidate_transport=httpx.MockTransport(upstream),
    )
    api = {
        route.name: route.endpoint
        for route in app.routes
        if isinstance(route, APIRoute)
    }
    tasks = BackgroundTasks()
    job = api["start_refresh"](tasks)
    assert api["refresh_status"](job["id"])["state"] == "running"
    with pytest.raises(HTTPException) as duplicate:
        api["start_refresh"](BackgroundTasks())
    assert duplicate.value.status_code == 409
    task = tasks.tasks[0]
    task.func(*task.args, **task.kwargs)
    assert api["refresh_status"](job["id"])["state"] == "completed"
    old = api["status"]()["snapshot"]
    assert old["records"] == 1
    fail = True
    tasks = BackgroundTasks()
    job = api["start_refresh"](tasks)
    task = tasks.tasks[0]
    task.func(*task.args, **task.kwargs)
    assert api["refresh_status"](job["id"])["state"] == "failed"
    assert api["status"]()["snapshot"] == old
