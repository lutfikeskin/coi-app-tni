"""The daily summary as a one-page PDF with charts, and a PNG of that page.

Input is the ``daily_summary`` tool's data as JSON (with ``with_trend``): dates as
ISO strings and money as decimal strings. The page is landscape A4, drawn with
PyMuPDF's vector primitives and its built-in Helvetica, so it needs no browser,
font files or chart library. Text Helvetica cannot draw (outside Latin-1) is
replaced, never dropped silently into a crash.

Layout, top to bottom: the headline numbers, each beside the average of the
other weekdays in the window; one bar chart per measure over the 7 days, with
the summarized days dark and the rest light; then the week per CCM (intakes and
sales), quotes per agent over the week, and the day's requests by subject.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import pymupdf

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
)
TRENDS = (
    ("intakes", "Intakes"),
    ("sales", "Sales"),
    ("quoted", "Quoted"),
    ("canceled", "Canceled policies"),
    ("requests", "Requests opened"),
)


def _tiles(canvas: _Canvas, data: dict, rows: list[dict], chosen: set[str], top: float):
    gap = 10
    width = (WIDTH - 2 * MARGIN - gap * (len(TILES) - 1)) / len(TILES)
    single = len(chosen) == 1
    for n, (key, label, money) in enumerate(TILES):
        x = MARGIN + n * (width + gap)
        canvas.rect(x, top, x + width, top + 62, TILE, radius=0.08)
        canvas.text(x + 10, top + 16, label, size=8.5, color=SECONDARY)
        value = _section_total(data, key)
        shown = "n/a" if value is None else (_money(value) if money else f"{_num(value):,.0f}")
        canvas.text(x + 10, top + 40, shown, size=20, bold=True)
        average = _weekday_average(rows, key, chosen) if single else None
        if average is not None:
            text = _money(average) if money else f"{average:,.1f}"
            canvas.text(x + 10, top + 54, f"Other weekdays avg {text}", size=7.5, color=MUTED)


def _trend_charts(canvas: _Canvas, rows: list[dict], chosen: set[str], top: float):
    gap = 18
    width = (WIDTH - 2 * MARGIN - gap * (len(TRENDS) - 1)) / len(TRENDS)
    plot_top, base = top + 30, top + 172
    for n, (key, label) in enumerate(TRENDS):
        x = MARGIN + n * (width + gap)
        canvas.text(x, top + 10, label, size=9, bold=True)
        canvas.text(x, top + 21, "Last 7 days", size=7.5, color=MUTED)
        values = [row.get(key) for row in rows]
        if all(value is None for value in values):
            canvas.text(x, base - 40, "Not available", size=8, color=MUTED)
            continue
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
                canvas.bar_up(
                    x0, x1, base, base - height, SERIES_1 if highlighted else SERIES_1_LIGHT
                )
                # Selective labels: the highlighted days and the week's peak.
                if highlighted or _num(value) == peak:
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
            canvas.text(
                (x0 + x1) / 2, base + 18, str(day.day), size=6.5, color=MUTED, align="center"
            )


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
    label_room = 92
    left = x + label_room
    room = width - label_room - 34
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
            canvas.text(end + 3, y0 + thickness - 1.5, f"{value:,.0f}", size=7, color=SECONDARY)
        y += row_height
    if len(rows) > TOP_LIMIT:
        canvas.text(left, y + 8, f"and {len(rows) - TOP_LIMIT} more", size=7, color=MUTED)


def render_pdf(data: dict[str, Any]) -> bytes:
    """One landscape page for the summary's data (with its ``trend``)."""

    trend = data.get("trend") or {}
    rows = trend.get("days") or []
    first, last = date.fromisoformat(data["day_from"]), date.fromisoformat(data["day_to"])
    chosen = {(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)}
    document = pymupdf.open()
    page = document.new_page(width=WIDTH, height=HEIGHT)
    canvas = _Canvas(page)

    canvas.text(
        MARGIN, MARGIN + 14, f"Daily summary: {_days_label(first, last)}", size=16, bold=True
    )
    stamp = data.get("sheets_copied_at")
    note = "Intakes and sales from the teams' sheets"
    if stamp:
        # Eastern time, as the tool's JSON writes it.
        moment = datetime.fromisoformat(str(stamp))
        shown = moment.strftime("%b %d, %I:%M %p").replace(" 0", " ")
        note += f" as of {shown} ET"
    canvas.text(MARGIN, MARGIN + 28, note + "; the rest live from Bitrix.", size=8, color=MUTED)

    _tiles(canvas, data, rows, chosen, MARGIN + 40)
    if rows:
        _trend_charts(canvas, rows, chosen, MARGIN + 122)

    panels_top = MARGIN + 334
    gap = 26
    width = (WIDTH - 2 * MARGIN - 2 * gap) / 3
    ccm_rows = [
        (row["name"], [_num(row.get("intakes")), _num(row.get("sales"))])
        for row in trend.get("by_ccm") or []
    ]
    _bars(
        canvas,
        MARGIN,
        panels_top,
        width,
        "By CCM",
        "Last 7 days, from the sheets",
        ccm_rows,
        [("Intakes", SERIES_1), ("Sales", SERIES_2)],
        empty="Not available" if trend.get("by_ccm") is None else "None",
    )
    agent_rows = [(row["name"], [_num(row["count"])]) for row in trend.get("quotes_by_agent") or []]
    _bars(
        canvas,
        MARGIN + width + gap,
        panels_top,
        width,
        "Quotes by agent",
        "Last 7 days, responsible agent",
        agent_rows,
        [("Quotes", SERIES_1)],
        empty="Not available" if trend.get("quotes_by_agent") is None else "None",
    )
    requests = data.get("service_requests") or {}
    subject_rows = [
        (row["name"], [_num(row["count"])]) for row in requests.get("opened_by_subject") or []
    ]
    _bars(
        canvas,
        MARGIN + 2 * (width + gap),
        panels_top,
        width,
        "Requests opened by subject",
        _days_label(first, last),
        subject_rows,
        [("Requests", SERIES_1)],
        empty="Not available" if "opened" not in requests else "None",
    )
    canvas.text(
        WIDTH - MARGIN,
        HEIGHT - MARGIN + 10,
        "TNI Assistant",
        size=7,
        color=MUTED,
        align="right",
    )
    content = document.tobytes(deflate=True, garbage=3)
    document.close()
    return content


def render_png(pdf: bytes, dpi: int = PNG_DPI) -> bytes:
    """The PDF's first page as a PNG, for the chat preview."""

    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return document[0].get_pixmap(dpi=dpi, alpha=False).tobytes("png")
