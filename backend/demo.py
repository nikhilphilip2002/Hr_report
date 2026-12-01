"""Synthetic profiles for the explicitly selected demonstration pool."""

from datetime import date, timedelta
from random import Random
from typing import Any

DEMO_SCOPE = "Aroha synthetic demonstration pool"
DEMO_SETTINGS: dict[str, Any] = {
    "scope": DEMO_SCOPE,
    "person_id_confirmed": True,
    "salary_unit": "annual_lakh_inr",
    "salary_pay_basis": "total",
}
ROLE_MIX = (
    (
        "Accountant",
        20,
        ("Financial Reporting", "Payroll", "Tax Accounting", "Excel"),
    ),
    (
        "Recruiter",
        14,
        ("Recruitment", "Sourcing", "Interviewing", "Client Management"),
    ),
    ("Software Engineer", 48, ("Python", "TypeScript", "Java", "REST APIs")),
    ("Data Engineer", 42, ("Python", "SQL", "Apache Spark", "Airflow")),
    ("Cloud Architect", 38, ("AWS", "Kubernetes", "Terraform", "Azure")),
    (
        "AI Engineer",
        36,
        (
            "LangGraph",
            "Python",
            "Tool Calling",
            "Retrieval Augmented Generation",
        ),
    ),
    (
        "Technical Project Manager",
        34,
        ("Project Management", "Agile", "Regulatory Reporting", "SQL"),
    ),
    ("AEM Developer", 16, ("AEM", "Java", "Sling", "OSGi")),
    (
        "Business Analyst",
        12,
        ("Business Analysis", "SQL", "Power BI", "Agile"),
    ),
    (
        "Security Engineer",
        8,
        ("Cloud Security", "Python", "AWS", "Threat Modeling"),
    ),
)
EMPLOYERS = (
    "Kaveri Systems",
    "Deccan Ledger",
    "Tamarind Cloud",
    "Monsoon Labs",
    "Indigo Harbour",
    "Nilgiri Digital",
    "Sahyadri Works",
)
CITIES = (
    ("Bengaluru", "Bangalore", "Bengalore", "BLR"),
    ("Hyderabad",),
    ("Pune",),
    ("Mumbai",),
    ("Chennai",),
    ("Delhi NCR",),
    ("Kochi",),
)


def demo_records(as_of: date) -> list[dict[str, Any]]:
    fixture = Random(214)
    records: list[dict[str, Any]] = []
    person_number = 0
    for role_number, (role, size, role_skills) in enumerate(ROLE_MIX):
        early_experience = 6 if role_number in (2, 4) else 2
        for cohort_index in range(size):
            person_number += 1
            experience = round(fixture.uniform(early_experience, 15.9), 1)
            if role == "AI Engineer" and cohort_index < 4:
                experience = (6.9, 7.0, 12.0, 12.1)[cohort_index]
            city_options = fixture.choices(CITIES, (42, 20, 13, 9, 7, 6, 3))[0]
            salary = round(
                6
                + experience * 2
                + fixture.uniform(-3, 7)
                + role_number * 0.7,
                1,
            )
            notice = fixture.choices(
                ("Immediate", "1 month", 45, 60, 90, 120, "Negotiable"),
                (15, 30, 16, 18, 14, 4, 3),
            )[0]
            verified = cohort_index % 8 != 0
            verification_age = fixture.randint(1, 60)
            skills = [role_skills[0], *fixture.sample(role_skills[1:], k=2)]
            if role == "AI Engineer" and cohort_index % 3 == 0:
                skills.append("Multi-Agent Systems")
            degree = fixture.choice(
                ["BTech", "BE", "BSc", "MCA", "MBA", "MTech"]
            )
            profile: dict[str, Any] = {
                "id": f"demo-record-{person_number}",
                "candidateId": f"demo-person-{person_number}",
                "clientId": "demo-fixtures",
                "currentDesignation": role,
                "totalExp": experience
                if cohort_index % 17 != 0 or cohort_index == 0
                else None,
                "relevantExp": round(
                    experience * fixture.uniform(0.5, 0.95), 1
                ),
                "currentEmployer": fixture.choice(EMPLOYERS)
                if cohort_index % 9
                else None,
                "lastEmployer": fixture.choice(EMPLOYERS)
                if cohort_index % 4
                else None,
                "employmentStatus": "currently employed"
                if cohort_index % 9
                else "unemployed",
                "candidateSource": fixture.choice(
                    ("Referral", "Direct application", "Sourcing", "Job board")
                ),
                "city": fixture.choice(city_options)
                if cohort_index % 13
                else None,
                "preferredCities": fixture.sample(
                    [options[0] for options in CITIES], k=2
                ),
                "relocation": fixture.choice((True, True, False, None)),
                "qualifications": [degree]
                if cohort_index % 4
                else ["BTech", degree],
                "educationHistoryComplete": cohort_index % 5 != 0,
                "skills": skills,
                "currentCTC": salary if cohort_index % 15 else None,
                "expectedCTC": round(salary * fixture.uniform(1.04, 1.35), 1)
                if cohort_index % 12
                else None,
                "noticePeriod": notice,
                "verificationType": "candidate_confirmation"
                if verified
                else None,
                "verifiedAt": (
                    as_of - timedelta(days=verification_age)
                ).isoformat()
                if verified
                else None,
                "joiningDate": (
                    as_of + timedelta(days=fixture.randint(0, 100))
                ).isoformat()
                if verified
                else None,
            }
            records.append(profile)
            if cohort_index % 18 == 10:
                records.append(
                    {**profile, "id": f"demo-submission-{person_number}"}
                )
    return records
