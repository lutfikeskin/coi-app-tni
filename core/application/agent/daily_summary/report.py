"""The daily summary as a one-page PDF with charts, and a PNG of that page.

Input is the ``daily_summary`` tool's data as JSON (with ``with_trend``): dates as
ISO strings and money as decimal strings. The page is landscape A4, drawn with
PyMuPDF's vector primitives and its built-in Helvetica, so it needs no browser,
font files or chart library. Text Helvetica cannot draw (outside Latin-1) is
replaced, never dropped silently into a crash.

Layout, top to bottom: the headline numbers, each beside the average of the
other weekdays in the window; one bar chart per measure over the 7 days, with
the summarized days dark and the rest light; then the week per CCM (intakes and
sales), quotes per agent over the week, the day's requests by subject, and the
day's closed requests per responsible, succeeded and failed.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import pymupdf

from core.application.agent.daily_summary.feature import PART_TITLES

WIDTH, HEIGHT = 842, 595  # A4 landscape, in points
MARGIN = 28
PNG_DPI = 144
FONT, BOLD = "helv", "hebo"

# Light chart palette (print and chat image are light): ink, chrome and two series.
INK = (0.043, 0.043, 0.043)
SECONDARY = (0.322, 0.318, 0.306)
MUTED = (0.537, 0.529, 0.506)
GRID = (0.882, 0.878, 0.851)
BASELINE = (0.765, 0.761, 0.718)
TILE = (0.957, 0.957, 0.949)
SERIES_1 = (0.165, 0.471, 0.839)  # blue #2a78d6: intakes, the highlighted days
SERIES_1_LIGHT = (0.525, 0.714, 0.937)  # blue step 250 #86b6ef: the other days
SERIES_2 = (0.922, 0.408, 0.204)  # orange #eb6834: sales
FAILED = (0.816, 0.231, 0.231)  # status critical #d03b3b: failed requests, always labeled
BAR_RADIUS = 2.0
TOP_LIMIT = 8


def _num(value: Any) -> float:
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError):
        return 0.0


def _money(value: Any) -> str:
    return f"${_num(value):,.0f}"


def _latin(text: Any) -> str:
    """Text Helvetica can draw: characters outside Latin-1 become ``?``."""

    return str(text).encode("latin-1", "replace").decode("latin-1")


def _width(text: str, size: float, bold: bool = False) -> float:
    return pymupdf.get_text_length(_latin(text), fontname=BOLD if bold else FONT, fontsize=size)


def _fit(text: str, size: float, room: float, bold: bool = False) -> str:
    text = _latin(text)
    if _width(text, size, bold) <= room:
        return text
    while text and _width(text + "...", size, bold) > room:
        text = text[:-1]
    return text.rstrip() + "..."


class _Canvas:
    def __init__(self, page: pymupdf.Page):
        self.page = page

    def text(self, x, y, text, size=9, color=INK, bold=False, align="left"):
        text = _latin(text)
        if align == "right":
            x -= _width(text, size, bold)
        elif align == "center":
            x -= _width(text, size, bold) / 2
        self.page.insert_text(
            (x, y), text, fontsize=size, fontname=BOLD if bold else FONT, color=color
        )

    def rect(self, x0, y0, x1, y1, fill, radius=None):
        self.page.draw_rect(
            pymupdf.Rect(x0, y0, x1, y1), color=None, fill=fill, width=0, radius=radius
        )

    def line(self, x0, y0, x1, y1, color=GRID, width=0.5):
        self.page.draw_line((x0, y0), (x1, y1), color=color, width=width)

    def bar_up(self, x0, x1, base, top, fill):
        """A vertical bar from the baseline: rounded at its data end, square at the base."""

        if base - top < 0.5:
            return
        radius = min(BAR_RADIUS / max(x1 - x0, 1), 0.5)
        self.rect(x0, top, x1, base, fill, radius=radius)
        self.rect(x0, max(top, base - BAR_RADIUS), x1, base, fill)

    def bar_right(self, left, right, y0, y1, fill):
        """A horizontal bar from the left baseline: rounded at its data end."""

        if right - left < 0.5:
            return
        radius = min(BAR_RADIUS / max(right - left, 1), 0.5)
        self.rect(left, y0, right, y1, fill, radius=radius)
        self.rect(left, y0, min(right, left + BAR_RADIUS), y1, fill)


def _days_label(first: date, last: date) -> str:
    def short(day: date) -> str:
        return day.strftime("%a, %b %d").replace(" 0", " ")

    if first == last:
        return f"{short(first)}, {first.year}"
    return f"{short(first)} to {short(last)}, {last.year}"


def _weekday_average(rows: list[dict], key: str, chosen: set[str]) -> float | None:
    """The mean of ``key`` over the window's other weekdays; None without any."""

    values = [
        _num(row[key])
        for row in rows
        if row["day"] not in chosen
        and date.fromisoformat(row["day"]).weekday() < 5
        and row.get(key) is not None
    ]
    return sum(values) / len(values) if values else None


def _section_total(data: dict, key: str) -> Any:
    part = data.get(key) or {}
    if key == "requests":
        return (data.get("service_requests") or {}).get("opened")
    if key == "requests_closed":
        return (data.get("service_requests") or {}).get("closed")
    if key == "premium":
        return (data.get("sales") or {}).get("premium")
    if key in {"intakes", "sales", "quoted", "canceled"}:
        return part.get("total")
    return None


TILES = (
    ("intakes", "Intakes", False),
    ("sales", "Sales", False),
    ("premium", "Premium", True),
    ("quoted", "Quoted", False),
    ("canceled", "Canceled policies", False),
    ("requests", "Requests opened", False),
    ("requests_closed", "Requests closed", False),
)
TRENDS = (
    ("intakes", "Intakes"),
    ("sales", "Sales"),
    ("quoted", "Quoted"),
    ("canceled", "Canceled policies"),
    ("requests", "Requests opened"),
)


def _failed(data: dict) -> int:
    results = (data.get("service_requests") or {}).get("closed_by_result") or []
    return int(sum(_num(row["count"]) for row in results if row["name"] == "failed"))


def _tiles(
    canvas: _Canvas, data: dict, rows: list[dict], chosen: set[str], top: float, tiles: tuple
):
    gap = 10
    width = (WIDTH - 2 * MARGIN - gap * (len(tiles) - 1)) / len(tiles)
    single = len(chosen) == 1
    for n, (key, label, money) in enumerate(tiles):
        x = MARGIN + n * (width + gap)
        canvas.rect(x, top, x + width, top + 62, TILE, radius=0.08)
        canvas.text(x + 10, top + 16, label, size=8.5, color=SECONDARY)
        value = _section_total(data, key)
        shown = "n/a" if value is None else (_money(value) if money else f"{_num(value):,.0f}")
        canvas.text(x + 10, top + 40, shown, size=20, bold=True)
        if key == "requests_closed":
            if value is not None:
                failed = _failed(data)
                canvas.text(
                    x + 10,
                    top + 54,
                    f"{failed:,} failed",
                    size=7.5,
                    color=FAILED if failed else MUTED,
                )
            continue
        average = _weekday_average(rows, key, chosen) if single else None
        if average is not None:
            text = _money(average) if money else f"{average:,.1f}"
            # The header says what it averages: the window's other weekdays.
            canvas.text(x + 10, top + 54, f"Weekday avg {text}", size=7.5, color=MUTED)


def _day_chart(
    canvas: _Canvas,
    x: float,
    top: float,
    width: float,
    title: str,
    subtitle: str,
    rows: list[dict],
    key: str,
    chosen: set[str],
):
    """Vertical bars, one per day: the ``chosen`` days dark, the rest light."""

    plot_top, base = top + 30, top + 172
    canvas.text(x, top + 10, title, size=9, bold=True)
    canvas.text(x, top + 21, subtitle, size=7.5, color=MUTED)
    values = [row.get(key) for row in rows]
    if all(value is None for value in values):
        canvas.text(x, base - 40, "Not available", size=8, color=MUTED)
        return
    peak = max([_num(v) for v in values if v is not None] + [1])
    slot = width / len(rows)
    canvas.line(x, base, x + width, base, color=BASELINE, width=0.75)
    for i, row in enumerate(rows):
        value = row.get(key)
        x0 = x + i * slot + slot * 0.18
        x1 = x + (i + 1) * slot - slot * 0.18
        day = date.fromisoformat(row["day"])
        highlighted = row["day"] in chosen
        if value is not None:
            height = (base - plot_top) * _num(value) / peak
            canvas.bar_up(x0, x1, base, base - height, SERIES_1 if highlighted else SERIES_1_LIGHT)
            # Selective labels: the highlighted days and the peak.
            if (highlighted and _num(value)) or _num(value) == peak:
                canvas.text(
                    (x0 + x1) / 2,
                    base - height - 3,
                    f"{_num(value):,.0f}",
                    size=7.5,
                    color=INK if highlighted else SECONDARY,
                    bold=highlighted,
                    align="center",
                )
        canvas.text(
            (x0 + x1) / 2,
            base + 10,
            day.strftime("%a")[:2],
            size=7,
            color=INK if highlighted else MUTED,
            bold=highlighted,
            align="center",
        )
        canvas.text((x0 + x1) / 2, base + 18, str(day.day), size=6.5, color=MUTED, align="center")


def _trend_charts(canvas: _Canvas, rows: list[dict], chosen: set[str], top: float):
    # Only the measures the reader's profile includes (profiles.py drops the rest).
    trends = [(key, label) for key, label in TRENDS if key in rows[0]]
    gap = 18
    width = (WIDTH - 2 * MARGIN - gap * (len(trends) - 1)) / len(trends)
    for n, (key, label) in enumerate(trends):
        x = MARGIN + n * (width + gap)
        _day_chart(canvas, x, top, width, label, "Last 7 days", rows, key, chosen)


def _count_label(value: float) -> str:
    return f"{value:,.0f}"


def _bars(
    canvas: _Canvas,
    x: float,
    top: float,
    width: float,
    title: str,
    subtitle: str,
    rows: list[tuple[str, list[float]]],
    series: list[tuple[str, tuple]],
    empty: str = "None",
    label: Callable[[float], str] = _count_label,
):
    """Horizontal bars, one row per name, one bar per series, values at the bar ends."""

    canvas.text(x, top + 10, title, size=9, bold=True)
    canvas.text(x, top + 21, subtitle, size=7.5, color=MUTED)
    legend_x = x
    if len(series) > 1:
        for name, color in series:
            canvas.rect(legend_x, top + 27, legend_x + 7, top + 34, color, radius=0.2)
            canvas.text(legend_x + 10, top + 33.5, name, size=7.5, color=SECONDARY)
            legend_x += 14 + _width(name, 7.5)
    shown = rows[:TOP_LIMIT]
    if not shown:
        canvas.text(x, top + 52, empty, size=8, color=MUTED)
        return
    # Room for the longest name, up to about half the panel; the bars get the rest.
    longest = max(_width(name, 8) for name, _ in shown)
    label_room = min(max(longest + 10, 48), width * 0.55)
    left = x + label_room
    room = width - label_room - 40
    peak = max([value for _, values in shown for value in values] + [1])
    row_height = 18 if len(series) > 1 else 16
    y = top + 42
    canvas.line(left, y - 3, left, y + row_height * len(shown) - 1, color=BASELINE, width=0.75)
    for name, values in shown:
        canvas.text(
            left - 6, y + row_height / 2 + 2.5, _fit(name, 8, label_room - 8), size=8, align="right"
        )
        thickness = (row_height - 4) / len(series)
        for i, (value, (_, color)) in enumerate(zip(values, series, strict=True)):
            y0 = y + 1.5 + i * thickness
            end = left + room * value / peak
            canvas.bar_right(left, end, y0, y0 + thickness - 1, color)
            canvas.text(end + 3, y0 + thickness - 1.5, label(value), size=7, color=SECONDARY)
        y += row_height
    if len(rows) > TOP_LIMIT:
        canvas.text(left, y + 8, f"and {len(rows) - TOP_LIMIT} more", size=7, color=MUTED)


def _panels(canvas: _Canvas, panels: list[dict[str, Any]], top: float = MARGIN + 334):
    """A row of bar panels sharing the page's width."""

    if not panels:
        return
    gap = 26
    width = (WIDTH - 2 * MARGIN - (len(panels) - 1) * gap) / len(panels)
    for n, panel in enumerate(panels):
        _bars(canvas, MARGIN + n * (width + gap), top, width, **panel)


def _footer(canvas: _Canvas):
    canvas.text(
        WIDTH - MARGIN, HEIGHT - MARGIN + 10, "TNI Assistant", size=7, color=MUTED, align="right"
    )


def _title(data: dict[str, Any]) -> str:
    part = data.get("part", "all")
    if part == "intakes" and "sales" not in data:
        return "Intakes"
    return PART_TITLES.get(part, PART_TITLES["all"])


# Each headline tile and the summary section it comes from.
TILE_SOURCES = {
    "intakes": "intakes",
    "sales": "sales",
    "premium": "sales",
    "quoted": "quoted",
    "canceled": "canceled",
    "requests": "service_requests",
    "requests_closed": "service_requests",
}


def _page_one(canvas: _Canvas, data: dict[str, Any]):
    """The summarized days: what the summary (or the asked part of it) counted."""

    trend = data.get("trend") or {}
    rows = trend.get("days") or []
    first, last = date.fromisoformat(data["day_from"]), date.fromisoformat(data["day_to"])
    chosen = {(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)}

    canvas.text(
        MARGIN, MARGIN + 14, f"{_title(data)}: {_days_label(first, last)}", size=16, bold=True
    )
    # An agent manager's summary has no sales (profiles.py), and a part leaves out
    # the other sections: their tiles, charts and panels are left out with them.
    if "intakes" in data:
        note = (
            "Intakes and sales from the teams' sheets"
            if "sales" in data
            else "Intakes from the teams' sheets"
        )
        stamp = data.get("sheets_copied_at")
        if stamp:
            # Eastern time, as the tool's JSON writes it.
            moment = datetime.fromisoformat(str(stamp))
            shown = moment.strftime("%b %d, %I:%M %p").replace(" 0", " ")
            note += f" as of {shown} ET"
        note += "."
        if any(key in data for key in ("quoted", "service_requests")):
            note = note[:-1] + "; the rest live from Bitrix."
    else:
        note = "Live from Bitrix."
    if len(chosen) == 1 and rows:
        note += " Weekday avg: the other weekdays of the last 7 days."
    canvas.text(MARGIN, MARGIN + 28, note, size=8, color=MUTED)

    tiles = tuple(t for t in TILES if TILE_SOURCES[t[0]] in data)
    if tiles:
        _tiles(canvas, data, rows, chosen, MARGIN + 40, tiles)
    if rows and any(key in rows[0] for key, _ in TRENDS):
        _trend_charts(canvas, rows, chosen, MARGIN + 122)

    requests = data.get("service_requests")
    days = _days_label(first, last)
    panels = []
    if "by_ccm" in trend:
        panels.append(
            {
                "title": "By CCM",
                "subtitle": "Last 7 days, from the sheets",
                "rows": [
                    (row["name"], [_num(row.get("intakes")), _num(row.get("sales"))])
                    for row in trend["by_ccm"] or []
                ],
                "series": [("Intakes", SERIES_1), ("Sales", SERIES_2)],
                "empty": "Not available" if trend["by_ccm"] is None else "None",
            }
        )
    if "quotes_by_agent" in trend:
        panels.append(
            {
                "title": "Quotes by agent",
                "subtitle": "Last 7 days, responsible agent",
                "rows": [
                    (row["name"], [_num(row["count"])])
                    for row in trend.get("quotes_by_agent") or []
                ],
                "series": [("Quotes", SERIES_1)],
                "empty": "Not available" if trend.get("quotes_by_agent") is None else "None",
            }
        )
    if requests is not None:
        panels.append(
            {
                "title": "Requests opened by subject",
                "subtitle": days,
                "rows": [
                    (row["name"], [_num(row["count"])])
                    for row in requests.get("opened_by_subject") or []
                ],
                "series": [("Requests", SERIES_1)],
                "empty": "Not available" if "opened" not in requests else "None",
            }
        )
    # An agent manager's summary has no per-person request figures (profiles.py).
    if "closed_by_responsible" in (requests or {}):
        panels.append(
            {
                "title": "Requests closed by responsible",
                "subtitle": days,
                "rows": [
                    (row["name"], [_num(row["succeeded"]), _num(row["failed"])])
                    for row in requests["closed_by_responsible"]
                ],
                "series": [("Succeeded", SERIES_1), ("Failed", FAILED)],
            }
        )
    _panels(canvas, panels, MARGIN + 334 if rows else MARGIN + 122)
    _footer(canvas)


def _duration(hours: float) -> str:
    if hours < 1:
        return "under 1 h"
    return f"{hours:.0f} h" if hours < 48 else f"{hours / 24:.1f} days"


def _text_tiles(canvas: _Canvas, tiles: list[tuple[str, str, str, tuple]], top: float):
    """Headline numbers given as text: (label, value, note, note color)."""

    gap = 10
    width = (WIDTH - 2 * MARGIN - gap * (len(tiles) - 1)) / len(tiles)
    for n, (label, value, note, color) in enumerate(tiles):
        x = MARGIN + n * (width + gap)
        canvas.rect(x, top, x + width, top + 62, TILE, radius=0.08)
        canvas.text(x + 10, top + 16, label, size=8.5, color=SECONDARY)
        canvas.text(x + 10, top + 40, value, size=20, bold=True)
        if note:
            canvas.text(x + 10, top + 54, _fit(note, 7.5, width - 16), size=7.5, color=color)


def _page_two(canvas: _Canvas, data: dict[str, Any]):
    """Requests now and renewals to do: live, whatever days the summary covers."""

    first, last = date.fromisoformat(data["day_from"]), date.fromisoformat(data["day_to"])
    days = _days_label(first, last)
    requests = data.get("service_requests")
    renewals = data.get("renewals")
    open_now = (requests or {}).get("open_now") or {}
    title = {
        (True, True): "Requests and renewals",
        (True, False): "Service requests now",
        (False, True): "Renewals to do",
    }[(requests is not None, renewals is not None)]
    canvas.text(MARGIN, MARGIN + 14, title, size=16, bold=True)
    as_of = (renewals or {}).get("as_of")
    when = date.fromisoformat(as_of).strftime("%a, %b %d").replace(" 0", " ") if as_of else "now"
    notes = []
    if requests is not None:
        notes.append(
            f"Open requests now, live from Bitrix. Time to close is for requests closed {days}, "
            "weekends left out."
        )
    if renewals is not None:
        notes.append(f"Renewals as of {when}, from TNI Ops.")
    canvas.text(MARGIN, MARGIN + 28, " ".join(notes), size=8, color=MUTED)

    tiles = []
    if requests is not None:
        median_hours = requests.get("median_hours_to_close")
        waiting = open_now.get("waiting") or 0
        tiles += [
            (
                "Open requests now",
                f"{open_now['total']:,}" if "total" in open_now else "n/a",
                f"{waiting:,} open 3+ working days" if "total" in open_now else "",
                FAILED if waiting else MUTED,
            ),
            (
                "Median time to close",
                _duration(median_hours) if median_hours is not None else "n/a",
                f"{_num(requests.get('closed')):,.0f} requests closed"
                if "closed" in requests
                else "",
                MUTED,
            ),
        ]
    if renewals is not None:
        for key, recorded, span in (
            ("due_soon", "renewed_soon", renewals.get("soon_days", 7)),
            ("due", "renewed", renewals.get("days", 30)),
        ):
            tiles.append(
                (
                    f"Renewals to do, {span} days",
                    f"{renewals[key]:,}" if key in renewals else "n/a",
                    f"{renewals[recorded]:,} more with renewal recorded" if key in renewals else "",
                    MUTED,
                )
            )
    _text_tiles(canvas, tiles, MARGIN + 40)

    if renewals is not None:
        by_day = renewals.get("by_day") or []
        if by_day:
            soon = {row["day"] for row in by_day[: renewals["soon_days"] + 1]}
            _day_chart(
                canvas,
                MARGIN,
                MARGIN + 122,
                WIDTH - 2 * MARGIN,
                "Renewals to do per day",
                f"Today and the next {renewals['days']} days, the next "
                f"{renewals['soon_days']} in dark; renewals recorded in TNI Ops are left out",
                by_day,
                "count",
                soon,
            )
        else:
            canvas.text(MARGIN, MARGIN + 132, "Renewals to do per day", size=9, bold=True)
            canvas.text(MARGIN, MARGIN + 160, "Not available", size=8, color=MUTED)

    panels = []
    # An agent manager's summary has no per-person request figures (profiles.py).
    if "by_responsible" in open_now:
        panels.append(
            {
                "title": "Open requests by responsible",
                "subtitle": "Now",
                "rows": [
                    (row["name"], [_num(row["count"]), _num(row["waiting"])])
                    for row in open_now["by_responsible"]
                ],
                "series": [("Open", SERIES_1), ("3+ working days", SERIES_2)],
            }
        )
    if "closed_by_responsible" in (requests or {}):
        panels.append(
            {
                "title": "Median time to close",
                "subtitle": f"{days}, by responsible",
                "rows": [
                    (row["name"], [_num(row["median_hours"])])
                    for row in requests["closed_by_responsible"]
                    if row.get("median_hours") is not None
                ],
                "series": [("Hours", SERIES_1)],
                "label": _duration,
            }
        )
    if renewals is not None:
        panels.append(
            {
                "title": "Renewals to do by agent",
                "subtitle": f"Next {renewals.get('days', 30)} days, responsible agent",
                "rows": [
                    (row["name"], [_num(row["count"])]) for row in renewals.get("by_agent") or []
                ],
                "series": [("Renewals", SERIES_1)],
                "empty": "Not available" if "due" not in renewals else "None",
            }
        )
    # Without the renewals chart the panels move up under the tiles.
    _panels(canvas, panels, MARGIN + 334 if renewals is not None else MARGIN + 122)
    _footer(canvas)


def _percent_label(value: float) -> str:
    return f"{value:,.0f}%"


def _money_label(value: float) -> str:
    return _money(value)


def _page_ccm(canvas: _Canvas, data: dict[str, Any]):
    """The CCM report: each CCM's sheets this month, and their open Bitrix deals now."""

    first, last = date.fromisoformat(data["day_from"]), date.fromisoformat(data["day_to"])
    ccm = data.get("ccm") or {}
    sheets = ccm.get("sheets") or {}
    pipeline = ccm.get("pipeline") or {}
    follow_ups = ccm.get("follow_ups") or {}
    quoted = ccm.get("quoted_not_moved") or {}
    totals = sheets.get("totals")
    month = (
        date.fromisoformat(sheets["month_from"]).strftime("%B")
        if "month_from" in sheets
        else "Month"
    )
    on = "on the day" if first == last else "on these days"

    canvas.text(MARGIN, MARGIN + 14, f"CCM report: {_days_label(first, last)}", size=16, bold=True)
    canvas.text(
        MARGIN,
        MARGIN + 28,
        f"Intakes and sales from the teams' sheets, {month} to date. Open deals, follow-ups and "
        "quotes live from Bitrix, by sales manager (the CCM); parked stages (Not interested "
        "for now, Expired & Archived) left out.",
        size=8,
        color=MUTED,
    )

    def number(part: dict, key: str) -> str:
        value = part.get(key)
        return "n/a" if value is None else f"{_num(value):,.0f}"

    conversion = (totals or {}).get("conversion")
    idle = pipeline.get("idle") or 0
    overdue = follow_ups.get("total") or 0
    _text_tiles(
        canvas,
        [
            (
                "Intakes this month",
                number(totals or {}, "intakes_month"),
                f"{_num((totals or {}).get('intakes')):,.0f} {on}" if totals else "",
                MUTED,
            ),
            (
                "Sales this month",
                number(totals or {}, "sales_month"),
                f"{_money((totals or {}).get('premium_month'))} premium" if totals else "",
                MUTED,
            ),
            (
                "Conversion this month",
                f"{conversion}%" if conversion is not None else "n/a",
                "sales / intakes" if totals else "",
                MUTED,
            ),
            ("Open deals", number(pipeline, "total"), "in Bitrix now", MUTED),
            (
                f"Idle {pipeline.get('idle_days', 7)}+ days",
                number(pipeline, "idle"),
                "open, unchanged" if "total" in pipeline else "",
                FAILED if idle else MUTED,
            ),
            (
                "Overdue follow-ups",
                number(follow_ups, "total"),
                "past their deadline" if "total" in follow_ups else "",
                FAILED if overdue else MUTED,
            ),
        ],
        MARGIN + 40,
    )

    people = sheets.get("by_ccm") or []
    unavailable = "Not available" if totals is None else "None"
    _panels(
        canvas,
        [
            {
                "title": "Intakes and sales by CCM",
                "subtitle": f"{month} to date",
                "rows": [
                    (row["name"], [_num(row["intakes_month"]), _num(row["sales_month"])])
                    for row in people
                ],
                "series": [("Intakes", SERIES_1), ("Sales", SERIES_2)],
                "empty": unavailable,
            },
            {
                "title": "Conversion by CCM",
                "subtitle": f"{month} to date, sales / intakes",
                "rows": [
                    (row["name"], [_num(row["conversion"])])
                    for row in people
                    if row.get("conversion") is not None
                ],
                "series": [("Conversion", SERIES_1)],
                "empty": unavailable,
                "label": _percent_label,
            },
            {
                "title": "Premium by CCM",
                "subtitle": f"{month} to date",
                "rows": [
                    (row["name"], [_num(row["premium_month"])])
                    for row in sorted(people, key=lambda r: -_num(r["premium_month"]))
                    if _num(row["premium_month"])
                ],
                "series": [("Premium", SERIES_2)],
                "empty": unavailable,
                "label": _money_label,
            },
        ],
        MARGIN + 122,
    )
    _panels(
        canvas,
        [
            {
                "title": "Open deals by sales manager",
                "subtitle": "Now",
                "rows": [
                    (row["name"], [_num(row["count"]), _num(row["idle"])])
                    for row in pipeline.get("by_person") or []
                ],
                "series": [
                    ("Open", SERIES_1),
                    (f"Idle {pipeline.get('idle_days', 7)}+ days", SERIES_2),
                ],
                "empty": "Not available" if "total" not in pipeline else "None",
            },
            {
                "title": "Overdue follow-ups",
                "subtitle": "Now, by responsible",
                "rows": [
                    (row["name"], [_num(row["count"])]) for row in follow_ups.get("by_person") or []
                ],
                "series": [("Overdue", FAILED)],
                "empty": "Not available" if "total" not in follow_ups else "None",
            },
            {
                "title": "Quoted, not moved to Quoted",
                "subtitle": "Now, by sales manager",
                "rows": [
                    (row["name"], [_num(row["count"])]) for row in quoted.get("by_person") or []
                ],
                "series": [("Deals", SERIES_1)],
                "empty": "Not available" if "total" not in quoted else "None",
            },
        ],
    )
    _footer(canvas)


# What each page needs: the summarized days, then requests now and renewals.
PAGE_ONE_SECTIONS = ("intakes", "sales", "quoted", "canceled", "service_requests")
PAGE_TWO_SECTIONS = ("service_requests", "renewals")


def render_pdf(data: dict[str, Any]) -> bytes:
    """Landscape pages for the summary (or the asked part): the summarized days, then
    requests now and renewals to do, each page only when it has something to show."""

    document = pymupdf.open()
    if "ccm" in data:
        _page_ccm(_Canvas(document.new_page(width=WIDTH, height=HEIGHT)), data)
    if any(key in data for key in PAGE_ONE_SECTIONS):
        _page_one(_Canvas(document.new_page(width=WIDTH, height=HEIGHT)), data)
    if any(key in data for key in PAGE_TWO_SECTIONS):
        _page_two(_Canvas(document.new_page(width=WIDTH, height=HEIGHT)), data)
    content = document.tobytes(deflate=True, garbage=3)
    document.close()
    return content


def render_png(pdf: bytes, dpi: int = PNG_DPI) -> bytes:
    """The PDF's pages one under the other as one PNG, for the chat preview."""

    with pymupdf.open(stream=pdf, filetype="pdf") as document, pymupdf.open() as sheet:
        tall = sheet.new_page(width=WIDTH, height=sum(page.rect.height for page in document))
        y = 0.0
        for n, page in enumerate(document):
            if n:
                # A hairline between the pages.
                tall.draw_line((MARGIN, y), (WIDTH - MARGIN, y), color=GRID, width=0.75)
            tall.show_pdf_page(pymupdf.Rect(0, y, WIDTH, y + page.rect.height), document, n)
            y += page.rect.height
        return tall.get_pixmap(dpi=dpi, alpha=False).tobytes("png")
