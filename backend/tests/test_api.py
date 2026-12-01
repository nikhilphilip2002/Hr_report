from datetime import UTC, datetime

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.source import CandidateAPI


def test_failed_refresh_keeps_the_last_completed_snapshot_after_restart(
    tmp_path,
):
    created = datetime.now(UTC).isoformat()
    should_fail = False

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "1":
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "id": "first",
                            "currentDesignation": "Data Engineer",
                            "createdAt": created,
                        }
                    ],
                    "total": 2,
                },
            )
        if should_fail:
            return httpx.Response(
                503, text="internal details must stay hidden"
            )
        return httpx.Response(
            200,
            json={
                "records": [
                    {
                        "id": "second",
                        "currentDesignation": "Data Engineer",
                        "createdAt": created,
                    }
                ],
                "total": 2,
            },
        )

    settings = CandidateAPI(
        url="https://candidates.example/list",
        token="test-placeholder",
        page_size=1,
        total_path="total",
    )
    database = tmp_path / "report.sqlite3"
    transport = httpx.MockTransport(upstream)
    with TestClient(
        create_app(
            sqlite_path=database,
            candidate_api=settings,
            candidate_transport=transport,
        )
    ) as client:
        assert client.get("/api/status").json() == {
            "snapshot": None,
            "roles": [],
            "reports": [],
        }
        result = client.post("/api/refresh")
        assert result.status_code == 200
        snapshot = result.json()
        assert snapshot["source"] == "live"
        assert snapshot["records"] == 2
        should_fail = True

        failed = client.post("/api/refresh")
        assert failed.status_code == 502
        assert "internal details" not in failed.text

    with TestClient(
        create_app(
            sqlite_path=database,
            candidate_api=settings,
            candidate_transport=transport,
        )
    ) as client:
        assert client.get("/api/status").json() == {
            "snapshot": snapshot,
            "roles": ["Data Engineer"],
            "reports": [],
        }
