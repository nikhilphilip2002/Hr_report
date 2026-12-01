"""Output contracts exercised using saved aggregates only."""

import io

import openpyxl
import pytest

from backend import outputs


@pytest.fixture
def report():
    return {
        "id": "report-17",
        "createdAt": "2026-11-05T13:05:00Z",
        "snapshot": {
            "id": "snapshot-12",
            "source": "Anonymized fixture",
            "scope": "Aroha internal pool",
            "refreshedAt": "2026-11-04T15:00:00Z",
            "records": 60,
        },
        "scope": "Aroha internal pool",
        "cutoff": "2026-11-04T15:00:00Z",
        "filters": {"experienceMin": 7},
        "count": 12,
        "unit": "annual lakh INR",
        "roles": [
            {
                "name": "=Engineer",
                "count": 12,
                "share": 100,
                "median": 25,
                "expectedMedian": None,
                "currentN": 11,
                "expectedN": 9,
            },
        ],
        "metrics": {
            "current": {"p10": 21, "p25": 23, "p50": 25, "p75": 27, "p90": 29},
            "expected": dict.fromkeys(("p10", "p25", "p50", "p75", "p90")),
            "currentN": 11,
            "expectedN": 9,
            "pairedN": 9,
            "hike": None,
            "available": 2,
        },
        "availability": {
            "count": 2,
            "verified": 3,
            "stale": 1,
            "unverified": 8,
            "windowDays": 30,
        },
        "coverage": {
            "records": 12,
            "resolvedPeople": None,
            "ambiguousRecords": 0,
            "identityVerified": False,
            "unknowns": {"currentSalary": 1},
        },
        "eligibility": {
            "confirmed": 12,
            "needsVerification": 3,
            "related": 0,
            "ineligible": 45,
        },
        "sections": {
            "cityExperience": {
                "title": "City × experience",
                "description": "Current CTC by band.",
                "status": "partial",
                "rows": [
                    {
                        "city": "Bengaluru",
                        "experience": "7–12",
                        "median": 25,
                        "currentN": 11,
                    }
                ],
            },
        },
        "summary": "Reviewed by the analyst.",
        "contact": "private.person@example.invalid",
    }


def test_workbook_reproduces_frozen_report_and_writes_untrusted_labels_as_text(
    report,
):
    workbook = openpyxl.load_workbook(io.BytesIO(outputs.export_xlsx(report)))
    data = {sheet.title: list(sheet.values) for sheet in workbook}
    cells = [cell for sheet in workbook for row in sheet for cell in row]
    for expected in (
        "report-17",
        "snapshot-12",
        "Reviewed by the analyst.",
        12,
        25,
        "Insufficient sample",
        "Bengaluru",
        "7–12",
        "2026-11-04T15:00:00Z",
    ):
        assert expected in [c.value for c in cells]
    assert all(c.data_type != "f" for c in cells)
    assert "private.person" not in str(data)
    assert "=Engineer" in str(data)


def test_saved_report_prints_multiple_pdf_pages_with_a_long_designation_table(
    report,
):
    import re

    report["roles"] *= 15
    pdf = outputs.export_pdf(report)
    assert pdf.startswith(b"%PDF-")
    assert len(re.findall(rb"/Type /Page\b", pdf)) >= 4


def test_without_endpoint_analyst_can_use_manual_filters_and_deterministic_summary(
    report, monkeypatch
):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert outputs.parse_query("Engineers with 7–12 years", ["Engineer"]) == {
        "available": False,
        "filters": {},
    }
    summary = outputs.make_summary(report)
    assert "12" in summary and "25" in summary
    assert "private.person" not in summary


def test_model_sees_only_scoped_slots_and_published_summary_facts(
    report, monkeypatch
):
    import json

    import httpx

    monkeypatch.setenv("LLM_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "fixture-model")
    policy_inputs = []
    responses = [
        {"role": "option1", "experienceMin": 7, "experienceMax": 12},
        {"summary": "The internal cohort contains 12 matching records."},
        {"role": "arbitrary title", "rawRecord": "unknown"},
        {"summary": "The cohort has 999 matched records."},
    ]

    def model(url, *, json: dict, **kwargs):
        import json as json_module

        policy_inputs.append(json)
        response = {
            "choices": [
                {"message": {"content": json_module.dumps(responses.pop(0))}}
            ]
        }
        return httpx.Response(
            200, request=httpx.Request("POST", url), json=response
        )

    monkeypatch.setattr(httpx, "post", model)
    query = "Show Engineer with 7 to 12 years, Anna <private.person@example.invalid>"
    assert outputs.parse_query(query, ["Engineer", "Other"]) == {
        "available": True,
        "filters": {
            "role": "Engineer",
            "experienceMin": 7,
            "experienceMax": 12,
        },
    }
    assert (
        outputs.make_summary(report)
        == "The internal cohort contains 12 matching records."
    )
    messages = json.dumps(policy_inputs)
    for forbidden in (
        "private.person",
        "Anna",
        "Engineer",
        "report-17",
        "snapshot-12",
        "=Engineer",
    ):
        assert forbidden not in messages
    assert outputs.parse_query(query, ["Engineer", "Other"]) == {
        "available": False,
        "filters": {},
    }
    assert "999" not in outputs.make_summary(report)


@pytest.mark.parametrize("ids", [["local-model"], ["one", "two"], []])
def test_discovers_only_unambiguous_model_when_unconfigured(
    report, monkeypatch, ids
):
    import httpx

    monkeypatch.setenv("LLM_BASE_URL", "https://serving.invalid/v1")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("LLM_API_KEY", "fixture")

    def catalog(url, **kwargs):
        assert url == "https://serving.invalid/v1/models"
        assert kwargs["headers"] == {"Authorization": "Bearer fixture"}
        return httpx.Response(
            200,
            json={"data": [{"id": i} for i in ids]},
            request=httpx.Request("GET", url),
        )

    def completion(url, **kwargs):
        assert ids == ["local-model"] and kwargs["json"]["model"] == ids[0]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"summary":"Reviewed internal supply."}'
                        }
                    }
                ]
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "get", catalog)
    monkeypatch.setattr(httpx, "post", completion)
    text = outputs.make_summary(report)
    assert (text == "Reviewed internal supply.") == (len(ids) == 1)
