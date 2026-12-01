import httpx
import pytest

from backend.source import CandidateAPI, SourceError, fetch_candidates


def test_fetches_all_pages_and_verifies_configured_total():
    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.params["tenant"] == "approved"
        assert request.headers["Authorization"] == "Bearer example-key"
        assert request.url.params["limit"] == "2"
        page = request.url.params["p"]
        contents = {"0": [{"id": "a"}, {"id": "b"}], "1": [{"id": "c"}]}
        return httpx.Response(
            200,
            json={"result": {"items": contents[page], "total": 3}},
        )

    api = CandidateAPI(
        url="https://candidates.example/records?tenant=approved",
        token="example-key",
        items_path="result.items",
        total_path="result.total",
        page_param="p",
        page_size_param="limit",
        first_page=0,
        page_size=2,
    )

    records = fetch_candidates(api, transport=httpx.MockTransport(upstream))

    assert records == [{"id": "a"}, {"id": "b"}, {"id": "c"}]


def test_captured_portal_request_reconciles_594_pages():
    visited = []

    def upstream(request):
        page = int(request.url.params["page"])
        assert request.method == "GET"
        assert request.url.path == "/api/candidates"
        assert dict(request.url.params) == {
            "search": "",
            "page": str(page),
            "limit": "5",
        }
        visited.append(page)
        first = (page - 1) * 5
        return httpx.Response(
            200,
            json={
                "currentPage": page,
                "totalCount": 2967,
                "totalPages": 594,
                "candidates": [
                    {"_id": str(i)} for i in range(first, min(first + 5, 2967))
                ],
            },
        )

    api = CandidateAPI(
        url="https://records.example/api/candidates?search=",
        page_size_param="limit",
        page_size=5,
        token="test",
        items_path="candidates",
        total_path="totalCount",
        current_page_path="currentPage",
        total_pages_path="totalPages",
    )
    rows = fetch_candidates(api, transport=httpx.MockTransport(upstream))
    assert len(rows) == 2967 and visited == list(range(1, 595))


@pytest.mark.parametrize(
    "change",
    [
        {"currentPage": 1},
        {"totalPages": 3},
        {"totalCount": 5},
        {"candidates": [{"_id": "b"}, {"_id": "c"}]},
    ],
)
def test_inconsistent_portal_pages_are_rejected(change):
    def upstream(request):
        page = int(request.url.params["page"])
        payload = {
            "candidates": [{"_id": k} for k in ("ab" if page == 1 else "cd")],
            "currentPage": page,
            "totalPages": 2,
            "totalCount": 4,
        }
        if page == 2:
            payload.update(change)
        return httpx.Response(200, json=payload)

    api = CandidateAPI(
        url="https://records.example/list",
        token="test",
        items_path="candidates",
        total_path="totalCount",
        current_page_path="currentPage",
        total_pages_path="totalPages",
    )
    with pytest.raises(SourceError):
        fetch_candidates(api, transport=httpx.MockTransport(upstream))


def test_recent_refresh_stops_at_cutoff_within_second_page():
    from datetime import UTC, datetime

    as_of = datetime(2026, 12, 1, 12, tzinfo=UTC)
    pages = [
        ["2026-12-01T13:00:00Z", "2026-11-30T05:00:00Z"],
        ["2026-10-17T17:30:00+05:30", "2026-10-17T11:59:59Z"],
    ]
    visited = []

    def upstream(request):
        page = int(request.url.params["page"])
        visited.append(page)
        return httpx.Response(
            200,
            json={
                "records": [
                    {"_id": d, "createdAt": d} for d in pages[page - 1]
                ],
                "totalCount": 2967,
                "totalPages": 1484,
                "currentPage": page,
            },
        )

    settings = CandidateAPI(
        url="https://records.example/list",
        token="test",
        page_size=2,
        total_path="totalCount",
        total_pages_path="totalPages",
        current_page_path="currentPage",
    )
    rows = fetch_candidates(
        settings, as_of=as_of, transport=httpx.MockTransport(upstream)
    )
    assert visited == [1, 2]
    assert [r["createdAt"] for r in rows] == [pages[0][1], pages[1][0]]


@pytest.mark.parametrize(
    "dates",
    [
        ["2026-09-01T00:00:00Z", "2026-11-30T00:00:00Z"],
        [None],
        ["invalid"],
        ["2026-11-30"],
    ],
)
def test_recent_refresh_rejects_unknown_or_unordered_dates(dates):
    from datetime import UTC, datetime

    settings = CandidateAPI(url="https://records.example/list", token="test")
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"records": [{"createdAt": d} for d in dates]}
        )
    )
    with pytest.raises(SourceError, match="createdAt"):
        fetch_candidates(
            settings,
            as_of=datetime(2026, 12, 1, tzinfo=UTC),
            transport=transport,
        )
