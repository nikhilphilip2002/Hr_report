"""Print layout for a saved report.

The layout follows a talent-insights brochure: a cover, a contents page, a
dashboard-style summary, then one chapter per distribution with a coloured
header band, KPI cards, charts and paginated tables. Every number comes from
the frozen report; salary figures are shown only where the saved sample meets
the publication threshold. Charts are static SVG because the printer runs with
JavaScript disabled.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TypeIs

from backend.outputs import DEFINITIONS, Table, _html, _report_tables

UNKNOWN = "Unknown"
MIN_N = 10
DASH = "—"

BLUE = "#2B54D6"
CORAL = "#F0603C"
TEAL = "#2FBFA5"
AMBER = "#F5B83D"
GREEN = "#2E9E54"
ORANGE = "#F59E0B"
INK = "#141A33"
MUTED = "#6B7280"
GRID = "#E3E7EE"
PALETTE = (
    CORAL,
    TEAL,
    BLUE,
    AMBER,
    "#8B6CF0",
    GREEN,
    "#38A3E8",
    "#E8579B",
    "#9AA3B2",
)
CHIPS = ("#FCE1D8", "#FDEBC4", "#DCE8FB", "#CDEFE6", "#E9E2FB")
BAND = {
    "pink": "#FDECEC",
    "blue": "#E3EEFD",
    "yellow": "#FEF3DB",
    "mint": "#DFF5EE",
    "lilac": "#EEE9FB",
    "grey": "#EEF1F5",
}

# Vertical budget in millimetres. A4 is 297 mm; the printer keeps 12 mm for the footer.
OPENER_CAP = 196
CONTINUED_CAP = 244
ROW_H = 8.0
TABLE_HEAD_H = 9.0
TABLE_TITLE_H = 8.0
TABLE_NOTE_H = 6.0
GAP = 6.0

# Extra table column: header, cell renderer, relative width.
_Extra = tuple[str, Callable[[dict], str], int]


# ---------------------------------------------------------------- values


def _num(value: Any) -> TypeIs[float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _published(row: dict, key: str) -> float | None:
    """A salary value from a saved row, or None when its sample is too small."""
    sample = "expectedN" if key.startswith("expected") else "currentN"
    value = row.get(key)
    if not _num(value) or (row.get(sample) or 0) < MIN_N:
        return None
    if row.get("suppressed"):
        return None
    return float(value)


def _metric(report: dict, field_: str, point: str) -> float | None:
    metrics = report.get("metrics", {})
    value = (metrics.get(field_) or {}).get(point)
    if (metrics.get(f"{field_}N") or 0) < MIN_N or not _num(value):
        return None
    return float(value)


def _hike(report: dict) -> float | None:
    metrics = report.get("metrics", {})
    value = metrics.get("hike")
    return (
        float(value)
        if (metrics.get("pairedN") or 0) >= MIN_N and _num(value)
        else None
    )


def _money(value: float | None) -> str:
    return DASH if value is None else f"₹{value:,.1f}L"


def _count(value: Any) -> str:
    return f"{int(value):,}" if _num(value) else DASH


def _compact(value: float) -> str:
    if value >= 100_000:
        return f"{value / 1000:,.0f}K"
    if value >= 10_000:
        return f"{value / 1000:.1f}K".replace(".0K", "K")
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def _paren_share(row: dict) -> str:
    text = _share(row.get("share"))
    return f"({text})" if text else ""


def _share(value: Any) -> str:
    if not _num(value):
        return ""
    if value >= 10:
        return f"{value:.0f}%"
    if value < 0.1 and value > 0:
        return "<0.1%"
    return f"{value:.1f}%"


def _date(value: Any) -> str:
    if not value:
        return DASH
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    return f"{moment.day} {moment:%b %Y}"


def _band_label(name: Any) -> str:
    return str(name).replace("–<", "–").replace(" years", " yrs")


def _lakh_band(name: Any) -> str:
    text = str(name)
    if match := re.fullmatch(r"(\d+(?:\.\d+)?)–<(\d+(?:\.\d+)?)", text):
        return f"₹{match[1]}–{match[2]}L"
    if match := re.fullmatch(r"Below (\d+(?:\.\d+)?)", text):
        return f"Below ₹{match[1]}L"
    if match := re.fullmatch(r"(\d+(?:\.\d+)?) and above", text):
        return f"₹{match[1]}L and above"
    return text


def _known(rows: list[dict]) -> list[dict]:
    return [
        r
        for r in rows
        if r.get("name") != UNKNOWN and _num(r.get("count")) and r["count"] > 0
    ]


def _top(rows: list[dict], limit: int) -> list[dict]:
    return sorted(_known(rows), key=lambda r: (-r["count"], str(r["name"])))[
        :limit
    ]


def _clip(text: str, size: int) -> str:
    text = str(text)
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def _section(report: dict, key: str) -> dict:
    return report.get("sections", {}).get(key) or {}


def _rows(report: dict, key: str) -> list[dict]:
    return list(_section(report, key).get("rows") or [])


def _supported(report: dict, key: str) -> bool:
    section = _section(report, key)
    return (
        bool(section)
        and section.get("status") != "unavailable"
        and bool(_known(section.get("rows") or []))
    )


def _experience_rows(report: dict) -> list[dict]:
    return [
        r
        for r in _rows(report, "compensationByExperience")
        if r.get("name") != UNKNOWN
    ]


# ---------------------------------------------------------------- svg charts


def _scale(peak: float) -> tuple[float, int]:
    """A rounded axis top and the number of gridline steps (at most six)."""
    if peak <= 0:
        return 1.0, 4
    magnitude = 10 ** math.floor(math.log10(peak / 6))
    for multiple in (1, 10, 100):
        for factor in (1, 2, 2.5, 5):
            step = factor * magnitude * multiple
            steps = math.ceil(peak / step - 1e-9)
            if steps <= 6:
                return step * steps, max(steps, 1)
    return peak, 5


def _lakh_tick(value: float) -> str:
    return f"{value:.1f}L" if value < 100 else f"{value:.0f}L"


def _count_tick(value: float) -> str:
    return _compact(value)


@dataclass
class _Axes:
    width: int
    height: int
    left: int
    top: int
    right: int
    bottom: int
    top_value: float
    steps: int = 5
    xs: list[float] = field(default_factory=list)

    @property
    def base(self) -> float:
        return self.height - self.bottom

    def y(self, value: float) -> float:
        span = self.height - self.top - self.bottom
        return self.base - span * value / self.top_value


def _axes(
    categories: list[str],
    peak: float,
    tick: Callable[[float], str],
    y_title: str,
    x_title: str = "",
    *,
    width: int = 640,
    height: int = 270,
    rotate: bool = False,
) -> tuple[_Axes, list[str]]:
    bottom = 92 if rotate else (46 if x_title else 30)
    top_value, steps = _scale(peak)
    ax = _Axes(width, height, 70, 14, 16, bottom, top_value, steps)
    plot = width - ax.left - ax.right
    ax.xs = [
        ax.left + plot * (i + 0.5) / len(categories)
        for i in range(len(categories))
    ]
    parts = []
    for i in range(steps + 1):
        value = top_value * i / steps
        y = ax.y(value)
        dash = "" if i == 0 else ' stroke-dasharray="4 4"'
        parts.append(
            f'<line x1="{ax.left}" x2="{width - ax.right}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"{dash}/>'
            f'<text x="{ax.left - 10}" y="{y + 4:.1f}" text-anchor="end" class="tick">{_html(tick(value))}</text>'
        )
    for x, label in zip(ax.xs, categories, strict=True):
        if rotate:
            y = ax.base + 14
            parts.append(
                f'<text x="{x:.1f}" y="{y}" text-anchor="end" class="tick" '
                f'transform="rotate(-38 {x:.1f} {y})">{_html(_clip(label, 24))}</text>'
            )
        else:
            parts.append(
                f'<text x="{x:.1f}" y="{ax.base + 18}" text-anchor="middle" class="tick">{_html(label)}</text>'
            )
    middle = (ax.top + ax.base) / 2
    parts.append(
        f'<text x="16" y="{middle:.1f}" text-anchor="middle" class="axis" transform="rotate(-90 16 {middle:.1f})">{_html(y_title)}</text>'
    )
    if x_title and not rotate:
        centre = ax.left + plot / 2
        parts.append(
            f'<text x="{centre:.1f}" y="{height - 6}" text-anchor="middle" class="axis">{_html(x_title)}</text>'
        )
    return ax, parts


def _svg(ax: _Axes, parts: list[str], label: str) -> str:
    return (
        f'<svg class="chart" viewBox="0 0 {ax.width} {ax.height}" role="img" aria-label="{_html(label)}">'
        + "".join(parts)
        + "</svg>"
    )


def _legend(items: list[tuple[str, str]]) -> str:
    return (
        '<div class="legend">'
        + "".join(
            f'<span><i style="background:{c}"></i>{_html(n)}</span>'
            for n, c in items
        )
        + "</div>"
    )


def _empty(message: str) -> str:
    return f'<div class="empty">{_html(message)}</div>'


NO_SALARY = (
    "Not enough salary data to chart. Salary figures need at least 10 valid "
    "observations for each point."
)


def _trend_chart(
    categories: list[str],
    series: list[tuple[str, str, list[float | None]]],
    *,
    height: int = 270,
) -> str:
    keep = [
        i
        for i in range(len(categories))
        if any(vals[i] is not None for _, _, vals in series)
    ]
    categories = [categories[i] for i in keep]
    series = [
        (name, color, [vals[i] for i in keep]) for name, color, vals in series
    ]
    values = [v for _, _, vals in series for v in vals if v is not None]
    if not values or not categories:
        return _empty(NO_SALARY)
    ax, parts = _axes(
        categories,
        max(values) * 1.08,
        _lakh_tick,
        "CTC (in lakhs)",
        "Years of experience",
        height=height,
    )
    for _name, color, vals in reversed(series):
        points = [
            (x, ax.y(v))
            for x, v in zip(ax.xs, vals, strict=True)
            if v is not None
        ]
        if len(points) > 1:
            area = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
            parts.append(
                f'<polygon points="{points[0][0]:.1f},{ax.base:.1f} {area} {points[-1][0]:.1f},{ax.base:.1f}" '
                f'fill="{color}" fill-opacity=".16"/>'
                f'<polyline points="{area}" fill="none" stroke="{color}" stroke-width="3" stroke-linejoin="round"/>'
            )
        parts.extend(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="{color}" stroke="#fff" stroke-width="2"/>'
            for x, y in points
        )
    return _svg(ax, parts, "Median CTC by experience") + _legend(
        [(n, c) for n, c, _ in series]
    )


def _range_chart(rows: list[dict]) -> str:
    points = []
    for row in rows:
        low, mid, high = (_published(row, k) for k in ("p10", "median", "p90"))
        if low is not None and mid is not None and high is not None:
            points.append((_band_label(row["name"]), low, mid, high))
    if not points:
        return _empty(NO_SALARY)
    ax, parts = _axes(
        [p[0] for p in points],
        max(p[3] for p in points) * 1.08,
        _lakh_tick,
        "CTC (in lakhs)",
        "Years of experience",
    )
    medians = []
    for x, (_, low, mid, high) in zip(ax.xs, points, strict=True):
        parts.append(
            f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{ax.y(low):.1f}" y2="{ax.y(high):.1f}" '
            f'stroke="{CORAL}" stroke-width="11" stroke-linecap="round" stroke-opacity=".9"/>'
        )
        medians.append((x, ax.y(mid)))
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y in medians)
    parts.append(
        f'<polyline points="{path}" fill="none" stroke="{BLUE}" stroke-width="2.5"/>'
    )
    parts.extend(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{BLUE}" stroke="#fff" stroke-width="2"/>'
        for x, y in medians
    )
    return _svg(
        ax, parts, "Median and P10 to P90 current CTC by experience"
    ) + _legend([("Median CTC", BLUE), ("P10 – P90 range", CORAL)])


def _curve_chart(report: dict) -> str:
    labels = ("10%", "25%", "50%", "75%", "90%")
    values = [
        _metric(report, "current", p)
        for p in ("p10", "p25", "p50", "p75", "p90")
    ]
    if any(v is None for v in values):
        return _empty(NO_SALARY)
    vals = [float(v) for v in values if v is not None]
    ax, parts = _axes(
        list(labels),
        max(vals) * 1.12,
        _lakh_tick,
        "Current CTC (in lakhs)",
        "Percentile",
        height=290,
    )
    pts = [(x, ax.y(v)) for x, v in zip(ax.xs, vals, strict=True)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    parts.append(
        f'<polygon points="{pts[0][0]:.1f},{ax.base:.1f} {line} {pts[-1][0]:.1f},{ax.base:.1f}" fill="#BFE8CB" fill-opacity=".75"/>'
        f'<polyline points="{line}" fill="none" stroke="{GREEN}" stroke-width="2.5" stroke-dasharray="7 5"/>'
    )
    mx, my = pts[2]
    parts.append(
        f'<line x1="{ax.left}" x2="{mx:.1f}" y1="{my:.1f}" y2="{my:.1f}" stroke="{ORANGE}" stroke-width="1.6"/>'
        f'<line x1="{mx:.1f}" x2="{mx:.1f}" y1="{my:.1f}" y2="{ax.base:.1f}" stroke="{ORANGE}" stroke-width="1.6"/>'
    )
    for i, (x, y) in enumerate(pts):
        color = ORANGE if i == 2 else GREEN
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{8 if i == 2 else 6}" fill="{color}" stroke="#fff" stroke-width="2"/>'
        )
    tag = f"₹{vals[2]:,.1f} Lakhs"
    tag_w = 12 + 7.4 * len(tag)
    parts.append(
        f'<rect x="{mx - tag_w / 2:.1f}" y="{my - 44:.1f}" width="{tag_w:.1f}" height="26" rx="6" fill="#fff" stroke="{GRID}"/>'
        f'<text x="{mx:.1f}" y="{my - 26:.1f}" text-anchor="middle" class="tag">{_html(tag)}</text>'
    )
    return _svg(ax, parts, "Current CTC percentile curve") + _legend(
        [("Median CTC", ORANGE), ("Percentile curve", GREEN)]
    )


def _column_chart(
    categories: list[str],
    series: list[tuple[str, str, list[float | None]]],
    *,
    tick: Callable[[float], str],
    y_title: str,
    value_labels: bool = False,
    height: int = 300,
    rotate: bool = True,
) -> str:
    values = [v for _, _, vals in series for v in vals if v is not None]
    if not values or not categories:
        return _empty(NO_SALARY)
    ax, parts = _axes(
        categories,
        max(values) * 1.08,
        tick,
        y_title,
        rotate=rotate,
        height=height,
    )
    slot = (ax.width - ax.left - ax.right) / len(categories)
    bar = min(30.0, slot * 0.62 / len(series))
    for index, (_name, color, vals) in enumerate(series):
        offset = (index - (len(series) - 1) / 2) * (bar + 3)
        for x, value in zip(ax.xs, vals, strict=True):
            if value is None:
                continue
            top = ax.y(value)
            left = x + offset - bar / 2
            radius = min(4.0, bar / 2)
            parts.append(
                f'<rect x="{left:.1f}" y="{top:.1f}" width="{bar:.1f}" height="{max(ax.base - top, 0.5):.1f}" '
                f'rx="{radius:.1f}" fill="{color}"/>'
            )
            if value_labels:
                parts.append(
                    f'<text x="{x + offset:.1f}" y="{top - 5:.1f}" text-anchor="middle" class="val">{_html(tick(value))}</text>'
                )
    return _svg(ax, parts, y_title) + _legend([(n, c) for n, c, _ in series])


def _donut(rows: list[dict], *, unknown_label: str = "Not mentioned") -> str:
    items = [r for r in rows if _num(r.get("count")) and r["count"] > 0]
    total = sum(r["count"] for r in items)
    if not total:
        return _empty("No observations.")
    radius = 50
    circumference = 2 * math.pi * radius
    offset = 0.0
    arcs = []
    legend = []
    for i, row in enumerate(items):
        color = (
            "#C9CFD9" if row["name"] == UNKNOWN else PALETTE[i % len(PALETTE)]
        )
        length = circumference * row["count"] / total
        gap = 2.5 if len(items) > 1 else 0
        arcs.append(
            f'<circle cx="70" cy="70" r="{radius}" fill="none" stroke="{color}" stroke-width="16" '
            f'stroke-dasharray="{max(length - gap, 0.1):.2f} {circumference:.2f}" stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 70 70)"/>'
        )
        offset += length
        name = unknown_label if row["name"] == UNKNOWN else row["name"]
        legend.append(
            f'<li><i style="background:{color}"></i><span>{_html(name)}</span>'
            f"<b>{_html(_compact(row['count']))}</b><em>{_html(_paren_share(row))}</em></li>"
        )
    return (
        '<div class="donut"><svg viewBox="0 0 140 140">'
        + "".join(arcs)
        + "</svg>"
        f"<ul>{''.join(legend)}</ul></div>"
    )


def _hbars(
    rows: list[dict],
    limit: int = 5,
    color: str = BLUE,
    keep_order: bool = False,
) -> str:
    chosen = _known(rows)[:limit] if keep_order else _top(rows, limit)
    if not chosen:
        return _empty("No observations.")
    peak = max(r["count"] for r in chosen)
    return "".join(
        f'<div class="hbar"><span class="name">{_html(_clip(r["name"], 34))}</span>'
        f'<div class="track"><i style="width:{100 * r["count"] / peak:.1f}%;background:{color}"></i></div>'
        f"<b>{_html(_compact(r['count']))}</b><em>{_html(_paren_share(r))}</em></div>"
        for r in chosen
    )


def _triple_bars(
    rows: list[dict], limit: int = 3, keep_order: bool = False
) -> str:
    """Count, median CTC and median expected CTC per row; plain count bars when no salary is published."""
    chosen = _known(rows)[:limit] if keep_order else _top(rows, limit)
    if not chosen:
        return _empty("No observations.")
    money = [
        v
        for r in chosen
        for v in (_published(r, "median"), _published(r, "expectedMedian"))
        if v is not None
    ]
    if not money:
        return (
            _hbars(rows, 5, keep_order=keep_order)
            + '<p class="note">No salary figure meets the 10-observation threshold.</p>'
        )
    peak = max(r["count"] for r in chosen)
    top_money = max(money, default=1) or 1
    out = [
        _legend(
            [
                ("Candidates", BLUE),
                ("Median CTC", TEAL),
                ("Median expected CTC", AMBER),
            ]
        )
    ]
    for r in chosen:
        cur, exp = _published(r, "median"), _published(r, "expectedMedian")
        bars = [
            (
                BLUE,
                100 * r["count"] / peak,
                f"{_compact(r['count'])} {_paren_share(r)}".strip(),
            ),
            (
                TEAL,
                100 * cur / top_money if cur is not None else 0,
                _money(cur),
            ),
            (
                AMBER,
                100 * exp / top_money if exp is not None else 0,
                _money(exp),
            ),
        ]
        out.append(
            f'<div class="tri"><div class="name">{_html(_clip(r["name"], 46))}</div>'
            + "".join(
                f'<div class="line"><div class="track"><i style="width:{max(w, 0.8):.1f}%;background:{c}"></i></div>'
                f"<b>{_html(label)}</b></div>"
                for c, w, label in bars
            )
            + "</div>"
        )
    return "".join(out)


def _list_card(rows: list[dict], header: str, limit: int = 7) -> str:
    chosen = _top(rows, limit)
    if not chosen:
        return _empty("No observations.")
    body = "".join(
        f'<tr><td>{_html(_clip(r["name"], 40))}</td><td class="num">{_html(_compact(r["count"]))} '
        f'<span class="muted">{_html(_paren_share(r))}</span></td></tr>'
        for r in chosen
    )
    return (
        f'<table class="mini"><thead><tr><th>{_html(header)}</th><th class="num">Candidates</th></tr></thead>'
        f"<tbody>{body}</tbody></table>"
    )


def _treemap(rows: list[dict], limit: int = 5) -> str:
    chosen = _top(rows, limit)
    if not chosen:
        return _empty("No observations.")
    split = 2 if len(chosen) > 3 else 1
    columns = [chosen[:split], chosen[split:]] if len(chosen) > 1 else [chosen]
    fills = ("#F9D9D9", "#DCE8FB", "#D6F2EA", "#FDEBC4", "#E6DEFB")
    inks = ("#C2413A", "#2348B8", "#1E8C78", "#A9700C", "#6B4FD0")
    total = sum(r["count"] for r in chosen)
    index = 0
    html = ['<div class="treemap">']
    for column in columns:
        weight = sum(r["count"] for r in column)
        html.append(f'<div class="tcol" style="flex:{weight / total:.4f}">')
        for r in column:
            html.append(
                f'<div class="tcell" style="flex:{r["count"] / weight:.4f};background:{fills[index % 5]}">'
                f'<b style="color:{inks[index % 5]}">{_html(_clip(r["name"], 40))}</b>'
                f"<span>{_html(_count(r['count']))} · {_html(_share(r.get('share')))}</span></div>"
            )
            index += 1
        html.append("</div>")
    html.append("</div>")
    return "".join(html)


def _chips(rows: list[dict], limit: int = 16) -> str:
    chosen = _top(rows, limit)
    if not chosen:
        return _empty("No observations.")
    return (
        '<div class="chips">'
        + "".join(
            f'<span style="background:{CHIPS[i % len(CHIPS)]}">{_html(_clip(r["name"], 28))} '
            f"<em>{_html(_compact(r['count']))}</em></span>"
            for i, r in enumerate(chosen)
        )
        + "</div>"
    )


def _matrix(report: dict, cities: int = 7) -> str:
    rows = [
        r
        for r in _rows(report, "cityExperience")
        if r.get("city") not in (None, UNKNOWN)
        and r.get("experience") not in (None, UNKNOWN)
    ]
    if not rows:
        return _empty("No city and experience observations.")
    order = [r["name"] for r in _top(_rows(report, "city"), cities)]
    totals: dict[str, int] = {}
    for r in rows:
        totals[r["city"]] = totals.get(r["city"], 0) + int(r.get("count") or 0)
    names = [c for c in order if c in totals] or sorted(
        totals, key=lambda c: -totals[c]
    )[:cities]
    bands = list(dict.fromkeys(r["experience"] for r in rows))
    cells = {(r["city"], r["experience"]): r for r in rows}
    peak = max(
        (v for r in rows if (v := _published(r, "median")) is not None),
        default=0,
    )
    head = "".join(f"<th>{_html(_band_label(b))}</th>" for b in bands)
    body = []
    for city in names:
        tds = []
        for band in bands:
            cell = cells.get((city, band))
            if cell is None:
                tds.append('<td class="none"></td>')
                continue
            value = _published(cell, "median")
            alpha = (
                0.06 + 0.5 * value / peak
                if value is not None and peak
                else 0.0
            )
            tds.append(
                f'<td style="background:rgba(43,84,214,{alpha:.3f})"><b>{_html(_money(value))}</b>'
                f"<small>{_html(_count(cell.get('count')))}</small></td>"
            )
        body.append(
            f"<tr><th>{_html(_clip(city, 18))}</th>{''.join(tds)}</tr>"
        )
    return (
        f'<table class="matrix"><thead><tr><th></th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'
        '<p class="note">Median current CTC in each cell; the small figure is the candidate count. '
        f"{DASH} marks cells with fewer than 10 valid salaries.</p>"
    )


# ---------------------------------------------------------------- cards and tiles


ICONS = {
    "people": '<circle cx="9" cy="8" r="3.2"/><circle cx="16" cy="9" r="2.6"/><path d="M3.5 19c.6-3.4 3-5.2 5.5-5.2s4.9 1.8 5.5 5.2zM14.5 14.2c2.6-.6 5 1 5.8 4.8h-4.6"/>',
    "rupee": '<path d="M7 5h10M7 9h10M10.5 5c3.6 0 3.6 8 0 8H8l7 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    "target": '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="3.2"/>',
    "trend": '<path d="M4 17l5-5 4 3 7-8M15 7h5v5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
}


def _tile(label: str, value: str, color: str, icon: str, sub: str = "") -> str:
    return (
        f'<div class="tile" style="background:{color}"><div class="tl">'
        f'<svg viewBox="0 0 24 24" fill="currentColor">{ICONS[icon]}</svg>{_html(label)}</div>'
        f'<div class="tv">{_html(value)}</div>{f"<small>{_html(sub)}</small>" if sub else ""}</div>'
    )


def _stat(label: str, value: str, sub: str = "") -> str:
    return (
        f'<div class="stat"><span>{_html(label)}</span><b>{_html(value)}</b>'
        f"{f'<em>{_html(sub)}</em>' if sub else ''}</div>"
    )


def _stats(items: list[str]) -> str:
    return '<div class="stats">' + "".join(items) + "</div>"


def _card(title: str, body: str, cls: str = "") -> str:
    return f'<div class="card {cls}"><h4>{_html(title)}</h4>{body}</div>'


def _figure(title: str, body: str) -> str:
    return f'<div class="figure"><h3>{_html(title)}</h3>{body}</div>'


# ---------------------------------------------------------------- page furniture


BRAND = (
    '<span class="brand"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="#2B54D6"/>'
    '<rect x="6" y="12" width="3" height="6" rx="1" fill="#fff"/><rect x="10.5" y="9" width="3" height="9" rx="1" fill="#fff"/>'
    '<rect x="15" y="6" width="3" height="12" rx="1" fill="#9FE3D4"/></svg>aroha'
    "<small>talent intelligence</small></span>"
)


def _prism(
    cx: float, cy: float, a: float, h: float, colors: tuple[str, str, str]
) -> str:
    b = a / 2
    top = f"{cx},{cy - h - b} {cx + a},{cy - h} {cx},{cy - h + b} {cx - a},{cy - h}"
    left = f"{cx - a},{cy - h} {cx},{cy - h + b} {cx},{cy + b} {cx - a},{cy}"
    right = f"{cx},{cy - h + b} {cx + a},{cy - h} {cx + a},{cy} {cx},{cy + b}"
    return (
        f'<polygon points="{left}" fill="{colors[1]}"/><polygon points="{right}" fill="{colors[2]}"/>'
        f'<polygon points="{top}" fill="{colors[0]}"/>'
    )


def _motif(kind: str) -> str:
    """Small original header illustrations, drawn from simple shapes."""
    if kind == "pins":
        dots = "".join(
            f'<circle cx="{x}" cy="{y}" r="2" fill="#9DB7EE"/>'
            for y in range(30, 150, 9)
            for x in range(60, 200, 9)
            if (x - 130) ** 2 / 4900 + (y - 90) ** 2 / 3600 < 1
        )
        pins = "".join(
            f'<g transform="translate({x} {y})"><path d="M0 0c-9-12-14-19-14-27a14 14 0 0 1 28 0c0 8-5 15-14 27z" fill="{c}"/>'
            f'<circle cy="-27" r="5.5" fill="#fff"/></g>'
            for x, y, c in (
                (92, 92, CORAL),
                (150, 62, BLUE),
                (172, 128, TEAL),
                (118, 140, AMBER),
            )
        )
        return dots + pins
    if kind == "buildings":
        shapes = []
        for x, w, h, c in (
            (40, 34, 80, "#6D8BEA"),
            (78, 40, 116, BLUE),
            (122, 30, 70, "#8B6CF0"),
            (156, 44, 98, "#38A3E8"),
        ):
            shapes.append(
                f'<rect x="{x}" y="{150 - h}" width="{w}" height="{h}" rx="3" fill="{c}"/>'
            )
            for wy in range(150 - h + 10, 142, 13):
                for wx in range(x + 6, x + w - 6, 10):
                    shapes.append(
                        f'<rect x="{wx}" y="{wy}" width="5" height="6" rx="1" fill="#fff" fill-opacity=".75"/>'
                    )
        shapes.append(
            f'<circle cx="70" cy="40" r="15" fill="#fff"/><text x="70" y="45" text-anchor="middle" font-size="12" font-weight="700" fill="{CORAL}">%</text>'
        )
        shapes.append(
            f'<circle cx="182" cy="34" r="13" fill="#fff"/><text x="182" y="39" text-anchor="middle" font-size="11" font-weight="700" fill="{TEAL}">₹</text>'
        )
        return "".join(shapes)
    if kind == "coins":
        bars = "".join(
            f'<rect x="{30 + i * 32}" y="{150 - h}" width="22" height="{h}" rx="4" fill="{c}"/>'
            for i, (h, c) in enumerate(
                (
                    (40, "#F8B4A6"),
                    (62, "#F59B85"),
                    (78, CORAL),
                    (102, "#E2492A"),
                    (124, "#C7381C"),
                )
            )
        )
        coins = "".join(
            f'<ellipse cx="{x}" cy="{y}" rx="16" ry="6" fill="{AMBER}"/><rect x="{x - 16}" y="{y - 8}" width="32" height="8" fill="{AMBER}"/>'
            f'<ellipse cx="{x}" cy="{y - 8}" rx="16" ry="6" fill="#FCD580"/>'
            for x, y in ((190, 148), (190, 138), (190, 128))
        )
        return (
            bars
            + coins
            + f'<polyline points="20,110 60,96 92,82 124,58 160,30" fill="none" stroke="{BLUE}" stroke-width="3"/>'
        )
    if kind == "people":
        return (
            '<rect x="70" y="30" width="96" height="66" rx="6" fill="#1F2A55"/><rect x="76" y="36" width="84" height="54" rx="3" fill="#3A4C93"/>'
            + "".join(
                f'<rect x="{84 + i * 13}" y="{78 - h}" width="8" height="{h}" rx="2" fill="#9FE3D4"/>'
                for i, h in enumerate((12, 22, 16, 30, 26, 36))
            )
            + '<rect x="110" y="96" width="16" height="14" fill="#1F2A55"/><rect x="92" y="110" width="52" height="5" rx="2" fill="#1F2A55"/>'
            + f'<circle cx="40" cy="70" r="11" fill="#F2C3A0"/><path d="M22 150c0-30 8-50 18-50s18 20 18 50z" fill="{CORAL}"/>'
            + f'<circle cx="196" cy="74" r="11" fill="#C98E6B"/><path d="M178 150c0-30 8-48 18-48s18 18 18 48z" fill="{TEAL}"/>'
        )
    if kind == "chips":
        pills = (
            (30, 40, 70, CORAL),
            (106, 40, 86, BLUE),
            (52, 72, 92, TEAL),
            (150, 72, 56, AMBER),
            (24, 104, 60, "#8B6CF0"),
            (90, 104, 100, "#38A3E8"),
            (70, 136, 74, GREEN),
        )
        return "".join(
            f'<rect x="{x}" y="{y - 12}" width="{w}" height="22" rx="11" fill="{c}" fill-opacity=".85"/>'
            f'<rect x="{x + 10}" y="{y - 3}" width="{w - 30}" height="4" rx="2" fill="#fff" fill-opacity=".85"/>'
            for x, y, w, c in pills
        )
    if kind == "clock":
        ticks = "".join(
            f'<line x1="{150 + 34 * math.cos(a):.1f}" y1="{86 + 34 * math.sin(a):.1f}" x2="{150 + 40 * math.cos(a):.1f}" y2="{86 + 40 * math.sin(a):.1f}" stroke="#1F2A55" stroke-width="3"/>'
            for a in (i * math.pi / 6 for i in range(12))
        )
        days = "".join(
            f'<rect x="{30 + (i % 4) * 18}" y="{70 + (i // 4) * 16}" width="12" height="10" rx="2" fill="{CORAL if i == 6 else "#C9D6F5"}"/>'
            for i in range(12)
        )
        return (
            '<rect x="20" y="40" width="86" height="96" rx="8" fill="#fff"/><rect x="20" y="40" width="86" height="20" rx="8" fill="#2B54D6"/>'
            + days
            + '<circle cx="150" cy="86" r="48" fill="#fff"/>'
            + ticks
            + f'<line x1="150" y1="86" x2="150" y2="58" stroke="{CORAL}" stroke-width="4" stroke-linecap="round"/>'
            + '<line x1="150" y1="86" x2="172" y2="98" stroke="#1F2A55" stroke-width="4" stroke-linecap="round"/>'
        )
    if kind == "books":
        books = "".join(
            f'<rect x="{x}" y="{y}" width="{w}" height="16" rx="3" fill="{c}"/><rect x="{x + 6}" y="{y + 6}" width="{w - 24}" height="3" rx="1.5" fill="#fff" fill-opacity=".8"/>'
            for x, y, w, c in (
                (40, 134, 120, BLUE),
                (52, 116, 104, CORAL),
                (34, 98, 116, TEAL),
                (58, 80, 96, AMBER),
            )
        )
        cap = (
            '<polygon points="110,20 170,42 110,64 50,42" fill="#1F2A55"/>'
            '<path d="M76 52v16c0 8 68 8 68 0V52l-34 12z" fill="#2E3B6E"/>'
            f'<line x1="166" y1="44" x2="166" y2="70" stroke="{AMBER}" stroke-width="3"/><circle cx="166" cy="72" r="4" fill="{AMBER}"/>'
        )
        return books + cap
    if kind == "ledger":
        lines = "".join(
            f'<rect x="62" y="{56 + i * 16}" width="{90 - (i % 2) * 26}" height="6" rx="3" fill="#C4CBD8"/>'
            for i in range(5)
        )
        return (
            '<rect x="44" y="30" width="126" height="128" rx="8" fill="#fff"/>'
            + lines
            + f'<circle cx="172" cy="128" r="22" fill="{TEAL}"/><path d="M162 128l7 7 13-14" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    # default: isometric columns
    blocks = "".join(
        _prism(x, y, 14, h, ("#BFF3F0", "#56C9D6", "#2E9FB8"))
        for x, y, h in (
            (70, 120, 40),
            (100, 135, 70),
            (130, 120, 55),
            (160, 135, 92),
        )
    )
    return (
        blocks
        + f'<polyline points="56,52 96,40 126,52 170,20" fill="none" stroke="{BLUE}" stroke-width="3"/>'
    )


def _band_title(title: str) -> str:
    words = title.split(" ")
    if len(words) < 2:
        return _html(title)
    return _html(" ".join(words[:-1])) + "<br>" + _html(words[-1])


def _band(
    title: str, color: str, motif: str, kind: str, lede: str = ""
) -> str:
    if kind == "slim":
        return (
            f'<header class="band slim" style="background:{color}">{BRAND}<span class="sep"></span>'
            f'<span class="crumb">{_html(title)}</span></header>'
        )
    art = (
        f'<svg class="motif" viewBox="0 0 230 160">{_motif(motif)}</svg>'
        if motif
        else ""
    )
    return (
        f'<header class="band {kind}" style="background:{color}">{BRAND}<h1>{_band_title(title)}</h1>'
        f"{f'<p class=lede>{_html(lede)}</p>' if lede else ''}{art}</header>"
    )


def _page(band: str, inner: str, cls: str = "") -> str:
    return f'<section class="page {cls}">{band}<div class="inner">{inner}</div></section>'


# ---------------------------------------------------------------- pagination


@dataclass
class _Block:
    html: str = ""
    height: float = 0.0
    table: _Grid | None = None


@dataclass
class _Grid:
    title: str
    headers: list[str]
    rows: list[list[str]]
    widths: list[int]
    numeric: set[int] = field(default_factory=set)
    note: str = ""
    heights: list[float] | None = None
    wrap: bool = False

    def row_height(self, index: int) -> float:
        return self.heights[index] if self.heights else ROW_H

    def render(self, start: int, end: int, continued: bool) -> str:
        cols = "".join(f'<col style="width:{w}%">' for w in self.widths)
        head = "".join(
            f'<th class="{"num" if i in self.numeric else ""}">{h}</th>'
            for i, h in enumerate(self.headers)
        )
        body = "".join(
            "<tr>"
            + "".join(
                f'<td class="{"num" if i in self.numeric else ""}">{cell}</td>'
                for i, cell in enumerate(row)
            )
            + "</tr>"
            for row in self.rows[start:end]
        )
        if not self.rows:
            body = f'<tr><td colspan="{len(self.headers)}" class="muted">No observations</td></tr>'
        title = _html(self.title) + (
            ' <span class="cont">continued</span>' if continued else ""
        )
        note = (
            f'<p class="note">{_html(self.note)}</p>'
            if self.note and end >= len(self.rows)
            else ""
        )
        return (
            f'<div class="block"><h3>{title}</h3><table class="data{" wrap" if self.wrap else ""}">'
            f"<colgroup>{cols}</colgroup><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{note}</div>"
        )


def _paginate(
    title: str,
    color: str,
    motif: str,
    blocks: list[_Block],
    lede: str = "",
    opener: bool = True,
) -> list[str]:
    pages: list[str] = []
    current: list[str] = []
    used = 0.0
    first = opener
    cap = OPENER_CAP if first else CONTINUED_CAP

    def flush() -> None:
        nonlocal current, used, first, cap
        kind = "open" if first else "slim"
        pages.append(
            _page(
                _band(title, color, motif, kind, lede if first else ""),
                "".join(current),
            )
        )
        current, used, first, cap = [], 0.0, False, CONTINUED_CAP

    for block in blocks:
        if block.table is None:
            if current and used + block.height > cap:
                flush()
            current.append(block.html)
            used += block.height + GAP
            continue
        grid = block.table
        start = 0
        while True:
            fixed = TABLE_TITLE_H + TABLE_HEAD_H + TABLE_NOTE_H
            room = cap - used - fixed
            end = start
            while end < len(grid.rows) and room - grid.row_height(end) >= 0:
                room -= grid.row_height(end)
                end += 1
            remaining = len(grid.rows) - start
            if current and end - start < min(3, remaining):
                flush()
                continue
            end = max(end, start + 1) if grid.rows else 0
            current.append(grid.render(start, end, start > 0))
            used += (
                fixed
                + sum(grid.row_height(i) for i in range(start, end))
                + GAP
            )
            start = end
            if start >= len(grid.rows):
                break
            flush()
    if current or not pages:
        flush()
    return pages


def _html_block(html: str, height: float) -> _Block:
    return _Block(html=f'<div class="block">{html}</div>', height=height)


def _dimension_grid(
    title: str,
    rows: list[dict],
    label: str,
    *,
    note: str = "",
    salaries: bool = True,
    extra: list[_Extra] | None = None,
    keep_order: bool = False,
) -> _Grid:
    ordered = (
        list(rows)
        if keep_order
        else sorted(
            rows,
            key=lambda r: (
                r.get("name") == UNKNOWN,
                -(r.get("count") or 0),
                str(r.get("name")),
            ),
        )
    )
    headers = [_html(label), "Total candidates"]
    widths = [40, 18]
    numeric = {1}
    columns: list[Callable[[dict], str]] = [
        lambda r: _html(r.get("name")),
        lambda r: (
            f'{_html(_count(r.get("count")))} <span class="muted">{_html(_paren_share(r))}</span>'
            if _num(r.get("count"))
            else DASH
        ),
    ]
    has_salary = salaries and any(
        k in r for r in rows for k in ("median", "expectedMedian")
    )
    if has_salary:
        headers += ["Median CTC", "Median expected CTC"]
        widths += [14, 16]
        numeric |= {2, 3}
        columns += [
            lambda r: _html(_money(_published(r, "median"))),
            lambda r: _html(_money(_published(r, "expectedMedian"))),
        ]
    for header, fn, width in extra or []:
        numeric.add(len(headers))
        headers.append(_html(header))
        widths.append(width)
        columns.append(fn)
    total = sum(widths)
    widths = [round(100 * w / total) for w in widths]
    if has_salary:
        suffix = f"{DASH} means fewer than 10 valid salary observations. CTC in annual INR lakh."
        note = f"{note} {suffix}".strip()
    return _Grid(
        title,
        headers,
        [[fn(r) for fn in columns] for r in ordered],
        widths,
        numeric,
        note,
    )


def _text_grid(table: Table, widths: list[int]) -> _Grid:
    """Plain appendix tables whose cells wrap; heights are estimated from text length."""
    usable = 182  # mm of printable width
    heights = []
    for row in table.rows:
        lines = 1
        for value, width in zip(row, widths, strict=False):
            per_line = max(8, usable * width / 100 * 1.95)
            lines = max(lines, math.ceil(len(str(value)) / per_line))
        heights.append(4.0 * lines + 4.0)
    return _Grid(
        table.title,
        [_html(h) for h in table.headers],
        [[_html(v) for v in row] for row in table.rows],
        widths,
        note=table.description,
        heights=heights,
        wrap=True,
    )


# ---------------------------------------------------------------- report pages


def _criteria(report: dict) -> list[tuple[str, str]]:
    filters = dict(report.get("filters") or {})
    out = [("Designation", filters.pop("role", None) or "All designations")]
    low, high = (
        filters.pop("experienceMin", None),
        filters.pop("experienceMax", None),
    )
    if low is not None or high is not None:
        out.append(
            (
                "Experience",
                f"{low if low is not None else 0}–{high if high is not None else '+'} yrs",
            )
        )
    if filters.get("city"):
        out.append(("Location", str(filters.pop("city"))))
    skills = [
        *(filters.pop("skillsAll", None) or []),
        *(filters.pop("skillsAny", None) or []),
    ]
    if skills:
        out.append(("Skills", ", ".join(map(str, skills))))
    defaults = {
        "salaryBasis": "current",
        "availabilityWindow": 30,
        "verifiedOnly": False,
    }
    rest = []
    for key, value in filters.items():
        if value in (None, [], "") or defaults.get(key) == value:
            continue
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).capitalize()
        if isinstance(value, list):
            value = ", ".join(
                " + ".join(v) if isinstance(v, list) else str(v) for v in value
            )
        elif isinstance(value, bool):
            value = "Yes" if value else "No"
        rest.append(f"{label}: {value}")
    out.append(
        ("Filters", "; ".join(rest) if rest else "None beyond the designation")
    )
    snap = report.get("snapshot") or {}
    out.append(
        (
            "Source",
            f"{snap.get('source', '')} · {report.get('scope') or snap.get('scope') or 'Aroha internal pool'}",
        )
    )
    return out


def _cover(report: dict) -> str:
    window = report.get("observationWindow") or {}
    snap = report.get("snapshot") or {}
    end = window.get("end") or report.get("cutoff") or snap.get("refreshedAt")
    start = window.get("start")
    period = (
        f"Insights from {_date(start)} to {_date(end)} are based on the criteria below"
        if start
        else f"Insights as of {_date(end)} are based on the criteria below"
    )
    gradient = (
        '<defs><linearGradient id="cg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0B1B6E"/>'
        '<stop offset="1" stop-color="#2B54D6"/></linearGradient></defs>'
    )
    lines = "".join(
        f'<line x1="{x}" y1="0" x2="{x - 520}" y2="640" stroke="#fff" stroke-opacity=".06" stroke-width="2"/>'
        for x in range(500, 1400, 70)
    )
    columns = "".join(
        _prism(x, y, 30, h, ("#D9FBF8", "#5ED3DE", "#2C9DBA"))
        for x, y, h in (
            (372, 430, 70),
            (492, 430, 100),
            (612, 430, 140),
            (432, 460, 130),
            (552, 460, 180),
        )
    )
    art = (
        f'<svg class="cover-art" viewBox="0 0 800 620" preserveAspectRatio="xMidYMid slice">{gradient}'
        '<polygon points="0,380 640,0 800,0 800,560" fill="url(#cg)"/>'
        + lines
        + '<polygon points="230,450 490,320 760,450 500,580" fill="#fff"/>'
        '<polygon points="230,450 500,580 500,592 230,462" fill="#E4E8F4"/><polygon points="500,580 760,450 760,462 500,592" fill="#CDD5EA"/>'
        + columns
        + f'<polyline points="330,300 410,262 470,282 540,214 640,176" fill="none" stroke="{AMBER}" stroke-width="5" stroke-linejoin="round"/>'
        + "".join(
            f'<circle cx="{x}" cy="{y}" r="9" fill="#fff" stroke="{AMBER}" stroke-width="4"/>'
            for x, y in (
                (330, 300),
                (410, 262),
                (470, 282),
                (540, 214),
                (640, 176),
            )
        )
        + '<circle cx="300" cy="140" r="34" fill="#fff" fill-opacity=".14"/><circle cx="700" cy="560" r="20" fill="#9FE3D4"/>'
        '<g transform="translate(140 470)"><rect width="80" height="54" rx="8" fill="#F7F9FE" stroke="#DDE3F2"/>'
        f'<circle cx="26" cy="27" r="14" fill="none" stroke="{CORAL}" stroke-width="6" stroke-dasharray="60 30"/>'
        '<rect x="48" y="18" width="22" height="5" rx="2" fill="#C4CBD8"/><rect x="48" y="30" width="16" height="5" rx="2" fill="#C4CBD8"/></g>'
        "</svg>"
    )
    criteria = "".join(
        f"<dt>{_html(k)} -</dt><dd>{_html(v)}</dd>"
        for k, v in _criteria(report)
    )
    return (
        f'<section class="page cover"><div class="cover-top">{art}<div class="cover-brand">{BRAND}</div></div>'
        '<div class="cover-text"><div class="eyebrow">Aroha <b>Talent Intelligence</b></div>'
        f'<h1>Talent Insights</h1><p class="period">{_html(period)}</p><dl>{criteria}</dl></div></section>'
    )


def _contents(report: dict, entries: list[tuple[int, str, str]]) -> str:
    snap = report.get("snapshot") or {}
    items = "".join(
        f'<div class="entry"><b>{page:02d}</b><h4>{_html(title)}</h4><p>{_html(desc)}</p></div>'
        for page, title, desc in entries
    )
    facts = [
        ("Report", str(report.get("id", ""))[:12]),
        ("Snapshot refreshed", _date(snap.get("refreshedAt"))),
        (
            "Observation cutoff",
            _date(report.get("cutoff") or snap.get("refreshedAt")),
        ),
        ("Source", str(snap.get("source", ""))),
        ("Counting unit", str(report.get("countLabel", "Candidate records"))),
    ]
    details = "".join(
        f"<dt>{_html(k)}</dt><dd>{_html(v)}</dd>" for k, v in facts
    )
    summary = report.get("summary") or ""
    return (
        '<section class="page contents"><div class="inner"><h1>Content</h1>'
        f'<div class="toc">{items}</div>'
        f'<div class="exec"><h4>Executive summary</h4><p>{_html(summary)}</p></div>'
        f'<dl class="details">{details}</dl></div></section>'
    )


def _summary_pages(report: dict) -> list[str]:
    count = report.get("count") or 0
    median = _metric(report, "current", "p50")
    expected = _metric(report, "expected", "p50")
    hike = _hike(report)
    metrics = report.get("metrics", {})
    tiles = (
        '<div class="tiles">'
        + _tile(
            "Total candidates",
            _count(count),
            "#D9F4EE",
            "people",
            str(report.get("countLabel", "")),
        )
        + _tile(
            "Annual median CTC",
            _money(median),
            "#FDE3E3",
            "rupee",
            f"{_count(metrics.get('currentN'))} valid salaries",
        )
        + _tile(
            "Median expected CTC",
            _money(expected),
            "#DCE9FB",
            "target",
            f"{_count(metrics.get('expectedN'))} valid salaries",
        )
        + _tile(
            "Expected hike",
            f"{hike:.0f}%" if hike is not None else DASH,
            "#FEF0D2",
            "trend",
            f"{_count(metrics.get('pairedN'))} salary pairs",
        )
        + "</div>"
    )
    exp_rows = _experience_rows(report)
    salary = _trend_chart(
        [_band_label(r["name"]) for r in exp_rows],
        [
            ("Current CTC", BLUE, [_published(r, "median") for r in exp_rows]),
            (
                "Expected CTC",
                CORAL,
                [_published(r, "expectedMedian") for r in exp_rows],
            ),
        ],
        height=250,
    )
    page_one = (
        '<div class="grid2 h62">'
        + f'<div><h4 class="lbl">Overall insights</h4>{tiles}</div>'
        + _card("Location distribution", _hbars(_rows(report, "city"), 5))
        + "</div>"
        + '<div class="grid2 h64">'
        + _card(
            "Skill distribution",
            '<p class="kicker">Related skills</p>'
            + _chips(_rows(report, "skills"), 16),
        )
        + _card("Notice period distribution", _donut(_rows(report, "notice")))
        + "</div>"
        + _card("Salary distribution", salary, "chart-card")
    )
    pages = [_page(_band("Summary", BAND["pink"], "", "mid"), page_one)]

    industry = (
        _card(
            "Industry distribution",
            _list_card(_rows(report, "industries"), "Industry"),
        )
        if _supported(report, "industries")
        else _card(
            "Preferred cities",
            _list_card(_rows(report, "preferredCities"), "City"),
        )
    )
    department = (
        _card(
            "Department distribution",
            _list_card(_rows(report, "department"), "Department"),
        )
        if _supported(report, "department")
        else _card(
            "Candidate source", _list_card(_rows(report, "source"), "Source")
        )
    )
    page_two = (
        '<div class="grid2 h76">'
        + _card(
            "Company distribution", _triple_bars(_rows(report, "employer"))
        )
        + industry
        + '</div><div class="grid2 h76">'
        + department
        + _card(
            "Designation distribution", _triple_bars(report.get("roles") or [])
        )
        + '</div><div class="grid2 h76">'
        + _card(
            "Qualification distribution", _treemap(_rows(report, "degree"))
        )
        + _card(
            "Experience distribution", _triple_bars(exp_rows, keep_order=True)
        )
        + "</div>"
    )
    pages.append(_page(_band("Summary", BAND["pink"], "", "slim"), page_two))

    availability = _rows(report, "availability")
    page_three = (
        '<h3 class="lead">Talent matrix</h3><h4 class="lbl">Experience-wise location – CTC distribution</h4>'
        + f'<div class="card">{_matrix(report)}</div>'
        + '<div class="grid2 top">'
        + _card("Relocation willingness", _donut(_rows(report, "relocation")))
        + _card(
            "Joining availability",
            _list_card(availability, "Status", 6)
            if _known(availability)
            else _empty("No joining confirmations in the window."),
        )
        + "</div>"
    )
    pages.append(_page(_band("Summary", BAND["pink"], "", "slim"), page_three))
    return pages


def _location_pages(report: dict) -> list[str]:
    city = _rows(report, "city")
    relocation_extra: list[_Extra] = []
    if any("willingToRelocate" in r for r in city):
        relocation_extra.append(
            (
                "Willing to move",
                lambda r: _html(_count(r.get("willingToRelocate"))),
                13,
            )
        )
    blocks = [
        _Block(
            table=_dimension_grid(
                "Current city",
                city,
                "Location",
                note=_section(report, "city").get("description", ""),
                extra=relocation_extra,
            )
        ),
    ]
    preferred = _rows(report, "preferredCities")
    if _known(preferred):
        blocks.append(
            _html_block(
                _figure("Preferred cities", _hbars(preferred, 8, TEAL)),
                8 * 7.5 + 14,
            )
        )
    return _paginate(
        "Location distribution",
        BAND["blue"],
        "pins",
        blocks,
        "Where candidates are located, their CTC and how many are willing to move.",
    )


def _company_pages(report: dict) -> list[str]:
    blocks = [
        _Block(
            table=_dimension_grid(
                "Current employer",
                _rows(report, "employer"),
                "Company",
                note=_section(report, "employer").get("description", ""),
            )
        ),
    ]
    if _rows(report, "lastEmployer"):
        blocks.append(
            _Block(
                table=_dimension_grid(
                    "Last employer",
                    _rows(report, "lastEmployer"),
                    "Company",
                    note=_section(report, "lastEmployer").get(
                        "description", ""
                    ),
                )
            )
        )
    return _paginate(
        "Company distribution",
        BAND["yellow"],
        "buildings",
        blocks,
        "Where candidates work today and where they worked before, with their CTC.",
    )


def _salary_pages(report: dict) -> list[str]:
    metrics = report.get("metrics", {})
    hike = _hike(report)
    p90 = _metric(report, "current", "p90")
    stats = _stats(
        [
            _stat("Total candidates", _count(report.get("count"))),
            _stat(
                "Median CTC",
                _money(_metric(report, "current", "p50")),
                f"{_count(metrics.get('currentN'))} valid salaries",
            ),
            _stat(
                "Expected hike",
                f"{hike:.0f}%" if hike is not None else DASH,
                f"{_count(metrics.get('pairedN'))} salary pairs",
            ),
            _stat("Top 10% earn above", _money(p90)),
        ]
    )
    blocks = [_html_block(stats, 46)]
    has_salary = (metrics.get("currentN") or 0) >= MIN_N or (
        metrics.get("expectedN") or 0
    ) >= MIN_N
    if not has_salary:
        blocks.append(
            _html_block(
                _empty(
                    NO_SALARY
                    + " Check the configured salary unit and pay basis if this is unexpected."
                ),
                20,
            )
        )
        return _paginate(
            "Salary distribution",
            BAND["pink"],
            "coins",
            blocks,
            "CTC across experience, with medians and top and bottom earners.",
        )
    exp_rows = _experience_rows(report)
    blocks.append(
        _html_block(_figure("Salary curve", _curve_chart(report)), 112)
    )
    blocks.append(
        _html_block(
            _figure(
                "Salary trends – median CTC",
                _trend_chart(
                    [_band_label(r["name"]) for r in exp_rows],
                    [
                        (
                            "Current CTC",
                            BLUE,
                            [_published(r, "median") for r in exp_rows],
                        ),
                        (
                            "Expected CTC",
                            CORAL,
                            [
                                _published(r, "expectedMedian")
                                for r in exp_rows
                            ],
                        ),
                    ],
                ),
            ),
            108,
        )
    )
    blocks.append(
        _html_block(
            _figure("Salary trends – distribution", _range_chart(exp_rows)),
            108,
        )
    )
    current_bands = {
        r["name"]: r
        for r in _rows(report, "currentSalaryBands")
        if r.get("name") != UNKNOWN
    }
    expected_bands = {
        r["name"]: r
        for r in _rows(report, "expectedSalaryBands")
        if r.get("name") != UNKNOWN
    }
    names = list(dict.fromkeys([*current_bands, *expected_bands]))
    if names:

        def band_value(source: dict, name: str) -> float | None:
            value = (source.get(name) or {}).get("count")
            return float(value) if _num(value) else None

        blocks.append(
            _html_block(
                _figure(
                    "CTC bands",
                    _column_chart(
                        [_lakh_band(n) for n in names],
                        [
                            (
                                "Current CTC",
                                BLUE,
                                [band_value(current_bands, n) for n in names],
                            ),
                            (
                                "Expected CTC",
                                CORAL,
                                [band_value(expected_bands, n) for n in names],
                            ),
                        ],
                        tick=_count_tick,
                        y_title="Candidate count",
                        value_labels=True,
                        height=260,
                        rotate=False,
                    )
                    + '<p class="note">Candidates per annual CTC band. Small bands and their complements may be suppressed.</p>',
                ),
                112,
            )
        )
    rows = []
    for key in ("current", "expected"):
        sample = metrics.get(f"{key}N") or 0
        rows.append(
            [
                f"{key.title()} CTC",
                _html(_count(sample)),
                *(
                    _html(_money(_metric(report, key, p)))
                    for p in ("p10", "p25", "p50", "p75", "p90")
                ),
            ]
        )
    blocks.append(
        _Block(
            table=_Grid(
                "CTC percentiles",
                [
                    "Annual INR lakh",
                    "Valid n",
                    "P10",
                    "P25",
                    "P50",
                    "P75",
                    "P90",
                ],
                rows,
                [22, 13, 13, 13, 13, 13, 13],
                {1, 2, 3, 4, 5, 6},
                f"{DASH} means fewer than 10 valid observations. Linear interpolation; P50 is the median.",
            )
        )
    )
    blocks.append(
        _html_block(
            "<h3>Experience-wise location – CTC distribution</h3>"
            + f'<div class="card">{_matrix(report)}</div>',
            100,
        )
    )
    return _paginate(
        "Salary distribution",
        BAND["pink"],
        "coins",
        blocks,
        "CTC across experience, with medians and top and bottom earners.",
    )


def _designation_pages(report: dict) -> list[str]:
    roles = report.get("roles") or []
    top = _top(roles, 8)
    leader = top[0] if top else None
    paid = [
        (r, v)
        for r in _known(roles)
        if (v := _published(r, "median")) is not None
    ]
    richest = max(paid, key=lambda item: item[1]) if paid else None
    stats = _stats(
        [
            _stat("Total candidates", _count(report.get("count"))),
            _stat("Median CTC", _money(_metric(report, "current", "p50"))),
            _stat(
                "Most candidates",
                f"{_count(leader['count'])} ({_share(leader.get('share'))})"
                if leader
                else DASH,
                f"in {_clip(leader['name'], 34)}" if leader else "",
            ),
            _stat(
                "Highest median CTC",
                _clip(richest[0]["name"], 30) if richest else DASH,
                _money(richest[1]) if richest else "Insufficient sample",
            ),
        ]
    )
    blocks = [_html_block(stats, 46)]
    if top:
        blocks.append(
            _html_block(
                _figure(
                    "Candidates by designation",
                    _column_chart(
                        [r["name"] for r in top],
                        [
                            (
                                "No. of candidates",
                                BLUE,
                                [float(r["count"]) for r in top],
                            )
                        ],
                        tick=_count_tick,
                        y_title="Candidate count",
                        value_labels=True,
                    ),
                ),
                118,
            )
        )
        blocks.append(
            _html_block(
                _figure(
                    "CTC by designation",
                    _column_chart(
                        [r["name"] for r in top],
                        [
                            (
                                "Current CTC",
                                BLUE,
                                [_published(r, "median") for r in top],
                            ),
                            (
                                "Expected CTC",
                                CORAL,
                                [_published(r, "expectedMedian") for r in top],
                            ),
                        ],
                        tick=_lakh_tick,
                        y_title="CTC (in lakhs)",
                    ),
                ),
                118,
            )
        )
    extra: list[_Extra] = []
    if any("p10" in r for r in roles):
        extra = [
            ("P10 CTC", lambda r: _html(_money(_published(r, "p10"))), 11),
            ("P90 CTC", lambda r: _html(_money(_published(r, "p90"))), 11),
        ]
    blocks.append(
        _Block(
            table=_dimension_grid(
                "Designation breakdown", roles, "Designation", extra=extra
            )
        )
    )
    return _paginate(
        "Designation distribution",
        BAND["yellow"],
        "people",
        blocks,
        "The top designations, their CTC and how the pool splits across roles.",
    )


def _skill_pages(report: dict) -> list[str]:
    skills = _rows(report, "skills")
    known = _known(skills)
    leader = _top(skills, 1)
    stats = _stats(
        [
            _stat("Total candidates", _count(report.get("count"))),
            _stat("Distinct skills", _count(len(known))),
            _stat(
                "Most common skill",
                _clip(leader[0]["name"], 28) if leader else DASH,
                f"{_count(leader[0]['count'])} candidates ({_share(leader[0].get('share'))})"
                if leader
                else "",
            ),
            _stat(
                "Unknown skills",
                _count(
                    next(
                        (
                            r.get("count")
                            for r in skills
                            if r.get("name") == UNKNOWN
                        ),
                        0,
                    )
                ),
            ),
        ]
    )
    blocks = [_html_block(stats, 46)]
    if known:
        shown = min(12, len(known))
        blocks.append(
            _html_block(
                _figure("Top skills", _hbars(skills, 12, BLUE)),
                shown * 7.5 + 14,
            )
        )
    blocks.append(
        _Block(
            table=_dimension_grid(
                "Skills",
                skills,
                "Skill",
                note=_section(report, "skills").get("description", ""),
                salaries=False,
            )
        )
    )
    combos = _rows(report, "skillCombinations")
    if combos:
        blocks.append(
            _Block(
                table=_dimension_grid(
                    "Selected skill combinations",
                    combos,
                    "Combination",
                    salaries=False,
                    note=_section(report, "skillCombinations").get(
                        "description", ""
                    ),
                    extra=[
                        (
                            "Unconfirmed",
                            lambda r: _html(_count(r.get("unknown"))),
                            14,
                        )
                    ],
                )
            )
        )
    return _paginate(
        "Skill distribution",
        BAND["mint"],
        "chips",
        blocks,
        "The skills in the pool and how many candidates hold each one.",
    )


def _experience_pages(report: dict) -> list[str]:
    experience = [
        r for r in _rows(report, "experience") if r.get("name") != UNKNOWN
    ]
    blocks = []
    if _known(experience):
        blocks.append(
            _html_block(
                _figure(
                    "Total experience",
                    _column_chart(
                        [_band_label(r["name"]) for r in experience],
                        [
                            (
                                "No. of candidates",
                                BLUE,
                                [
                                    float(r["count"])
                                    if _num(r.get("count"))
                                    else None
                                    for r in experience
                                ],
                            )
                        ],
                        tick=_count_tick,
                        y_title="Candidate count",
                        value_labels=True,
                        height=230,
                        rotate=False,
                    ),
                ),
                96,
            )
        )
    blocks.append(
        _html_block(
            '<div class="grid2">'
            + _card("Notice period", _donut(_rows(report, "notice")))
            + _card(
                "Relocation willingness", _donut(_rows(report, "relocation"))
            )
            + "</div>",
            72,
        )
    )
    availability = _section(report, "availability")
    if availability:
        blocks.append(
            _Block(
                table=_dimension_grid(
                    "Joining availability",
                    availability.get("rows") or [],
                    "Status",
                    salaries=False,
                    keep_order=True,
                    note=availability.get("description", ""),
                )
            )
        )
    for key, label in (
        ("notice", "Notice period"),
        ("experience", "Experience band"),
    ):
        if _rows(report, key):
            blocks.append(
                _Block(
                    table=_dimension_grid(
                        _section(report, key).get("title", label),
                        _rows(report, key),
                        label,
                        salaries=False,
                        keep_order=True,
                        note=_section(report, key).get("description", ""),
                    )
                )
            )
    return _paginate(
        "Experience and availability",
        BAND["blue"],
        "clock",
        blocks,
        "Experience bands, notice periods, relocation and confirmed joining availability.",
    )


def _qualification_pages(report: dict) -> list[str]:
    degree = _rows(report, "degree")
    blocks = []
    if _known(degree):
        blocks.append(
            _html_block(
                _figure(
                    "Qualification distribution",
                    f'<div class="tm-tall">{_treemap(degree, 5)}</div>',
                ),
                82,
            )
        )
    blocks.append(
        _Block(
            table=_dimension_grid(
                "Highest reported degree",
                degree,
                "Qualification",
                salaries=False,
                note=_section(report, "degree").get("description", ""),
            )
        )
    )
    if _rows(report, "source"):
        blocks.append(
            _Block(
                table=_dimension_grid(
                    "Candidate source",
                    _rows(report, "source"),
                    "Source",
                    salaries=False,
                    note=_section(report, "source").get("description", ""),
                )
            )
        )
    return _paginate(
        "Qualification distribution",
        BAND["lilac"],
        "books",
        blocks,
        "Which degrees candidates hold and where their profiles came from.",
    )


HANDLED = {
    "city",
    "preferredCities",
    "relocation",
    "employer",
    "lastEmployer",
    "currentSalaryBands",
    "expectedSalaryBands",
    "compensationByExperience",
    "cityExperience",
    "degree",
    "source",
    "skills",
    "skillCombinations",
    "experience",
    "notice",
    "availability",
}


def _additional_pages(report: dict) -> list[str]:
    blocks = []
    for key, section in (report.get("sections") or {}).items():
        if key in HANDLED or not section.get("rows"):
            continue
        if key in ("department", "industries") and not _supported(report, key):
            continue
        blocks.append(
            _Block(
                table=_dimension_grid(
                    section.get("title", key),
                    section["rows"],
                    section.get("title", key),
                    note=section.get("description", ""),
                )
            )
        )
    if not blocks:
        return []
    return _paginate(
        "Additional distributions",
        BAND["mint"],
        "chart",
        blocks,
        "Further breakdowns recorded with this report.",
    )


def _evidence_pages(report: dict) -> list[str]:
    tables = _report_tables(report)
    overview = tables["overview"]
    overview = Table(
        overview.title,
        overview.headers,
        [r for r in overview.rows if r[0] != "Executive summary"],
        overview.description,
    )
    blocks = [
        _Block(table=_text_grid(overview, [34, 66])),
        _Block(table=_text_grid(tables["filters"], [34, 66])),
        _Block(table=_text_grid(tables["coverage"], [22, 44, 34])),
        _Block(
            table=_text_grid(
                Table(
                    "Metric definitions",
                    ["Measure", "Definition"],
                    [list(r) for r in DEFINITIONS],
                ),
                [24, 76],
            )
        ),
    ]
    return _paginate(
        "Evidence and definitions",
        BAND["grey"],
        "ledger",
        blocks,
        "Source, coverage, eligibility and how each figure is calculated.",
    )


CHAPTERS: tuple[tuple[str, str, Callable[[dict], list[str]]], ...] = (
    (
        "Summary",
        "A view of talent pool availability, salary trends and the key distributions.",
        _summary_pages,
    ),
    (
        "Location distribution",
        "Where candidates are located, their CTC and how many are willing to move.",
        _location_pages,
    ),
    (
        "Company distribution",
        "Where candidates work and worked before, with their CTC.",
        _company_pages,
    ),
    (
        "Salary distribution",
        "CTC across experience, with medians and top and bottom earners.",
        _salary_pages,
    ),
    (
        "Designation distribution",
        "The top designations of the candidates and their CTC.",
        _designation_pages,
    ),
    (
        "Skill distribution",
        "The skills in the pool and how many candidates hold each one.",
        _skill_pages,
    ),
    (
        "Experience and availability",
        "Experience bands, notice periods, relocation and joining availability.",
        _experience_pages,
    ),
    (
        "Qualification distribution",
        "Which degrees candidates hold and where their profiles came from.",
        _qualification_pages,
    ),
    (
        "Additional distributions",
        "Department, industry and other recorded breakdowns.",
        _additional_pages,
    ),
    (
        "Evidence and definitions",
        "Source, coverage, eligibility and metric definitions.",
        _evidence_pages,
    ),
)


def render(report: dict) -> tuple[str, str]:
    """Return the printable HTML and the footer template for Chromium."""
    chapters = []
    page_number = 3  # cover and contents come first
    for title, description, build in CHAPTERS:
        pages = build(report)
        if not pages:
            continue
        chapters.append((page_number, title, description, pages))
        page_number += len(pages)
    body = [
        _cover(report),
        _contents(report, [(n, t, d) for n, t, d, _ in chapters]),
    ]
    for *_, pages in chapters:
        body.extend(pages)
    style = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    html = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Aroha Talent Insights</title>'
        f"<style>{style}</style><body>{''.join(body)}</body></html>"
    )
    refreshed = _date((report.get("snapshot") or {}).get("refreshedAt"))
    footer = (
        "<div style=\"width:100%;padding:0 14mm;font:8px Inter,'Segoe UI','Noto Sans',Arial,sans-serif;color:#6B7280;"
        'display:flex;justify-content:space-between;align-items:center;-webkit-print-color-adjust:exact">'
        '<span><b style="color:#2B54D6;font-size:10px" class="pageNumber"></b>/<span class="totalPages"></span></span>'
        f"<span>AROHA TALENT INTELLIGENCE · INTERNAL POOL · {_html(refreshed)}</span></div>"
    )
    return html, footer
