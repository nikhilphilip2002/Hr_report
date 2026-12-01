"""Normalization and deterministic cohort analytics for the internal candidate pool."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Record = dict[str, Any]
Settings = Mapping[str, Any]

NORMALIZATION_VERSION = "2"
METRIC_VERSION = "1"
MINIMUM_SALARY_SAMPLE = 10
LAKH = Decimal(100_000)
UNIT = "annual lakh INR"
UNKNOWN = "Unknown"


class Filters(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )

    role: str | None = None
    city: str | None = None
    employer: str | None = None
    lastEmployer: str | None = None
    source: str | None = None
    qualification: str | None = None
    qualificationAny: list[str] = Field(default_factory=list)
    qualificationExclude: list[str] = Field(default_factory=list)
    department: str | None = None
    industry: str | None = None
    relocation: bool | None = None
    skillsAll: list[str] = Field(default_factory=list)
    skillsAny: list[str] = Field(default_factory=list)
    skillsExclude: list[str] = Field(default_factory=list)
    skillCombinations: list[list[str]] = Field(default_factory=list)
    experienceMin: float | None = Field(default=None, ge=0)
    experienceMax: float | None = Field(default=None, ge=0)
    ctcMin: float | None = Field(default=None, ge=0)
    ctcMax: float | None = Field(default=None, ge=0)
    noticeMin: int | None = Field(default=None, ge=0)
    noticeMax: int | None = Field(default=None, ge=0)
    salaryBasis: Literal["current", "expected"] = "current"
    availabilityWindow: int = Field(default=30, ge=1, le=30)
    targetDate: date | None = None
    verifiedOnly: bool = False
    verifiedActivityDays: int | None = Field(default=None, ge=1, le=365)

    @model_validator(mode="after")
    def validate_ranges(self) -> "Filters":
        for name, lower, upper in (
            ("experience", self.experienceMin, self.experienceMax),
            ("CTC", self.ctcMin, self.ctcMax),
            ("notice", self.noticeMin, self.noticeMax),
        ):
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(
                    f"{name} maximum must be at least its minimum"
                )
        if any(
            not combination or not all(combination)
            for combination in self.skillCombinations
        ):
            raise ValueError(
                "Skill combinations must contain at least one skill"
            )
        return self


def _field(record: Mapping[str, Any], *names: str) -> Any:
    return next(
        (record[name] for name in names if record.get(name) is not None), None
    )


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return _day(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(
        value, (str, int, float, Decimal)
    ):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _key(value: Any) -> str:
    return str(value).strip().casefold() if value is not None else ""


def _label(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    label = " ".join(value.split())
    if (
        not label
        or len(label) > 100
        or "@" in label
        or "://" in label
        or re.fullmatch(r"[+()\d .-]{8,}", label)
        or _key(label)
        in {"-", "n/a", "na", "none", "null", "unknown", "not available"}
    ):
        return None
    return label


def _identifier(value: Any) -> str | None:
    if isinstance(value, Mapping):
        value = value.get("$oid")
    if type(value) not in {int, str}:
        return None
    identifier = str(value).strip()
    return identifier if 0 < len(identifier) <= 150 else None


def _choice(value: Any, aliases: Mapping[str, str]) -> str | None:
    label = _label(value)
    return aliases.get(_key(label), label)


def _city(value: Any) -> str | None:
    return _choice(
        value,
        {
            "bengaluru": "Bengaluru",
            "bangalore": "Bengaluru",
            "bengalore": "Bengaluru",
            "blr": "Bengaluru",
            "bombay": "Mumbai",
            "gurgaon": "Gurugram",
        },
    )


def _skill(value: Any) -> str | None:
    return _choice(
        value,
        {
            "aem": "Adobe Experience Manager",
            "adobe experience manager": "Adobe Experience Manager",
            "agentic ai": "Agentic AI",
            "agentic-ai": "Agentic AI",
            "langgraph": "LangGraph",
            "lang graph": "LangGraph",
            "llm": "LLM",
            "llms": "LLM",
            "osgi": "OSGi",
            "java": "Java",
            "sling": "Sling",
            "tool calling": "Tool Calling",
            "multi-agent systems": "Multi-Agent Systems",
            "technical project management": "Technical Project Management",
            "regulatory reporting": "Regulatory Reporting",
        },
    )


def _degree(value: Any) -> str | None:
    label = _label(value)
    return {
        "be": "BE",
        "bachelorofengineering": "BE",
        "btech": "BTech",
        "bacheloroftechnology": "BTech",
        "bsc": "BSc",
        "bcom": "BCom",
        "ba": "BA",
        "bca": "BCA",
        "bba": "BBA",
        "mtech": "MTech",
        "me": "ME",
        "msc": "MSc",
        "mcom": "MCom",
        "ma": "MA",
        "mba": "MBA",
        "masterofbusinessadministration": "MBA",
        "mca": "MCA",
        "phd": "PhD",
        "ca": "CA",
        "charteredaccountant": "CA",
        "charteredaccountancy": "CA",
    }.get(re.sub(r"[^a-z]", "", _key(label)), label)


def _industry(value: Any) -> str | None:
    return _choice(
        value,
        {
            "banking": "Banking or Financial Services",
            "financial services": "Banking or Financial Services",
            "banking and financial services": "Banking or Financial Services",
            "banking or financial services": "Banking or Financial Services",
            "bfsi": "Banking or Financial Services",
        },
    )


def _list(value: Any, *object_keys: str) -> list[Any]:
    if isinstance(value, str):
        return re.split(r"[,;|\n]", value)
    if isinstance(value, Mapping):
        entry = _field(value, *object_keys)
        return [] if entry is None else [entry]
    if isinstance(value, (list, tuple)):
        return [
            label for entry in value for label in _list(entry, *object_keys)
        ]
    return []


def _unique(values: Iterable[str | None]) -> list[str]:
    return list(
        {value.casefold(): value for value in values if value}.values()
    )


def _normalize_yes_no(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if _key(value) in {"true", "yes", "y", "willing", "open", "1"}:
        return True
    if _key(value) in {"false", "no", "n", "unwilling", "not open", "0"}:
        return False
    return None


def _notice(value: Any) -> int | None:
    if _key(value) in {"immediate", "immediately", "available immediately"}:
        return 0
    if _key(value) in {"one month", "one-month", "a month"}:
        return 30
    match = re.fullmatch(r"(\d+)\s*(days?|months?)?", _key(value))
    if match is None:
        return None
    return int(match[1]) * (30 if (match[2] or "").startswith("month") else 1)


def _years(value: Any) -> float | None:
    if isinstance(value, str):
        value = re.sub(r"\s*(?:years?|yrs?)$", "", value.casefold())
    number = _number(value)
    return float(number) if number is not None and 0 <= number <= 100 else None


def _experience_in_role(raw: Mapping[str, Any]) -> Record | None:
    reading = _field(raw, "relevantExp", "relevantExperience")
    if isinstance(reading, Mapping):
        role = _label(_field(reading, "role", "assessment"))
        years = _years(_field(reading, "years", "value"))
    else:
        role = _label(_field(raw, "relevantExperienceRole", "assessment"))
        years = _years(reading)
    return (
        {"role": role, "years": years}
        if role is not None and years is not None
        else None
    )


# Reviewed reporting vocabulary. Structured skill values can represent any role.
_BRIEF_TERMS = {
    "Adobe Experience Manager": ("Adobe Experience Manager", "AEM"),
    "SQL": ("SQL",),
    "Python": ("Python",),
    "Java": ("Java",),
    "Sling": ("Apache Sling", "Sling"),
    "OSGi": ("OSGi",),
    "Regulatory Reporting": ("regulatory reporting",),
    "Technical Project Management": ("technical project management",),
    "Financial Reporting": ("financial reporting",),
    "Payroll": ("payroll",),
    "Recruitment": ("recruitment",),
    "Financial Analysis": ("financial analysis",),
}
_MENTION = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(alias)
        for aliases in _BRIEF_TERMS.values()
        for alias in aliases
    )
    + r")(?!\w)",
    re.IGNORECASE,
)
_BRIEF_CANONICAL = {
    alias.casefold(): name
    for name, aliases in _BRIEF_TERMS.items()
    for alias in aliases
}
_PRACTICE = re.compile(
    r"(?:\d+(?:\.\d+)?\+?\s*(?:years?|yrs?)\s*(?:(?:of|in|with)\s+)?"
    r"(?:hands[- ]on\s+)?(?:(?:experience|expertise)\s+(?:in|with)\s+|working\s+with\s+)?"
    r"|(?:worked (?:with|on)|implemented|developed with|managed|performed|used|led)\s+)$",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"\b(?:no|not|none|never|without|training only|unclear|required|desired|seeking|learning|may have)\b",
    re.IGNORECASE,
)


def _brief_evidence(value: Any) -> tuple[dict[str, list[str]], list[str]]:
    if not isinstance(value, str):
        return {}, []
    brief = re.split(
        r"\b(?:job description|jd|role requirements)\s*:",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    explicit: dict[str, list[str]] = {}
    related: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+|[;\n]", brief):
        for mention in _MENTION.finditer(sentence):
            name = _BRIEF_CANONICAL[mention.group().casefold()]
            practice = _PRACTICE.search(sentence[: mention.start()])
            if practice and not _UNCERTAIN.search(sentence):
                # Keep the exact evidence phrase and source ID. Surrounding free text may contain PII.
                phrase = sentence[practice.start() : mention.end()]
                explicit.setdefault(name, []).append(phrase)
            else:
                related.append(name)
    if re.search(
        r"\b(?:agentic[ -]ai|langgraph|tool[ -]calling|multi[ -]agent|llms?)\b",
        brief,
        re.IGNORECASE,
    ):
        related.append("Agentic AI")
    return explicit, related


def _skill_evidence(
    raw: Mapping[str, Any],
) -> tuple[dict[str, list[str]], list[str], list[str]]:
    skills = _unique(
        _skill(value)
        for value in _list(
            _field(raw, "skills", "primarySkills", "skillSet"),
            "skill",
            "name",
            "label",
        )
    )
    reviewed = _unique(
        _skill(value)
        for value in _list(
            _field(raw, "reviewedSkills", "confirmedSkills"),
            "skill",
            "name",
            "label",
        )
    )
    absent = _unique(
        _skill(value)
        for value in _list(
            _field(raw, "missingSkills", "absentSkills"),
            "skill",
            "name",
            "label",
        )
    )
    evidence = {
        name: ["candidate skill field"]
        for name in skills
        if name != "Agentic AI"
    }
    for name in reviewed:
        evidence.setdefault(name, []).append("recruiter review")
    extracted, related = _brief_evidence(
        _field(
            raw, "candidateBrief", "candidateProfileBrief", "candidate_brief"
        )
    )
    for name, phrases in extracted.items():
        evidence.setdefault(name, []).extend(phrases)
    if set(skills) & {
        "Agentic AI",
        "LLM",
        "LangGraph",
        "Tool Calling",
        "Multi-Agent Systems",
    }:
        related.append("Agentic AI")
    return evidence, [name for name in related if name not in evidence], absent


def _education(raw: Mapping[str, Any]) -> Record:
    qualifications = _unique(
        _degree(value)
        for field in (
            "degrees",
            "qualifications",
            "education",
            "educationHistory",
            "qualification",
        )
        for value in _list(raw.get(field), "degree", "qualification", "name")
    )
    highest = _degree(
        _field(
            raw, "highestDegree", "highestQualification", "highestEducation"
        )
    )
    if highest and _key(highest) not in {
        _key(value) for value in qualifications
    }:
        qualifications.append(highest)
    if highest is None:
        ranks = {
            "BE": 1,
            "BTech": 1,
            "BSc": 1,
            "BCom": 1,
            "BA": 1,
            "BCA": 1,
            "BBA": 1,
            "MTech": 2,
            "ME": 2,
            "MSc": 2,
            "MCom": 2,
            "MA": 2,
            "MBA": 2,
            "MCA": 2,
            "PhD": 3,
        }
        known = [degree for degree in qualifications if degree in ranks]
        highest = max(known, key=lambda degree: ranks[degree], default=None)
    return {
        "qualifications": qualifications,
        "degree": highest,
        "educationComplete": _normalize_yes_no(
            _field(
                raw, "educationHistoryComplete", "qualificationHistoryComplete"
            )
        )
        is True,
    }


def _verification(raw: Mapping[str, Any]) -> Record:
    verification = raw.get("verification")
    data = verification if isinstance(verification, Mapping) else {}
    event = _label(
        _field(data, "type", "event") or _field(raw, "verificationType")
    )
    verified = _day(
        _field(data, "verifiedAt", "date")
        or _field(raw, "verifiedAt", "verificationDate")
    )
    joining = _day(
        _field(data, "joiningDate")
        or _field(raw, "joiningDate", "verifiedJoiningDate")
    )
    event_key = re.sub(r"[\s-]+", "_", _key(event))
    joining_confirmed = event_key in {
        "candidate_confirmation",
        "candidate_confirmed",
        "joining_confirmation",
    }
    return {
        "verificationType": event_key or None,
        "verifiedAt": verified.isoformat()
        if verified
        and (
            joining_confirmed
            or event_key
            in {"candidate_contact", "verified_contact", "candidate_response"}
        )
        else None,
        "joiningDate": joining.isoformat()
        if joining and joining_confirmed
        else None,
    }


def _salary(
    value: Any,
    settings: Settings,
    date_value: Any = None,
    currency: Any = None,
) -> Record | None:
    unit = settings.get("salary_unit")
    basis = settings.get("salary_pay_basis")
    if isinstance(value, Mapping):
        unit = _field(value, "unit", "salaryUnit") or unit
        basis = _field(value, "payBasis", "pay_basis", "basis") or basis
        date_value = (
            _field(value, "effectiveDate", "effective_date") or date_value
        )
        currency = _field(value, "currency", "currencyCode") or currency
        value = _field(value, "amount", "value")
    amount = _number(value)
    multiplier = {
        "annual_inr": 1,
        "annual_lakh_inr": 100_000,
        "monthly_inr": 12,
    }.get(_key(unit))
    pay_basis = {
        "ctc": "total",
        "total": "total",
        "total ctc": "total",
        "fixed": "fixed",
        "fixed pay": "fixed",
        "base": "base",
        "base pay": "base",
    }.get(_key(basis))
    effective = _day(date_value)
    if (
        amount is None
        or amount <= 0
        or amount > Decimal("1e30")
        or multiplier is None
        or pay_basis is None
        or (date_value is not None and effective is None)
        or (currency is not None and _key(currency) not in {"inr", "₹"})
    ):
        return None
    annual = amount * multiplier
    if annual > Decimal("1e30"):
        return None
    return {
        "annualInr": str(annual.normalize()),
        "payBasis": pay_basis,
        "effectiveDate": effective.isoformat() if effective else None,
    }


def normalize_record(
    raw: Mapping[str, Any], settings: Settings | None = None
) -> Record:
    """Retain only the reporting fields needed for a frozen snapshot."""
    settings = settings or {}
    employment = _choice(
        _field(raw, "employmentStatus"),
        {
            "employed": "Employed",
            "unemployed": "Unemployed",
            "not employed": "Unemployed",
            "not working": "Unemployed",
            "between jobs": "Unemployed",
            "working": "Employed",
            "currently employed": "Employed",
            "currently unemployed": "Unemployed",
        },
    )
    employer = _label(
        _field(raw, "currentEmployer", "currentCompany", "currentOrganization")
    )
    # A statement about current employment can contradict the organization field.
    # Keep project-specific statements such as "not working on payroll" distinct.
    change_reason = raw.get("reasonForChange")
    reports_unemployed = isinstance(change_reason, str) and bool(
        re.match(
            r"^\s*(?:i(?: am|'m)\s+)?currently (?:not working|unemployed)"
            r"(?:[.!;]\s*|\s*$|\s+and (?:looking|seeking)\b)",
            change_reason,
            re.IGNORECASE,
        )
    )
    employment_conflict = (
        employer is not None
        and (employment == "Unemployed" or reports_unemployed)
        or reports_unemployed
        and employment == "Employed"
    )
    if reports_unemployed and employment == "Employed":
        employment = None
    evidence, related, absent = _skill_evidence(raw)
    absent_keys = {_key(name) for name in absent}
    source = _label(_field(raw, "candidateSource", "source"))
    observed = _day(_field(raw, "observedAt", "updatedAt", "createdAt"))
    return {
        "record_id": _identifier(
            _field(raw, "recordId", "submissionId", "id", "_id", "record_id")
        ),
        "person_id": (
            _identifier(raw.get(str(settings["person_id_field"])))
            if settings.get("person_id_field")
            else _identifier(
                _field(raw, "personId", "candidateId", "person_id")
            )
        )
        if settings.get("person_id_confirmed") is True
        else None,
        "source_client": _identifier(
            _field(raw, "tenantId", "clientId", "source_client")
        ),
        "observedAt": observed.isoformat() if observed else None,
        "normalizationVersion": NORMALIZATION_VERSION,
        "role": _label(
            _field(raw, "currentDesignation", "designation", "role")
        ),
        "city": _city(_field(raw, "city", "currentCity", "currentLocation")),
        "preferredCities": _unique(
            _city(value)
            for value in _list(
                _field(
                    raw,
                    "preferredCities",
                    "preferredLocations",
                    "preferredLocation",
                ),
                "city",
                "name",
                "location",
            )
        ),
        "relocation": _normalize_yes_no(
            _field(raw, "relocation", "willingToRelocate", "readyToRelocate")
        ),
        "employer": None if employment_conflict else employer,
        "lastEmployer": _label(
            _field(
                raw,
                "lastEmployer",
                "lastCompany",
                "previousEmployer",
                "lastOrganization",
            )
        ),
        "employmentStatus": employment,
        "employmentConflict": employment_conflict,
        "experience": _years(
            _field(raw, "totalExp", "totalExperience", "experience")
        ),
        "relevantExperience": _experience_in_role(raw),
        "source": _choice(
            source,
            {
                "linkedin": "LinkedIn",
                "naukri": "Naukri",
                "referral": "Referral",
            },
        ),
        "sourceRaw": source,
        "notice": _notice(_field(raw, "noticePeriod", "noticeDays", "notice")),
        "skills": [name for name in evidence if _key(name) not in absent_keys],
        "relatedSkills": related,
        "absentSkills": [
            name
            for name in absent
            if _key(name) not in {_key(n) for n in evidence}
        ],
        "conflictedSkills": [
            name for name in evidence if _key(name) in absent_keys
        ],
        "skillEvidence": evidence,
        "skillsComplete": _normalize_yes_no(
            _field(raw, "skillsComplete", "skillHistoryComplete")
        )
        is True,
        "industries": _unique(
            _industry(value)
            for value in _list(
                _field(raw, "industries", "industry", "industryExperience"),
                "industry",
                "name",
            )
        )
        if settings.get("industry_approved") is True
        else [],
        "department": _label(raw.get("department"))
        if settings.get("department_approved") is True
        else None,
        **_education(raw),
        **_verification(raw),
        "currentSalary": _salary(
            _field(raw, "currentCTC", "currentCtc", "currentSalary"),
            settings,
            _field(raw, "currentCtcEffectiveDate"),
            _field(raw, "salaryCurrency"),
        ),
        "expectedSalary": _salary(
            _field(raw, "expectedCTC", "expectedCtc", "expectedSalary"),
            settings,
            _field(raw, "expectedCtcEffectiveDate"),
            _field(raw, "salaryCurrency"),
        ),
    }


def _agreement(values: Iterable[Any]) -> Any:
    known = [value for value in values if value is not None]
    if not known:
        return None
    first = known[0]
    if isinstance(first, str):
        return (
            min(known)
            if all(_key(value) == _key(first) for value in known)
            else None
        )
    return first if all(value == first for value in known) else None


def _resolve(records: list[Record]) -> Record:
    """Use agreeing visible facts and preserve additive evidence across submissions."""
    if len(records) == 1:
        return records[0]
    resolved = {
        field: _agreement(record[field] for record in records)
        for field in (
            "role",
            "city",
            "relocation",
            "employer",
            "lastEmployer",
            "employmentStatus",
            "experience",
            "relevantExperience",
            "source",
            "notice",
            "degree",
            "department",
            "currentSalary",
            "expectedSalary",
        )
    }
    for field in (
        "preferredCities",
        "qualifications",
        "industries",
        "relatedSkills",
    ):
        resolved[field] = _unique(
            value for record in records for value in record[field]
        )
    for field in ("educationComplete", "skillsComplete"):
        resolved[field] = any(record[field] for record in records)
    skills = _unique(value for record in records for value in record["skills"])
    absent = _unique(
        value for record in records for value in record["absentSkills"]
    )
    conflicts = _unique(
        [
            *(
                _skill(value)
                for record in records
                for value in record["conflictedSkills"]
            ),
            *(
                skill
                for skill in skills
                if _key(skill) in {_key(value) for value in absent}
            ),
        ]
    )
    conflict_names = {_key(value) for value in conflicts}
    resolved["skills"] = [
        skill for skill in skills if _key(skill) not in conflict_names
    ]
    resolved["absentSkills"] = [
        skill for skill in absent if _key(skill) not in conflict_names
    ]
    resolved["conflictedSkills"] = conflicts
    employers = {
        _key(record["employer"]) for record in records if record["employer"]
    }
    employment_conflict = (
        any(record["employmentConflict"] for record in records)
        or len(employers) > 1
        or (
            bool(employers)
            and any(
                record["employmentStatus"] == "Unemployed"
                for record in records
            )
        )
    )
    resolved["employmentConflict"] = employment_conflict
    if employment_conflict:
        resolved["employer"] = None
    resolved["verifiedAt"] = max(
        (r["verifiedAt"] for r in records if r["verifiedAt"]), default=None
    )
    confirmations = {
        (record["verifiedAt"], record["joiningDate"])
        for record in records
        if record["verifiedAt"] and record["joiningDate"]
    }
    last_confirmation = max(
        (confirmation[0] for confirmation in confirmations), default=None
    )
    resolved["joiningDate"] = _agreement(
        joining
        for verified, joining in confirmations
        if verified == last_confirmation
    )
    resolved["joiningVerifiedAt"] = last_confirmation
    return resolved


def _skill_match(
    record: Record, name: str
) -> Literal["confirmed", "unknown", "related", "absent"]:
    key = _key(_skill(name))
    if key in {_key(skill) for skill in record["skills"]}:
        return "confirmed"
    if key in {_key(skill) for skill in record["conflictedSkills"]}:
        return "unknown"
    if key in {_key(skill) for skill in record["relatedSkills"]}:
        return "related"
    if record["skillsComplete"] or key in {
        _key(skill) for skill in record["absentSkills"]
    }:
        return "absent"
    return "unknown"


def _window_start(cutoff: date, days: int) -> date:
    return cutoff - timedelta(days=days)


def _eligible(
    record: Record,
    filters: Filters,
    cutoff: date,
    salary: tuple[Decimal, str] | None,
) -> str:
    checks: list[bool | None] = []
    related = False
    for requested, known in (
        (filters.role, record["role"]),
        (_city(filters.city), record["city"]),
        (filters.employer, record["employer"]),
        (filters.lastEmployer, record["lastEmployer"]),
        (filters.source, record["source"]),
        (filters.department, record["department"]),
        (filters.relocation, record["relocation"]),
    ):
        if requested is not None:
            checks.append(
                None if known is None else _key(requested) == _key(known)
            )
    for value, lower, upper in (
        (record["experience"], filters.experienceMin, filters.experienceMax),
        (record["notice"], filters.noticeMin, filters.noticeMax),
        (float(salary[0]) if salary else None, filters.ctcMin, filters.ctcMax),
    ):
        if lower is not None or upper is not None:
            checks.append(
                None
                if value is None
                else (
                    (lower is None or value >= lower)
                    and (upper is None or value <= upper)
                )
            )
    qualifications = {
        _key(qualification) for qualification in record["qualifications"]
    }
    required = (
        [filters.qualification]
        if filters.qualification
        else filters.qualificationAny
    )
    if required:
        matches = bool(
            qualifications & {_key(_degree(name)) for name in required}
        )
        checks.append(
            matches if matches or record["educationComplete"] else None
        )
    if filters.qualificationExclude:
        matches = bool(
            qualifications
            & {_key(_degree(name)) for name in filters.qualificationExclude}
        )
        checks.append(
            not matches if matches or record["educationComplete"] else None
        )
    if filters.industry:
        industries = {_key(industry) for industry in record["industries"]}
        checks.append(
            _key(_industry(filters.industry)) in industries
            if industries
            else None
        )
    if filters.verifiedOnly or filters.verifiedActivityDays is not None:
        verified = _day(record["verifiedAt"])
        start = _window_start(
            cutoff, filters.verifiedActivityDays or filters.availabilityWindow
        )
        checks.append(
            start <= verified <= cutoff
            if verified is not None and verified <= cutoff
            else None
        )
    for skill in filters.skillsAll:
        result = _skill_match(record, skill)
        checks.append(
            True
            if result == "confirmed"
            else False
            if result == "absent"
            else None
        )
        related |= result == "related"
    if filters.skillsAny:
        results = {_skill_match(record, skill) for skill in filters.skillsAny}
        checks.append(
            True
            if "confirmed" in results
            else False
            if results == {"absent"}
            else None
        )
        related |= "related" in results and "confirmed" not in results
    for skill in filters.skillsExclude:
        result = _skill_match(record, skill)
        checks.append(
            False
            if result == "confirmed"
            else True
            if result == "absent"
            else None
        )
    if False in checks:
        return "ineligible"
    if None not in checks:
        return "confirmed"
    return "related" if related else "needsVerification"


def _money_values(
    records: list[Record], key: str, cutoff: date
) -> list[tuple[Decimal, str] | None]:
    observations = [record.get(key) for record in records]
    values = [
        (Decimal(salary["annualInr"]) / LAKH, salary["payBasis"])
        if salary
        and (
            not salary["effectiveDate"]
            or date.fromisoformat(salary["effectiveDate"]) <= cutoff
        )
        else None
        for salary in observations
    ]
    # Published percentiles describe a single pay basis for each measure.
    return (
        values
        if len({value[1] for value in values if value}) <= 1
        else [None] * len(values)
    )


def _percentile(values: list[Decimal], probability: str) -> float:
    position = Decimal(len(values) - 1) * Decimal(probability)
    lower = int(position)
    fraction = position - lower
    upper = min(lower + 1, len(values) - 1)
    return float(values[lower] + fraction * (values[upper] - values[lower]))


def _percentiles(values: list[Decimal]) -> Record:
    probabilities = {
        "p10": "0.10",
        "p25": "0.25",
        "p50": "0.50",
        "p75": "0.75",
        "p90": "0.90",
    }
    values = sorted(values)
    return {
        label: _percentile(values, probability)
        if len(values) >= MINIMUM_SALARY_SAMPLE
        else None
        for label, probability in probabilities.items()
    }


def _metrics(records: list[Record], cutoff: date) -> Record:
    current = _money_values(records, "currentSalary", cutoff)
    expected = _money_values(records, "expectedSalary", cutoff)
    current_values = [value[0] for value in current if value]
    expected_values = [value[0] for value in expected if value]
    hikes = sorted(
        100 * (planned[0] - present[0]) / present[0]
        for present, planned in zip(current, expected, strict=True)
        if present and planned and present[1] == planned[1]
    )
    return {
        "current": _percentiles(current_values),
        "expected": _percentiles(expected_values),
        "hike": _percentile(hikes, "0.5")
        if len(hikes) >= MINIMUM_SALARY_SAMPLE
        else None,
        "currentN": len(current_values),
        "expectedN": len(expected_values),
        "pairedN": len(hikes),
        "available": None,
    }


def _availability(
    cohort: list[Record], filters: Filters, cutoff: date
) -> Record:
    window = filters.availabilityWindow
    start = _window_start(cutoff, window)
    target = filters.targetDate
    available = verified = stale = 0
    for row in cohort:
        confirmation = _day(row.get("joiningVerifiedAt", row["verifiedAt"]))
        joining = _day(row["joiningDate"])
        if joining is None or confirmation is None or confirmation > cutoff:
            continue
        if confirmation < start:
            stale += 1
            continue
        verified += 1
        if target is not None:
            available += joining <= target
    return {
        "count": available if target is not None and verified else None,
        "verified": verified,
        "stale": stale,
        "unverified": len(cohort) - verified - stale,
        "windowDays": window,
        "targetDate": target.isoformat() if target else None,
        "windowStart": start.isoformat(),
        "cutoff": cutoff.isoformat(),
    }


def _experience_bands(
    filters: Filters,
) -> list[tuple[float, float | None, str]]:
    low = filters.experienceMin or 0
    high = filters.experienceMax
    edges = [
        low,
        *(
            edge
            for edge in (5, 10, 15, 20)
            if edge > low and (high is None or edge < high)
        ),
    ]
    bands = []
    for index, start in enumerate(edges):
        if index < len(edges) - 1:
            end = edges[index + 1]
            label = f"{start:g}–<{end:g} years"
        else:
            end = high
            if end is None:
                label = f"{start:g}+ years"
            elif end == start:
                label = f"{start:g} years"
            else:
                label = f"{start:g}–{end:g} years"
        bands.append((start, end, label))
    return bands


def _experience_band(
    value: float | None, bands: list[tuple[float, float | None, str]]
) -> str:
    if value is None:
        return UNKNOWN
    for index, (start, end, label) in enumerate(bands):
        if value >= start and (
            end is None
            or value < end
            or (index == len(bands) - 1 and value == end)
        ):
            return label
    return UNKNOWN


def _notice_band(value: int | None) -> str:
    if value is None:
        return UNKNOWN
    if value == 0:
        return "Immediate"
    return next(
        (
            label
            for cap, label in (
                (30, "1–30 days"),
                (60, "31–60 days"),
                (90, "61–90 days"),
            )
            if value <= cap
        ),
        "Over 90 days",
    )


_SALARY_BANDS = (
    "Below 10",
    "10–<20",
    "20–<30",
    "30–<50",
    "50 and above",
    UNKNOWN,
)


def _salary_band(value: Decimal | None) -> str:
    if value is None:
        return UNKNOWN
    return next(
        (
            label
            for cap, label in zip((10, 20, 30, 50), _SALARY_BANDS)
            if value < cap
        ),
        "50 and above",
    )


def _share(count: int, total: int) -> float:
    return 100 * count / total if total else 0.0


def _category(name: str, indices: list[int], count: int) -> Record:
    return {
        "name": name,
        "count": len(indices),
        "share": _share(len(indices), count),
    }


def _groups(
    entries: Iterable[Iterable[str | None]],
    ordered: list[str] | tuple[str, ...] = (),
) -> dict[str, list[int]]:
    memberships: dict[str, list[int]] = defaultdict(list)
    labels = {_key(label): label for label in ordered}
    for index, values in enumerate(entries):
        for name in _unique(values) or [UNKNOWN]:
            key = _key(name)
            labels[key] = min(labels.get(key, name), name)
            memberships[key].append(index)
    if not ordered:
        labels = dict(
            sorted(
                labels.items(),
                key=lambda item: (
                    item[1] == UNKNOWN,
                    -len(memberships[item[0]]),
                    item[0],
                ),
            )
        )
    return {name: memberships[key] for key, name in labels.items()}


def _compensation(
    indices: list[int],
    current: list[Decimal | None],
    expected: list[Decimal | None],
) -> Record:
    present = [
        value for index in indices if (value := current[index]) is not None
    ]
    planned = [
        value for index in indices if (value := expected[index]) is not None
    ]
    salary = _percentiles(present)
    return {
        "median": salary["p50"],
        "expectedMedian": _percentiles(planned)["p50"],
        "p10": salary["p10"],
        "p90": salary["p90"],
        "currentN": len(present),
        "expectedN": len(planned),
        "currentSuppressed": 0 < len(present) < MINIMUM_SALARY_SAMPLE,
        "expectedSuppressed": 0 < len(planned) < MINIMUM_SALARY_SAMPLE,
    }


def _suppress_complementary(
    rows: list[Record], count_key: str, value_keys: tuple[str, ...]
) -> None:
    size = MINIMUM_SALARY_SAMPLE
    if sum(0 < row[count_key] < size for row in rows) != 1:
        return
    candidates = [
        row
        for row in rows
        if row[count_key] >= size and row[value_keys[0]] is not None
    ]
    if candidates:
        complementary = min(
            candidates, key=lambda row: (row[count_key], row["name"])
        )
        for key in value_keys:
            complementary[key] = None
        complementary[
            "currentSuppressed"
            if count_key == "currentN"
            else "expectedSuppressed"
        ] = True


def _salary_bands(values: list[Decimal | None]) -> list[Record]:
    groups = _groups(
        ((_salary_band(value),) for value in values), _SALARY_BANDS
    )
    rows = [
        _category(label, indices, len(values))
        for label, indices in groups.items()
    ]
    protected = [
        row
        for row in rows
        if row["name"] != UNKNOWN and 0 < row["count"] < MINIMUM_SALARY_SAMPLE
    ]
    if len(protected) == 1:
        candidates = [
            row
            for row in rows
            if row["name"] != UNKNOWN and row["count"] >= MINIMUM_SALARY_SAMPLE
        ]
        if candidates:
            protected.append(
                min(candidates, key=lambda row: (row["count"], row["name"]))
            )
    for row in protected:
        row.update(count=None, share=None, suppressed=True)
    return rows


def _status(known: int, total: int) -> str:
    return (
        "unavailable"
        if known == 0
        else "partial"
        if known < total
        else "supported"
    )


def _section(
    title: str, description: str, rows: list[Record], known: int, total: int
) -> Record:
    return {
        "title": title,
        "description": description,
        "status": _status(known, total),
        "rows": rows,
    }


def _report_sections(
    cohort: list[Record], filters: Filters, cutoff: date, availability: Record
) -> tuple[dict[str, Record], Record]:
    count = len(cohort)
    current = [
        value[0] if value else None
        for value in _money_values(cohort, "currentSalary", cutoff)
    ]
    expected = [
        value[0] if value else None
        for value in _money_values(cohort, "expectedSalary", cutoff)
    ]
    bands = _experience_bands(filters)
    experience_labels = [
        _experience_band(row["experience"], bands) for row in cohort
    ]
    experience_groups = _groups(
        ((name,) for name in experience_labels),
        [*(item[2] for item in bands), UNKNOWN],
    )
    scalar_fields = {
        "role": (
            "Candidate designation",
            "Candidate's current reported designation.",
        ),
        "city": (
            "Current city",
            "Willing to relocate counts people who report willingness from their current city.",
        ),
        "employer": (
            "Current employer",
            "Reported current employer. Conflicting employment is unknown.",
        ),
        "lastEmployer": ("Last employer", "Reported former employer."),
        "degree": (
            "Highest reported degree",
            "Highest known degree from the available education history.",
        ),
        "source": ("Candidate source", "Origin of the candidate record."),
        "department": (
            "Department",
            "Reported department, gated on approved source coverage.",
        ),
    }
    multi_fields = {
        "preferredCities": (
            "Preferred cities",
            "People who named this city as a preferred destination. Shares use the whole cohort.",
        ),
        "skills": (
            "Skills",
            "Evidence-backed skills from candidate records. Shares use the whole cohort.",
        ),
        "industries": (
            "Industry",
            "Reported industry experience, gated on approved source coverage.",
        ),
    }
    sections = {}
    unknowns = {}
    for field, (title, description) in scalar_fields.items():
        groups = _groups((row[field],) for row in cohort)
        rows = [
            _category(name, indices, count) for name, indices in groups.items()
        ]
        if field in {"role", "city", "employer", "lastEmployer"}:
            for row in rows:
                indices = groups[row["name"]]
                row.update(_compensation(indices, current, expected))
                if field == "city":
                    row["willingToRelocate"] = sum(
                        cohort[index]["relocation"] is True
                        for index in indices
                    )
                    row["relocationUnknown"] = sum(
                        cohort[index]["relocation"] is None
                        for index in indices
                    )
            _suppress_complementary(rows, "currentN", ("median", "p10", "p90"))
            _suppress_complementary(rows, "expectedN", ("expectedMedian",))
        unknowns[field] = len(groups.get(UNKNOWN, []))
        sections[field] = _section(
            title, description, rows, count - unknowns[field], count
        )
    for field, (title, description) in multi_fields.items():
        groups = _groups(row[field] for row in cohort)
        rows = [
            _category(name, indices, count) for name, indices in groups.items()
        ]
        unknowns[field] = len(groups.get(UNKNOWN, []))
        sections[field] = _section(
            title, description, rows, count - unknowns[field], count
        )

    for field, title, labels, ordered, description in (
        (
            "relocation",
            "Relocation willingness",
            [
                "Willing"
                if row["relocation"] is True
                else "Not willing"
                if row["relocation"] is False
                else UNKNOWN
                for row in cohort
            ],
            ["Willing", "Not willing", UNKNOWN],
            "Candidate's recorded willingness to relocate.",
        ),
        (
            "experience",
            "Total experience",
            experience_labels,
            list(experience_groups),
            "Disjoint bands of total years. The selected upper bound is included in the final band.",
        ),
        (
            "notice",
            "Notice period",
            [_notice_band(row["notice"]) for row in cohort],
            [
                "Immediate",
                "1–30 days",
                "31–60 days",
                "61–90 days",
                "Over 90 days",
                UNKNOWN,
            ],
            "Recorded notice in days. One month is 30 days. Joining availability uses separate confirmation.",
        ),
    ):
        groups = _groups(((name,) for name in labels), ordered)
        unknowns[field] = len(groups[UNKNOWN])
        rows = [
            _category(name, indices, count) for name, indices in groups.items()
        ]
        sections[field] = _section(
            title, description, rows, count - unknowns[field], count
        )

    combinations = []
    for requested in filters.skillCombinations:
        skills = _unique(_skill(name) for name in requested)
        indices = [
            index
            for index, row in enumerate(cohort)
            if all(_skill_match(row, name) == "confirmed" for name in skills)
        ]
        unknown = sum(
            bool({"unknown", "related"} & matches) and "absent" not in matches
            for row in cohort
            if (matches := {_skill_match(row, name) for name in skills})
        )
        combinations.append(
            {
                **_category(" + ".join(skills), indices, count),
                "unknown": unknown,
            }
        )
    sections["skillCombinations"] = _section(
        "Selected skill combinations",
        "People with confirmed evidence for every skill in the combination.",
        combinations,
        count - max((row["unknown"] for row in combinations), default=count),
        count,
    )

    for name, title, amounts in (
        ("current", "Current CTC bands", current),
        ("expected", "Expected CTC bands", expected),
    ):
        unknowns[f"{name}Salary"] = amounts.count(None)
        sections[f"{name}SalaryBands"] = _section(
            title,
            "Annual INR lakh. Small band counts and complementary counts may be suppressed.",
            _salary_bands(amounts),
            count - amounts.count(None),
            count,
        )

    rows = [
        {
            **_category(name, indices, count),
            **_compensation(indices, current, expected),
        }
        for name, indices in experience_groups.items()
    ]
    _suppress_complementary(rows, "currentN", ("median", "p10", "p90"))
    _suppress_complementary(rows, "expectedN", ("expectedMedian",))
    sections["compensationByExperience"] = _section(
        "Compensation by experience",
        "Median CTC and current P10–P90 spread by total years of experience.",
        rows,
        sum(
            present is not None or planned is not None
            for present, planned in zip(current, expected, strict=True)
        ),
        count,
    )

    matrix = []
    for city, indices in _groups((row["city"],) for row in cohort).items():
        for experience in experience_groups:
            group = [
                index
                for index in indices
                if experience_labels[index] == experience
            ]
            if group:
                salary = _compensation(group, current, expected)
                matrix.append(
                    {
                        **_category(f"{city} / {experience}", group, count),
                        "city": city,
                        "experience": experience,
                        **{
                            key: salary[key]
                            for key in (
                                "median",
                                "currentN",
                                "currentSuppressed",
                            )
                        },
                    }
                )
    for dimension in ("city", "experience"):
        for label in {row[dimension] for row in matrix}:
            _suppress_complementary(
                [row for row in matrix if row[dimension] == label],
                "currentN",
                ("median",),
            )
    sections["cityExperience"] = _section(
        "City × experience matrix",
        "Median current CTC by current city and total years of experience.",
        matrix,
        count - current.count(None),
        count,
    )
    sections["availability"] = _section(
        "Joining availability",
        f"Candidate confirmations from {availability['windowStart']} through {availability['cutoff']}. "
        f"Requested joining by {availability['targetDate']}.",
        [
            {"name": title, "count": availability[key]}
            for key, title in (
                ("count", "Confirmed by requested date"),
                ("verified", "Recent confirmations"),
                ("stale", "Stale confirmations"),
                ("unverified", "No usable confirmation"),
            )
        ],
        availability["verified"],
        count,
    )
    unknowns["employmentConflict"] = sum(
        row["employmentConflict"] for row in cohort
    )
    unknowns["joiningAvailability"] = (
        availability["unverified"] + availability["stale"]
    )
    return sections, unknowns


def build_report(
    records: Iterable[Mapping[str, Any]],
    filters: Filters,
    as_of: date | datetime | str,
    settings: Settings | None = None,
    *,
    normalized: bool = False,
) -> Record:
    cutoff = _day(as_of)
    if cutoff is None:
        raise ValueError("Report cutoff must be a valid ISO date or timestamp")
    settings = settings or {}
    if filters.industry and settings.get("industry_approved") is not True:
        raise ValueError(
            "Industry is unavailable until source coverage is approved"
        )
    if filters.department and settings.get("department_approved") is not True:
        raise ValueError(
            "Department is unavailable until source coverage is approved"
        )
    rows = [
        dict(row) if normalized else normalize_record(row, settings)
        for row in records
    ]
    people: dict[str, list[Record]] = defaultdict(list)
    unresolved = []
    verified = settings.get("person_id_confirmed") is True
    for row in rows:
        if verified and row["person_id"]:
            people[row["person_id"]].append(row)
        else:
            unresolved.append(row)
    population = [*(_resolve(group) for group in people.values()), *unresolved]
    salaries = _money_values(
        population, f"{filters.salaryBasis}Salary", cutoff
    )
    outcomes = [
        _eligible(row, filters, cutoff, salary)
        for row, salary in zip(population, salaries, strict=True)
    ]
    counts = Counter(outcomes)
    cohort = [
        row
        for row, outcome in zip(population, outcomes, strict=True)
        if outcome == "confirmed"
    ]
    availability = _availability(cohort, filters, cutoff)
    sections, unknowns = _report_sections(
        cohort, filters, cutoff, availability
    )
    metrics = _metrics(cohort, cutoff)
    metrics["available"] = availability["count"]
    observed = [
        value
        for row in rows
        if (value := _day(row.get("observedAt"))) and value <= cutoff
    ]
    return {
        "count": len(cohort),
        "countLabel": "Candidate records"
        if not verified
        else "Candidates and unresolved records"
        if unresolved
        else "Candidates",
        "unit": UNIT,
        "scope": settings.get("scope") or "Aroha internal candidate pool",
        "cutoff": as_of.isoformat()
        if isinstance(as_of, (date, datetime))
        else as_of,
        "observationWindow": {
            "start": settings.get("created_window_start")
            or (min(observed).isoformat() if observed else None),
            "end": as_of
            if settings.get("created_window_start")
            else cutoff.isoformat(),
        },
        "normalizationVersion": NORMALIZATION_VERSION,
        "metricVersion": METRIC_VERSION,
        "metrics": metrics,
        "roles": sections["role"]["rows"],
        "sections": {
            name: section
            for name, section in sections.items()
            if name != "role"
        },
        "availability": availability,
        "eligibility": {
            name: counts[name]
            for name in (
                "confirmed",
                "needsVerification",
                "related",
                "ineligible",
            )
        },
        "coverage": {
            "records": len(rows),
            "resolvedPeople": len(people) if verified else None,
            "ambiguousRecords": len(unresolved),
            "identityVerified": verified,
            "unknowns": unknowns,
        },
    }
