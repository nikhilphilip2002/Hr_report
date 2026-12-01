"""Local analyst API for candidate refresh, report preview and saved exports."""

import hashlib
import os
import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend import analytics, outputs
from backend.demo import DEMO_SCOPE, DEMO_SETTINGS, demo_records
from backend.source import (
    LIVE_WINDOW,
    CandidateAPI,
    SourceConfigurationError,
    SourceError,
    fetch_candidates,
)
from backend.storage import ReportStore, Snapshot

DEMO_SCOPE_KEY = "synthetic-fixtures"
NO_LIVE_SCOPE_KEY = "no-live-authorization"


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReportRequest(RequestBody):
    filters: analytics.Filters = Field(default_factory=analytics.Filters)


class ParseRequest(RequestBody):
    query: str = Field(min_length=1, max_length=2000)


class SummaryRequest(RequestBody):
    summary: str = Field(max_length=8000)


def _candidate_reporting_settings() -> dict[str, Any]:
    def enabled(key: str) -> bool:
        return os.environ.get(key, "").strip().lower() in ("true", "1")

    return {
        "person_id_confirmed": enabled("CANDIDATE_PERSON_ID_CONFIRMED"),
        "person_id_field": os.getenv("CANDIDATE_PERSON_ID_FIELD", "").strip(),
        "salary_unit": os.environ.get("CANDIDATE_SALARY_UNIT", "").strip()
        or None,
        "salary_pay_basis": os.environ.get(
            "CANDIDATE_SALARY_PAY_BASIS", ""
        ).strip()
        or None,
        "industry_approved": enabled("CANDIDATE_INDUSTRY_APPROVED"),
        "department_approved": enabled("CANDIDATE_DEPARTMENT_APPROVED"),
    }


def _timestamp(instant: datetime | None = None) -> str:
    return (
        (instant or datetime.now(UTC))
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _loopback_origin(origin: str) -> bool:
    try:
        url = urlsplit(origin)
        return url.scheme in ("http", "https") and url.hostname in (
            "localhost",
            "127.0.0.1",
            "::1",
        )
    except ValueError:
        return False


def create_app(
    *,
    sqlite_path: str | Path | None = None,
    candidate_api: CandidateAPI | None = None,
    candidate_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    configuration_error: str | None = None
    live_scope_key = NO_LIVE_SCOPE_KEY
    try:
        candidate_api = (
            candidate_api
            if candidate_api is not None
            else CandidateAPI.from_env()
        )
        endpoint = candidate_api.endpoint()
        live_scope_key = hashlib.sha256(
            f"{endpoint}\0{candidate_api.scope}\0{candidate_api.token}".encode()
        ).hexdigest()
    except SourceConfigurationError as error:
        configuration_error = str(error)

    live_settings = _candidate_reporting_settings()
    path = Path(
        sqlite_path
        or os.environ.get("SQLITE_PATH")
        or "data/hr-report.sqlite3"
    )
    store = ReportStore(path, (live_scope_key, DEMO_SCOPE_KEY))
    refresh_lock = Lock()
    job_lock = Lock()
    job: dict[str, str] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        store.initialize()
        yield

    app = FastAPI(
        title="Aroha Talent Intelligence",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def protect_local_requests(request: Request, call_next):
        if request.method in ("POST", "PATCH"):
            origin = request.headers.get("origin")
            if request.headers.get("sec-fetch-site") == "cross-site" or (
                origin is not None and not _loopback_origin(origin)
            ):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Use the local analyst dashboard."},
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        _request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": "Check the report filters and request values."},
        )

    @app.exception_handler(sqlite3.Error)
    async def storage_unavailable(
        _request: Request, _error: sqlite3.Error
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": "The local report database is unavailable."},
        )

    def publish(
        raw: list[dict[str, Any]],
        source: Literal["demo", "live"],
        scope_key: str,
        scope: str,
        reconciliation: str,
        settings: dict[str, Any],
        now: datetime,
    ) -> dict[str, str | int]:
        report_settings = {
            **settings,
            "scope": scope,
            "normalization_version": analytics.NORMALIZATION_VERSION,
        }
        try:
            records = [
                analytics.normalize_record(record, report_settings)
                for record in raw
            ]
            overview = analytics.build_report(
                records,
                analytics.Filters(),
                now,
                report_settings,
                normalized=True,
            )
            roles = sorted(
                {
                    item["name"]
                    for item in overview["roles"]
                    if item["name"] != analytics.UNKNOWN
                },
                key=str.casefold,
            )
            snapshot = Snapshot(
                id=uuid4().hex,
                source=source,
                scope=scope,
                refreshed_at=_timestamp(now),
                records=len(records),
                roles=roles,
                reconciliation=reconciliation,
            )
            store.publish(snapshot, scope_key, report_settings, records)
        except (ValueError, RecursionError):
            raise HTTPException(
                status_code=502,
                detail="Candidate records could not be normalized for reporting.",
            ) from None
        return snapshot.metadata()

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        snapshot = store.active_snapshot()
        return {
            "snapshot": snapshot.metadata() if snapshot else None,
            "roles": snapshot.roles if snapshot else [],
            "reports": store.report_index(),
        }

    def reserve_live_refresh() -> CandidateAPI:
        if configuration_error is not None or candidate_api is None:
            raise HTTPException(status_code=503, detail=configuration_error)
        if not refresh_lock.acquire(blocking=False):
            raise HTTPException(
                status_code=409,
                detail="A candidate refresh is already in progress.",
            )
        return candidate_api

    def refresh_snapshot(source: CandidateAPI) -> dict[str, str | int]:
        as_of = datetime.now(UTC)
        start = as_of - LIVE_WINDOW
        try:
            raw = fetch_candidates(
                source, transport=candidate_transport, as_of=as_of
            )
        except SourceError as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        return publish(
            raw,
            "live",
            live_scope_key,
            f"{source.scope} · Created in the last 45 days ({_timestamp(start)} to {_timestamp(as_of)})",
            "Window based on createdAt. Early termination assumes the portal lists records newest first. "
            "Ordering was checked on the pages read; a stable upstream snapshot is unverified.",
            {**live_settings, "created_window_start": _timestamp(start)},
            as_of,
        )

    @app.post("/api/refresh")
    def refresh() -> dict[str, str | int]:
        source = reserve_live_refresh()
        try:
            return refresh_snapshot(source)
        finally:
            refresh_lock.release()

    def run_refresh_job(source: CandidateAPI) -> None:
        outcome = {
            "state": "failed",
            "detail": "The local service could not complete the refresh.",
        }
        try:
            snapshot = refresh_snapshot(source)
            outcome = {"state": "completed", "snapshotId": str(snapshot["id"])}
        except HTTPException as error:
            outcome = {"state": "failed", "detail": str(error.detail)}
        finally:
            with job_lock:
                job.update(outcome)
                refresh_lock.release()

    @app.post("/api/refresh/jobs", status_code=202)
    def start_refresh(tasks: BackgroundTasks) -> dict[str, str]:
        source = reserve_live_refresh()
        with job_lock:
            job.clear()
            job.update(id=uuid4().hex, state="running")
            tasks.add_task(run_refresh_job, source)
            return job.copy()

    @app.get("/api/refresh/jobs/{job_id}")
    def refresh_status(job_id: str) -> dict[str, str]:
        with job_lock:
            if job.get("id") != job_id:
                raise HTTPException(
                    status_code=404,
                    detail="Refresh is no longer tracked. Check the latest snapshot.",
                )
            return job.copy()

    @app.post("/api/demo")
    def demo() -> dict[str, str | int]:
        if not refresh_lock.acquire(blocking=False):
            raise HTTPException(
                status_code=409,
                detail="A candidate refresh is already in progress.",
            )
        try:
            now = datetime.now(UTC)
            return publish(
                demo_records(now.date()),
                "demo",
                DEMO_SCOPE_KEY,
                DEMO_SCOPE,
                "Synthetic records for demonstration.",
                DEMO_SETTINGS,
                now,
            )
        finally:
            refresh_lock.release()

    @app.post("/api/parse")
    def parse(body: ParseRequest) -> dict[str, Any]:
        snapshot = store.active_snapshot()
        if snapshot is None:
            return {"available": False, "filters": {}}
        records, _ = store.report_inputs(snapshot.id)
        facets = {}
        for category, field in {
            "cities": "city",
            "employers": "employer",
            "lastEmployers": "lastEmployer",
            "sources": "source",
            "qualifications": "qualifications",
            "skills": "skills",
        }.items():
            values = set()
            for row in records:
                value = row.get(field)
                if isinstance(value, list):
                    values.update(value)
                elif isinstance(value, str):
                    values.add(value)
            facets[category] = sorted(values)
        proposal = outputs.parse_query(
            body.query, snapshot.roles, facets=facets
        )
        try:
            usable = analytics.Filters.model_validate(proposal["filters"])
        except (KeyError, ValidationError):
            return {"filters": {}, "available": False}
        return {
            "filters": usable.model_dump(mode="json", exclude_unset=True),
            "available": proposal.get("available") is True,
        }

    @app.post("/api/reports")
    def create_report(body: ReportRequest) -> dict[str, Any]:
        snapshot = store.active_snapshot()
        if snapshot is None:
            raise HTTPException(
                status_code=409,
                detail="Refresh candidate data or load the demo first.",
            )
        records, settings = store.report_inputs(snapshot.id)
        if (
            body.filters.industry is not None
            and not settings.get("industry_approved")
            or body.filters.department is not None
            and not settings.get("department_approved")
        ):
            raise HTTPException(
                status_code=422,
                detail="This filter is unavailable in the saved scope.",
            )
        report = analytics.build_report(
            records,
            body.filters,
            snapshot.refreshed_at,
            settings,
            normalized=True,
        )
        report.update(
            id=uuid4().hex,
            createdAt=_timestamp(),
            snapshot=snapshot.metadata(),
            filters=body.filters.model_dump(mode="json", exclude_none=True),
        )
        report["summary"] = outputs.make_summary(report)
        store.save_report(report)
        return report

    @app.get("/api/reports/{report_id}")
    def get_report(report_id: str) -> dict[str, Any]:
        report = store.report(report_id)
        if report is None:
            raise HTTPException(
                status_code=404, detail="Saved report not found."
            )
        return report

    @app.patch("/api/reports/{report_id}")
    def update_summary(report_id: str, body: SummaryRequest) -> dict[str, Any]:
        report = store.update_summary(report_id, body.summary)
        if report is None:
            raise HTTPException(
                status_code=404, detail="Saved report not found."
            )
        return report

    @app.get("/api/reports/{report_id}/export")
    def export_report(
        report_id: str, format: Literal["pdf", "xlsx"]
    ) -> Response:
        report = get_report(report_id)
        if format == "pdf":
            try:
                content = outputs.export_pdf(report)
            except outputs.PDFUnavailable:
                raise HTTPException(
                    status_code=503,
                    detail="The PDF renderer is unavailable. Excel remains available.",
                ) from None
            media_type = "application/pdf"
        else:
            content = outputs.export_xlsx(report)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"aroha-talent-insights-{report_id[:8]}.{format}"
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"'
            },
        )

    return app


app = create_app()
