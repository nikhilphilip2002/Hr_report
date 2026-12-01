"""Analyst-facing exports of the frozen aggregate report."""

from __future__ import annotations

import io
import json
import math
import os
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, ValidationError

SUPPRESSED = "Insufficient sample"
PERCENTILES = ("p10", "p25", "p50", "p75", "p90")
FIELD_LABELS = {
    "role": "Designation",
    "ctcMin": "Minimum CTC (annual INR lakh)",
    "ctcMax": "Maximum CTC (annual INR lakh)",
    "verifiedOnly": "Verified only",
    "share": "Share (%)",
    "median": "Median current CTC",
    "expectedMedian": "Median expected CTC",
    "currentN": "Valid current",
    "expectedN": "Valid expected",
    "pairedN": "Valid pairs",
    "salaryBasis": "CTC filter basis",
    "p10": "Current P10",
    "p90": "Current P90",
    "currentP10": "Current P10",
    "currentP90": "Current P90",
    "identityVerified": "Stable person identity verified",
    "available": "Confirmed available",
    "count": "Count",
    "countLabel": "Counting unit",
    "verified": "Confirmed responses",
    "qualificationExclude": "Excluded qualifications",
}
FILTER_FIELDS = {
    "role",
    "city",
    "employer",
    "lastEmployer",
    "source",
    "qualification",
    "relocation",
    "skillsAll",
    "skillsAny",
    "skillsExclude",
    "qualificationAny",
    "qualificationExclude",
    "experienceMin",
    "experienceMax",
    "ctcMin",
    "ctcMax",
    "noticeMin",
    "noticeMax",
    "salaryBasis",
    "availabilityWindow",
    "targetDate",
    "verifiedOnly",
    "skillCombinations",
    "verifiedActivityDays",
    "industry",
    "department",
}
MONEY = {"median", "expectedMedian", "currentP10", "currentP90", "p10", "p90"}
SECTION_GROUPS = {
    "Location and employers": (
        "city",
        "preferredCities",
        "relocation",
        "employer",
        "lastEmployer",
    ),
    "Compensation": (
        "currentSalaryBands",
        "expectedSalaryBands",
        "compensationByExperience",
        "cityExperience",
    ),
    "Qualifications and skills": ("degree", "skills", "skillCombinations"),
    "Experience and availability": ("experience", "notice", "availability"),
}
DEFINITIONS = (
    (
        "Scope",
        "Internal supply from the saved Aroha pool. Counts follow the report's recorded identity basis.",
    ),
    (
        "Eligibility",
        "The headline counts confirmed matches. Missing mandatory evidence is shown separately.",
    ),
    (
        "Distribution shares",
        "The denominator is the entire matched cohort, including unknowns. Multi-valued shares may sum to more than 100%.",
    ),
    (
        "Salary observations",
        "Positive, comparable annual CTC in INR lakh. One lakh equals 100,000 INR.",
    ),
    (
        "Percentiles",
        "Linear interpolation at (n − 1) × p in sorted observations. P50 is the median.",
    ),
    (
        "Expected hike",
        "Median of individual 100 × (expected − current) / current across comparable salary pairs.",
    ),
    (
        "Salary suppression",
        "Salary cells require at least 10 valid observations. Hike requires at least 10 comparable pairs.",
    ),
    (
        "Salary spread",
        "P10 to P90 describes the middle 80% of valid salary observations.",
    ),
    (
        "Availability",
        "Recent candidate confirmation of joining by the selected date. Notice is reported separately.",
    ),
)


@dataclass
class Table:
    title: str
    headers: list[str]
    rows: list[list[Any]]
    description: str = ""
    status: str = ""


def _label(key: str) -> str:
    return FIELD_LABELS.get(
        key, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).capitalize()
    )


def _value(item: Any) -> Any:
    if item is None:
        return "Unknown"
    if isinstance(item, bool):
        return "Yes" if item else "No"
    if isinstance(item, list):
        return ", ".join(str(_value(v)) for v in item)
    return item


def _filter_rows(report: dict) -> list[list[Any]]:
    return [
        [_label(k), _value(v)]
        for k, v in report["filters"].items()
        if k in FILTER_FIELDS and v is not None and v != []
    ]


def _metrics_table(report: dict) -> Table:
    metrics = report["metrics"]
    rows = []
    for key in ("current", "expected"):
        sample = metrics[f"{key}N"]
        values = [
            (metrics[key].get(p) if sample >= 10 else None)
            for p in PERCENTILES
        ]
        rows.append(
            [
                key.title(),
                sample,
                *[SUPPRESSED if v is None else v for v in values],
            ]
        )
    return Table(
        "CTC percentiles",
        ["Annual INR lakh", "Valid n", *(p.upper() for p in PERCENTILES)],
        rows,
        "Comparable annual salaries. Cells require at least 10 valid observations.",
    )


def _section_table(key: str, section: dict) -> Table:
    rows = section["rows"]
    default = ["city", "experience"] if key == "cityExperience" else ["name"]
    options = [
        "count",
        "share",
        "median",
        "expectedMedian",
        "currentN",
        "expectedN",
        "p10",
        "p90",
        "currentP10",
        "currentP90",
        "willingToRelocate",
        "relocationUnknown",
        "unknown",
    ]
    columns = default + [
        field for field in options if any(field in row for row in rows)
    ]

    def field(row: dict, col: str) -> Any:
        if col in MONEY:
            sample_key = "expectedN" if col == "expectedMedian" else "currentN"
            if row.get(sample_key, 0) < 10 or row.get(col) is None:
                return SUPPRESSED
        if row.get("suppressed") and row.get(col) is None:
            return SUPPRESSED
        return _value(row.get(col))

    return Table(
        section["title"],
        [_label(c) for c in columns],
        [[field(row, c) for c in columns] for row in rows],
        section.get("description", ""),
        section.get("status", ""),
    )


def _report_tables(report: dict) -> dict[str, Table]:
    snap = report["snapshot"]
    coverage = report.get("coverage", {})
    metrics = report["metrics"]
    scope = report.get("scope") or snap.get("scope") or "Aroha internal pool"
    table = Table(
        "Report overview",
        ["Measure", "Saved value"],
        [
            ["Report ID", report["id"]],
            ["Snapshot ID", snap["id"]],
            ["Pool", "Aroha internal pool"],
            ["Scope", scope],
            ["Source", snap["source"]],
            ["Snapshot refreshed", snap["refreshedAt"]],
            ["Report saved", report["createdAt"]],
            ["Reconciliation", snap.get("reconciliation", "Unknown")],
            [
                "Observation period start",
                (report.get("observationWindow") or {}).get("start")
                or "Unknown",
            ],
            [
                "Observation cutoff",
                report.get("cutoff") or snap["refreshedAt"],
            ],
            ["Snapshot records", snap["records"]],
            ["Confirmed matches", report["count"]],
            ["Counting unit", report.get("countLabel", "Candidate records")],
            ["Salary unit", report["unit"]],
            [
                "Median expected hike (%)",
                metrics["hike"]
                if metrics["pairedN"] >= 10 and metrics["hike"] is not None
                else SUPPRESSED,
            ],
            ["Valid comparable salary pairs", metrics["pairedN"]],
            ["Executive summary", report.get("summary", "")],
        ],
    )
    tables = {
        "overview": table,
        "roles": _section_table(
            "roles",
            {
                "title": "Designation breakdown",
                "rows": report["roles"],
                "description": "Counts by reported designation. Current and expected medians are in annual INR lakh.",
            },
        ),
        "percentiles": _metrics_table(report),
        "filters": Table(
            "Saved criteria",
            ["Filter", "Selected value"],
            _filter_rows(report) or [["Designation", "All roles"]],
        ),
    }
    for key, section in report["sections"].items():
        tables[key] = _section_table(key, section)
    rows = []
    for group, data, keys in (
        (
            "Identity",
            coverage,
            (
                "records",
                "resolvedPeople",
                "ambiguousRecords",
                "identityVerified",
            ),
        ),
        (
            "Eligibility",
            report.get("eligibility", {}),
            ("confirmed", "needsVerification", "related", "ineligible"),
        ),
        (
            "Availability",
            report.get("availability", {}),
            (
                "count",
                "verified",
                "stale",
                "unverified",
                "windowDays",
                "targetDate",
                "windowStart",
                "cutoff",
            ),
        ),
    ):
        rows += [
            [group, _label(k), _value(data[k])] for k in keys if k in data
        ]
    rows += [
        ["Unknown values", _label(k), v]
        for k, v in coverage.get("unknowns", {}).items()
    ]
    tables["coverage"] = Table(
        "Coverage and eligibility", ["Area", "Measure", "Value"], rows
    )
    tables["definitions"] = Table(
        "Metric definitions",
        ["Measure", "Definition"],
        [list(r) for r in DEFINITIONS],
    )
    return tables


def export_xlsx(report: dict) -> bytes:
    """Write literal text and typed numbers. No candidate rows or active formulas."""
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "Aroha Talent Intelligence"
    for table in _report_tables(report).values():
        title = re.sub(r"[\\/*?:\[\]]", " ", table.title)[:31]
        sheet = book.create_sheet(title)
        sheet.sheet_view.showGridLines = False
        sheet.append([table.title])
        sheet.append(
            [
                f"Aroha internal pool  |  {report['snapshot']['source']}  |  Refreshed {report['snapshot']['refreshedAt']}"
            ]
        )
        sheet.append([table.description or table.title, table.status])
        sheet.append(table.headers)
        for row in table.rows:
            sheet.append(row)
        sheet.freeze_panes = "B5"
        sheet.auto_filter.ref = (
            f"A4:{get_column_letter(len(table.headers))}{sheet.max_row}"
        )
        for index in range(1, len(table.headers) + 1):
            values = [row[index - 1] for row in table.rows]
            width = max(
                [
                    len(table.headers[index - 1]),
                    *(len(str(v)) for v in values),
                ],
                default=20,
            )
            sheet.column_dimensions[get_column_letter(index)].width = max(
                16, min(85, width + 3)
            )
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = _safe_text(cell.value)
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if cell.row in (1, 4):
                    cell.fill = PatternFill("solid", fgColor="183C3A")
                    cell.font = Font(color="FFFFFF", bold=True)
                elif cell.row > 4 and cell.row % 2:
                    cell.fill = PatternFill("solid", fgColor="EFF5F2")
                if isinstance(cell.value, float):
                    cell.number_format = "0.##"
        sheet.print_title_rows = "1:4"
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


class PDFUnavailable(RuntimeError):
    """The configured Playwright renderer could not produce a PDF."""


def _html(value: Any) -> str:
    if isinstance(value, float):
        value = f"{value:,.2f}".rstrip("0").rstrip(".")
    return escape(_safe_text(str(value)))


def _table_html(table: Table) -> str:
    heads = "".join(f'<th scope="col">{_html(h)}</th>' for h in table.headers)
    rows = "".join(
        "<tr>" + "".join(f"<td>{_html(value)}</td>" for value in row) + "</tr>"
        for row in table.rows
    )
    if not rows:
        rows = (
            f'<tr><td colspan="{len(table.headers)}">No observations</td></tr>'
        )
    status = (
        f'<span class="status">{_html(table.status)}</span>'
        if table.status
        else ""
    )
    return (
        f"<section><h3>{_html(table.title)} {status}</h3><p>{_html(table.description)}</p>"
        f"<table><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table></section>"
    )


def _percentile_chart(table: Table) -> str:
    """Plot only published percentile cells, on one labeled linear scale."""
    series = [
        (row[0], row[2:])
        for row in table.rows
        if all(isinstance(x, (int, float)) for x in row[2:])
    ]
    if not series:
        return ""
    top = max(max(points) for _, points in series) or 1
    parts = [
        "<figure><h3>Salary percentile curve</h3>",
        '<svg viewBox="0 0 590 160" role="img" aria-label="Current and expected CTC by percentile">',
    ]
    for ratio in [0, 0.5, 1]:
        y = 128 - 100 * ratio
        parts.append(
            f'<path stroke="#cfdbd7" d="M52 {y}h502"/><text x="44" y="{y + 3}" text-anchor="end">{_html(top * ratio)}</text>'
        )
    for i, p in enumerate(PERCENTILES):
        x = 60 + 120 * i
        parts.append(
            f'<text x="{x}" y="149" text-anchor="middle">{p.upper()}</text>'
        )
    for label, points in series:
        color = "#126454" if label == "Current" else "#be6538"
        coords = [
            (60 + 120 * i, 128 - 100 * v / top) for i, v in enumerate(points)
        ]
        coords_str = " ".join(f"{x},{y}" for x, y in coords)
        parts.append(
            f'<polyline points="{coords_str}" fill="none" stroke="{color}" stroke-width="3"/>'
        )
        parts.extend(
            f'<circle cx="{x}" cy="{y}" r="4" fill="{color}"/>'
            for x, y in coords
        )
    legend = " · ".join(
        f'<b style="color:{("#126454" if s == "Current" else "#be6538")}">{s} CTC</b>'
        for s, _ in series
    )
    return (
        "".join(parts)
        + f"</svg><figcaption>{legend} · Annual INR lakh</figcaption></figure>"
    )


def _salary_spread(report: dict) -> str:
    """Current CTC interval chart using each band's saved P10, P50 and P90."""
    section = report.get("sections", {}).get("compensationByExperience", {})
    intervals = []
    for row in section.get("rows", []):
        low = row.get("p10", row.get("currentP10"))
        high = row.get("p90", row.get("currentP90"))
        mid = row.get("median")
        if row.get("currentN", 0) >= 10 and all(
            isinstance(v, (int, float)) for v in (low, mid, high)
        ):
            intervals.append((row["name"], low, mid, high))
    if not intervals:
        return ""
    top = max(last for _, _, _, last in intervals) or 1
    bars = []
    for band, low, mid, high in intervals:
        bars.append(
            f'<div class="band"><span>{_html(band)}</span><div class="track">'
            f'<i style="left:{100 * low / top}%;width:{100 * (high - low) / top}%"></i>'
            f'<b style="left:{100 * mid / top}%"></b></div>'
            f"<span>{_html(low)} – {_html(high)}</span></div>"
        )
    return (
        "<figure><h3>Current salary spread by experience</h3>"
        "<p>Line shows P10–P90. The dot marks the median. Annual INR lakh.</p>"
        + "".join(bars)
        + "</figure>"
    )


def _bars(rows: list[dict], title: str) -> str:
    selected = sorted(
        (r for r in rows if r.get("count", 0) > 0), key=lambda r: -r["count"]
    )[:6]
    if not selected:
        return ""
    max_count = selected[0]["count"]
    bars = [
        f'<div class="bar"><span>{_html(r["name"])}</span><div><i style="width:{100 * r["count"] / max_count}%"></i></div><b>{_html(r["count"])}</b></div>'
        for r in selected
    ]
    return f"<figure><h3>{_html(title)}</h3>" + "".join(bars) + "</figure>"


def _heatmap(section: dict) -> str:
    """Pivot the saved city/experience rows without recomputing salary statistics."""
    rows = section.get("rows", [])
    if not rows:
        return _table_html(_section_table("cityExperience", section))
    cells = {(r["city"], r["experience"]): r for r in rows}
    bands = list(dict.fromkeys(r["experience"] for r in rows))
    cities = list(dict.fromkeys(r["city"] for r in rows))
    peak = (
        max(
            (r["median"] for r in rows if r.get("median") is not None),
            default=1,
        )
        or 1
    )
    headers = "".join("<th>" + _html(band) + "</th>" for band in bands)
    body = []
    for city in cities:
        values = []
        for band in bands:
            cell = cells.get((city, band))
            if cell is None:
                values.append("<td>—</td>")
                continue
            salary = cell.get("median")
            published = salary is not None and cell["currentN"] >= 10
            shade = 96 - int(42 * salary / peak) if published else 98
            label = "₹" + _html(salary) + "L" if published else SUPPRESSED
            values.append(
                f'<td style="background:hsl(155,28%,{shade}%)">{label}<br><small>n = {_html(cell["currentN"])}</small></td>'
            )
        body.append(
            "<tr><th>" + _html(city) + "</th>" + "".join(values) + "</tr>"
        )
    return (
        "<section><h3>City × experience</h3><p>Median annual current CTC in ₹ lakh. "
        "Each cell includes the valid salary count.</p><table><thead><tr><th>City</th>"
        + headers
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></section>"
    )


def _render_pdf(report: dict) -> tuple[str, str]:
    tables = _report_tables(report)
    snap = report["snapshot"]
    scope = report.get("scope") or snap.get("scope", "Aroha internal pool")
    title = report["filters"].get("role") or "All roles"
    groups = {
        name: [k for k in keys if k in tables]
        for name, keys in SECTION_GROUPS.items()
    }
    groups = {
        name: keys
        for name, keys in groups.items()
        if keys or name == "Compensation"
    }
    listed = {k for keys in SECTION_GROUPS.values() for k in keys}
    other = [k for k in report["sections"] if k not in listed]
    if other:
        groups["Additional disclosures"] = other
    contents = [
        "Overview and designations",
        *groups,
        "Evidence and definitions",
    ]
    chips = _filter_rows(report)
    cover = (
        f'<div class="cover"><div class="brand">AROHA <span>/ TALENT INTELLIGENCE</span></div>'
        f"<h1>Talent supply<br>report</h1><h2>{_html(title)}</h2><p>{_html(scope)} · Aroha internal pool</p>"
        f'<div class="facts"><b>Snapshot refreshed</b><span>{_html(snap["refreshedAt"])}</span>'
        f"<b>Observation cutoff</b><span>{_html(report.get('cutoff') or snap['refreshedAt'])}</span>"
        f"<b>Source</b><span>{_html(snap['source'])}</span>"
        f"<b>Report</b><span>{_html(report['id'])}</span></div></div>"
    )
    cover += _table_html(
        Table(
            "Cohort filters",
            ["Criterion", "Value"],
            chips or [["Designation", "All roles"]],
        )
    )
    cover += (
        "<h3>Contents</h3><ol>"
        + "".join(f"<li>{_html(c)}</li>" for c in contents)
        + "</ol>"
    )

    def chapter(name: str) -> str:
        return f'<h2 class="chapter">{_html(name)}</h2>'

    overview = chapter(contents[0])
    overview += f'<div class="headline"><strong>{_html(report["count"])}</strong><span>{_html(report.get("countLabel", "Candidate records"))} matching the saved criteria</span></div>'
    overview += f'<p class="summary">{_html(report.get("summary", ""))}</p>'
    overview += _bars(
        report["roles"], "Leading designations by profile count"
    ) + _table_html(tables["roles"])
    if "cityExperience" in tables:
        overview += _heatmap(report["sections"]["cityExperience"])
    body = [cover, overview]
    for name, keys in groups.items():
        body.append(chapter(name))
        if name == "Compensation":
            body.extend(
                [
                    _percentile_chart(tables["percentiles"]),
                    _table_html(tables["percentiles"]),
                    _salary_spread(report),
                ]
            )
        for key in keys:
            if key in ("city", "skills"):
                body.append(
                    _bars(report["sections"][key]["rows"], tables[key].title)
                )
            body.append(
                _heatmap(report["sections"][key])
                if key == "cityExperience"
                else _table_html(tables[key])
            )
    body.append(chapter(contents[-1]))
    body.extend(
        _table_html(tables[k]) for k in ("overview", "coverage", "definitions")
    )
    style = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    html = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Aroha Talent Intelligence</title><style>'
        + style
        + "</style><body>"
        + "".join(body)
        + "</body></html>"
    )
    footer = (
        '<div style="font:8px sans-serif;color:#425550;width:100%;margin:0 15mm;display:flex;justify-content:space-between">'
        f"<span>AROHA · INTERNAL POOL · {_html(snap['refreshedAt'])}</span>"
        '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
    )
    return html, footer


def export_pdf(report: dict) -> bytes:
    import subprocess

    html, footer = _render_pdf(report)
    try:
        proc = subprocess.run(
            ["node", str(Path(__file__).with_name("print-report.cjs"))],
            input=json.dumps({"html": html, "footer": footer}).encode(),
            capture_output=True,
            timeout=60,
            check=True,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise PDFUnavailable(
            "PDF rendering is unavailable. Check the backend Chromium installation."
        ) from exc
    if not proc.stdout.startswith(b"%PDF-"):
        raise PDFUnavailable("Chromium returned an invalid PDF.")
    return proc.stdout


def _summary_facts(report: dict) -> dict:
    """Copy published numbers explicitly. No source strings, labels, notes, or IDs."""
    metrics = report["metrics"]
    facts: dict[str, Any] = {
        "matched": report["count"],
        "identityVerified": bool(
            report.get("coverage", {}).get("identityVerified")
        ),
        "salaryUnit": "annual INR lakh",
        "currentValid": metrics["currentN"],
        "expectedValid": metrics["expectedN"],
        "pairedValid": metrics["pairedN"],
    }
    for field in ("current", "expected"):
        if (
            metrics[f"{field}N"] >= 10
            and metrics[field].get("p50") is not None
        ):
            facts[f"{field}Median"] = metrics[field]["p50"]
    if metrics["pairedN"] >= 10 and metrics["hike"] is not None:
        facts["medianHikePercent"] = metrics["hike"]
    for field in ("needsVerification", "related"):
        if field in report.get("eligibility", {}):
            facts[field] = report["eligibility"][field]
    return facts


def _template_summary(facts: dict) -> str:
    count = facts["matched"]
    unit = "candidate" if facts["identityVerified"] else "candidate record"
    summary = [
        f"Aroha’s internal pool has {count:,} matching {unit}{'' if count == 1 else 's'}."
    ]
    for field in ("current", "expected"):
        median = facts.get(f"{field}Median")
        sample = facts[f"{field}Valid"]
        if median is not None:
            summary.append(
                f"Median {field} CTC is {median:,.2f} lakh INR per year across {sample:,} valid observations."
            )
        else:
            summary.append(
                f"{field.title()} CTC has {sample:,} valid observations (insufficient sample)."
            )
    return " ".join(summary)


class _DraftSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(min_length=1, max_length=1600)


def _model_json(instruction: str, context: dict) -> Any:
    base = os.environ.get("LLM_BASE_URL", "").rstrip("/")
    model = os.environ.get("LLM_MODEL")
    if not base:
        return None
    url = (
        base
        if base.endswith("/chat/completions")
        else f"{base}/chat/completions"
    )
    key = os.environ.get("LLM_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        if not model:
            catalog = httpx.get(
                url.removesuffix("/chat/completions") + "/models",
                headers=headers,
                timeout=5,
                follow_redirects=False,
            )
            catalog.raise_for_status()
            entries = catalog.json()["data"]
            if not isinstance(entries, list) or len(entries) != 1:
                return None
            model = entries[0]["id"]
            if not isinstance(model, str) or not model.strip():
                return None
        response = httpx.post(
            url,
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": instruction},
                    {
                        "role": "user",
                        "content": json.dumps(context, allow_nan=False),
                    },
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0,
            },
            headers=headers,
            timeout=12,
            follow_redirects=False,
        )
        response.raise_for_status()
        result = response.json()["choices"][0]["message"]["content"]
        return (
            json.loads(result)
            if isinstance(result, str) and len(result) <= 16000
            else None
        )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return None


_CONTACT = re.compile(
    r"(?:[\w.%+~-]+@[\w.-]+\.[a-z]{2,}|(?<![\w-])(?:\+\d{1,3}[ .-]?)?"
    r"(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w-])|(?<![\w-])\+?\d{10,15}(?![\w-])"
    r"|(?<![\w-])(?:\+\d{1,3}[- .]?)?\d{5}[- .]\d{5}(?![\w-])|https?://\S+)",
    flags=re.IGNORECASE,
)


def _safe_text(value: str) -> str:
    return _CONTACT.sub("[redacted]", value)


def make_summary(report: dict) -> str:
    facts = _summary_facts(report)
    result = _model_json(
        "Draft a short, editable executive summary of Aroha’s internal talent supply. "
        "Use only the supplied aggregate facts. If identityVerified is false, use candidate records. "
        "Use present salary figures with their annual INR lakh unit and valid counts. "
        "Omitted salary and hike values have insufficient sample. Preserve the supplied numbers. "
        "Return a JSON object with one string field named summary.",
        facts,
    )
    if isinstance(result, dict):
        try:
            summary = _DraftSummary.model_validate(result, strict=True).summary
            nums = re.findall(r"-?\d+(?:\.\d+)?", summary.replace(",", ""))
            allowed = {
                float(v) for v in facts.values() if type(v) in (int, float)
            }
            if all(float(n) in allowed for n in nums) and not _CONTACT.search(
                summary
            ):
                return summary
        except (ValidationError, ValueError):
            pass
    return _template_summary(facts)


# Only this vocabulary, date/quantity tokens and locally assigned option IDs may
# leave the backend. In particular, raw query text and snapshot labels stay local.
_QUERY_WORDS = {
    "show",
    "find",
    "get",
    "list",
    "with",
    "in",
    "for",
    "from",
    "to",
    "and",
    "or",
    "any",
    "all",
    "exclude",
    "excluding",
    "except",
    "only",
    "at",
    "least",
    "most",
    "less",
    "more",
    "than",
    "over",
    "under",
    "above",
    "below",
    "minimum",
    "maximum",
    "min",
    "max",
    "between",
    "exact",
    "exactly",
    "yes",
    "no",
    "not",
    "without",
    "include",
    "including",
    "immediate",
    "days",
    "day",
    "month",
    "months",
    "year",
    "years",
    "experience",
    "experienced",
    "total",
    "notice",
    "current",
    "expected",
    "salary",
    "ctc",
    "lakh",
    "lakhs",
    "lpa",
    "verified",
    "activity",
    "within",
    "last",
    "recent",
    "relocation",
    "relocate",
    "willing",
    "unwilling",
    "located",
    "designation",
    "role",
    "city",
    "skills",
    "skill",
    "employer",
    "company",
    "source",
    "qualification",
    "degree",
    "annual",
    "available",
    "availability",
    "by",
    "joining",
    "before",
    "after",
    "target",
    "required",
    "must",
    "have",
    "having",
}
_OPTION_FIELDS = {
    "roles": ("role",),
    "cities": ("city",),
    "employers": ("employer", "lastEmployer"),
    "lastEmployers": ("lastEmployer",),
    "sources": ("source",),
    "qualifications": ("qualification", "qualificationExclude"),
    "skills": ("skillsAll", "skillsAny", "skillsExclude"),
}
_NUMERIC_FIELDS = {
    "experienceMin",
    "experienceMax",
    "ctcMin",
    "ctcMax",
    "noticeMin",
    "noticeMax",
    "availabilityWindow",
    "verifiedActivityDays",
}
_DRAFT_FAIL = {"available": False, "filters": {}}


def _scoped_words(query: str, choices: dict) -> tuple[list[str], dict]:
    clean = _CONTACT.sub(" ", query[:2000]).casefold()
    # Match longer labels first so "project manager" remains a single option.
    candidates = sorted(
        (
            (word, fields)
            for group, fields in _OPTION_FIELDS.items()
            for word in choices.get(group, [])
            if isinstance(word, str)
            and word.strip()
            and not _CONTACT.search(word)
        ),
        key=lambda pair: -len(pair[0]),
    )
    options: dict[str, tuple[str, set[str]]] = {}
    mapped: dict[str, str] = {}
    for label, fields in candidates:
        folded = label.casefold().strip()
        if folded in mapped:
            options[mapped[folded]][1].update(fields)
            continue
        pattern = rf"(?<!\w){re.escape(folded)}(?!\w)"
        if not re.search(pattern, clean):
            continue
        slot = f"option{len(options) + 1}"
        clean = re.sub(pattern, f" {slot} ", clean)
        options[slot] = label, set(fields)
        mapped[folded] = slot
    tokens = re.findall(
        r"option\d+|\d{4}-\d{2}-\d{2}|[a-z]+|\d+(?:\.\d+)?|[<>≤≥–-]", clean
    )
    words = [
        word
        for word in tokens
        if word in _QUERY_WORDS
        or word in options
        or re.fullmatch(
            r"\d{4}-\d{2}-\d{2}|\d{1,4}(?:\.\d{1,2})?|[<>≤≥–-]", word
        )
    ]
    return words, options


def parse_query(
    query: str, roles: list[str], *, facets: dict | None = None
) -> dict:
    """Return validated, unapplied criteria. The analyst confirms in the UI."""
    from backend.analytics import Filters

    words, options = _scoped_words(query, {**(facets or {}), "roles": roles})
    if not words:
        return _DRAFT_FAIL.copy()
    keys = _NUMERIC_FIELDS | {
        "targetDate",
        "relocation",
        "salaryBasis",
        "verifiedOnly",
    }
    keys.update(field for _, fields in options.values() for field in fields)
    result = _model_json(
        "Translate the supplied filter request tokens into a JSON object containing only explicit "
        "cohort criteria. The request preserves order. Option IDs identify allowed values and "
        "list their permitted fields. Use IDs verbatim. Return skillsAll, skillsAny, skillsExclude "
        "and qualificationExclude as arrays. Numeric bounds are inclusive, experience is in years, "
        "notice in days, and salary in annual INR lakh. salaryBasis is current or expected. "
        "Use ISO dates and JSON booleans. Omit unspecified fields. Return {} when uncertain. "
        "A draft is always reviewed by an analyst before execution.",
        {
            "request": words,
            "fields": sorted(keys),
            "options": {
                slot: sorted(fields) for slot, (_, fields) in options.items()
            },
        },
    )
    if (
        not isinstance(result, dict)
        or not result
        or not set(result).issubset(keys)
    ):
        return _DRAFT_FAIL.copy()
    try:
        quantities = {
            float(w) for w in words if re.fullmatch(r"\d+(?:\.\d+)?", w)
        }
        draft = {}
        for field, value in result.items():
            if field in _NUMERIC_FIELDS:
                if (
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or value not in quantities
                ):
                    return _DRAFT_FAIL.copy()
            elif field == "targetDate":
                if not isinstance(value, str) or value not in words:
                    return _DRAFT_FAIL.copy()
            elif field not in {"relocation", "verifiedOnly", "salaryBasis"}:
                values = value if isinstance(value, list) else [value]
                if not values or any(
                    not isinstance(v, str)
                    or v not in options
                    or field not in options[v][1]
                    for v in values
                ):
                    return _DRAFT_FAIL.copy()
                expanded = [options[v][0] for v in values]
                value = expanded if isinstance(value, list) else expanded[0]
            draft[field] = value
        validated = Filters.model_validate_json(
            json.dumps(draft, allow_nan=False), strict=True
        )
        return {
            "available": True,
            "filters": validated.model_dump(mode="json", exclude_unset=True),
        }
    except (ValidationError, TypeError, ValueError, OverflowError):
        return _DRAFT_FAIL.copy()
