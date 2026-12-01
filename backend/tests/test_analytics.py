from backend.analytics import Filters, build_report, normalize_record

AS_OF = "2026-12-01"
SALARY = {"salary_unit": "annual_lakh_inr", "salary_pay_basis": "total"}


def test_exact_percentiles_pair_hike_and_independent_coverage():
    rows = [
        {"id": str(n), "currentCTC": n, "expectedCTC": n * 2}
        for n in range(1, 11)
    ]
    rows.extend(
        [
            {"id": "expected-only", "expectedCTC": 42},
            {"id": "invalid", "currentCTC": 0},
        ]
    )
    report = build_report(rows, Filters(), AS_OF, SALARY)
    assert report["metrics"]["current"] == {
        "p10": 1.9,
        "p25": 3.25,
        "p50": 5.5,
        "p75": 7.75,
        "p90": 9.1,
    }
    assert report["metrics"]["hike"] == 100
    assert report["metrics"]["currentN"] == 10
    assert report["metrics"]["expectedN"] == 11
    assert report["metrics"]["pairedN"] == 10


def test_aem_brief_recovers_only_candidate_evidence_and_respects_experience():
    profile = {
        "id": "aem",
        "candidateId": "person-aem",
        "name": "Private Name",
        "email": "private@example.com",
        "city": "Bengalore",
        "currentDesignation": "Senior Developer",
        "currentEmployer": "RetailCo",
        "lastEmployer": "PriorCo",
        "employmentStatus": "unemployed",
        "totalExp": "13",
        "candidateBrief": "13 years overall, including 11+ years of AEM experience.",
        "jobDescription": "Require Java, Sling and OSGi.",
    }
    stored = normalize_record(profile)
    assert "Private Name" not in str(stored)
    assert "private@example.com" not in str(stored)
    assert (
        "11+ years of AEM"
        in stored["skillEvidence"]["Adobe Experience Manager"]
    )
    assert stored["person_id"] is None
    assert stored["employer"] is None
    assert stored["lastEmployer"] == "PriorCo"
    assert stored["employmentConflict"] is True
    assert (
        build_report(
            [stored],
            Filters(city="BLR", skillsAll=["AEM"]),
            AS_OF,
            normalized=True,
        )["count"]
        == 1
    )
    assert (
        build_report(
            [profile],
            Filters(experienceMin=7, experienceMax=12, skillsAll=["AEM"]),
            AS_OF,
        )["count"]
        == 0
    )
    report = build_report([profile], Filters(skillsAll=["Sling"]), AS_OF)
    assert report["count"] == 0
    assert report["eligibility"]["needsVerification"] == 1


def test_availability_uses_recent_candidate_confirmation_and_a_joining_date():
    base = {
        "verificationType": "candidate_confirmation",
        "verifiedAt": "2026-11-01",
    }
    rows = [
        {"id": "boundary", **base, "joiningDate": "2026-12-20"},
        {"id": "late", **base, "joiningDate": "2026-12-21"},
        {
            "id": "stale",
            **base,
            "verifiedAt": "2026-10-31",
            "joiningDate": "2026-12-10",
        },
        {
            "id": "profile-update",
            **base,
            "verificationType": "profile_updated",
            "joiningDate": "2026-12-02",
        },
        {"id": "notice-only", "noticePeriod": "immediate"},
    ]
    report = build_report(rows, Filters(targetDate="2026-12-20"), AS_OF)
    assert report["metrics"]["available"] == 1
    assert report["availability"]["verified"] == 2
    assert report["availability"]["stale"] == 1
    assert report["availability"]["unverified"] == 2


def test_small_salary_cells_are_suppressed_in_all_breakdowns():
    rows = [
        {
            "id": str(n),
            "currentDesignation": "Engineer",
            "city": "Bengaluru",
            "currentEmployer": "Company",
            "totalExp": 7.5,
            "currentCTC": 25,
            "expectedCTC": 28,
        }
        for n in range(9)
    ]
    report = build_report(rows, Filters(), AS_OF, SALARY)
    assert report["roles"][0]["median"] is None
    assert report["metrics"]["current"]["p50"] is None
    assert report["metrics"]["expected"]["p50"] is None
    assert report["metrics"]["hike"] is None
    for section in (
        "city",
        "employer",
        "compensationByExperience",
        "cityExperience",
    ):
        valid_cells = [
            row
            for row in report["sections"][section]["rows"]
            if row["currentN"]
        ]
        assert len(valid_cells) == 1
        assert valid_cells[0]["median"] is None
        assert valid_cells[0]["currentN"] == 9


def test_documented_portal_fields_and_explicit_person_id():
    profile = {
        "_id": {"$oid": "0123456789abcdef01234567"},
        "currentOrganization": "Current Ltd",
        "lastOrganization": "Prior Ltd",
        "readyToRelocate": "yes",
        "preferredLocation": "BLR",
        "highestEducation": "B.Tech.",
        "currentDesignation": "Accountant",
    }
    settings = {"person_id_confirmed": True, "person_id_field": "_id"}
    out = build_report([profile, profile], Filters(), AS_OF, settings)
    assert out["count"] == 1
    for key, name in {
        "employer": "Current Ltd",
        "lastEmployer": "Prior Ltd",
        "preferredCities": "Bengaluru",
        "degree": "BTech",
    }.items():
        assert out["sections"][key]["rows"][0]["name"] == name
    assert out["metrics"]["available"] is None


def test_brief_matching_applies_to_non_technical_roles_with_conservative_evidence():
    raw = {
        "currentDesignation": "Accountant",
        "candidateBrief": "Worked on payroll. Seeking experience in financial analysis. JD: Must have SQL.",
    }
    confirmed = build_report([raw], Filters(skillsAll=["Payroll"]), AS_OF)
    assert confirmed["count"] == 1
    assert (
        build_report([raw], Filters(skillsAll=["Financial Analysis"]), AS_OF)[
            "eligibility"
        ]["related"]
        == 1
    )
    assert build_report([raw], Filters(skillsAll=["SQL"]), AS_OF)["count"] == 0


def test_detail_response_keeps_hands_on_evidence_and_flags_employer_conflict():
    detail = {
        "_id": "fixture-detail",
        "currentDesignation": "Architect",
        "jobTitle": "Target consultant",
        "currentOrganization": "Fixture employer",
        "reasonForChange": "Currently not working and seeking a new role.",
        "candidateBrief": "Includes 8+ years of hands-on Adobe Experience Manager delivery.",
        "highestEducation": "Master of Business Administration",
        "currentLocation": "Bengalore",
        "preferredLocation": "Bangalore",
        "totalExp": 13,
        "noticePeriod": "immediate",
    }
    row = normalize_record(detail)
    assert row["employmentConflict"] and row["employer"] is None
    assert row["degree"] == "MBA"
    report = build_report(
        [detail],
        Filters(role="Architect", city="BLR", skillsAll=["AEM"]),
        AS_OF,
    )
    assert report["count"] == 1
    assert report["coverage"]["unknowns"]["employmentConflict"] == 1
    assert report["metrics"]["available"] is None
    assert (
        build_report([detail], Filters(experienceMax=12), AS_OF)["count"] == 0
    )
    wording = {
        **detail,
        "reasonForChange": "Currently not working on payroll.",
    }
    assert normalize_record(wording)["employer"] == "Fixture employer"
