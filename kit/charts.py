"""Charts for the analyst's pages, as inline SVG drawn here: no chart library, no JavaScript, no network.

Charts are presentation, so they are not in the analysis script: an optional `page.json` beside the script lists
them, each drawing one of the answer's tables (so every number a chart shows is one the script produced):

    {"charts": [{"table": "Change by division", "kind": "barh", "y": "change", "title": "RWA change"}]}

`kit page` (and `kit run`, at its end) reads it with `read_spec` and draws each chart with `svg`.

The closed environment has no chart package to rely on and a page must open offline, so the kit draws the three
kinds an analysis needs: `bar` (categories across), `barh` (long category names, ranked lists) and `line` (dates or
ordered steps). Several y columns give grouped bars or several lines with a legend. Hovering a bar or point shows
its exact value (SVG <title>); the axis shows rounded ticks (1.2M). The colours are Material's, readable in light
and dark themes.
"""
from __future__ import annotations

import json
import math
from html import escape
from pathlib import Path

KINDS = ("bar", "barh", "line")
SPEC = "page.json"
KEYS = {"table", "kind", "x", "y", "title"}
MAX_BARS, MAX_POINTS = 60, 1000
HOW = ('page.json: {"charts": [{"table": "<an answer table\'s title>", "kind": "bar|barh|line", '
       '"x": "<category column>", "y": "<number column>" or [...], "title": "<optional>"}]}')


class ChartError(ValueError):
    """A chart that cannot be drawn, in words the agent can act on."""


def read_spec(folder: Path) -> tuple[list[dict], list[str]]:
    """The charts page.json asks for, and what is wrong with the file itself (not with each chart)."""
    path = Path(folder) / SPEC
    if not path.is_file():
        return [], []
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [], [f"{SPEC} is not valid JSON ({e}). Write {HOW}."]
    charts = spec.get("charts") if isinstance(spec, dict) else None
    if not isinstance(charts, list) or set(spec) - {"charts"}:
        return [], [f"{SPEC} must hold one key, charts, a list. Write {HOW}."]
    return charts, []


def prepare(chart, tables: dict) -> tuple[str, str, list[str], dict[str, list[float | None]]]:
    """One chart of page.json against the answer's tables ({title: DataFrame}): its title, kind, labels and
    series, or a ChartError saying exactly what to change."""
    import pandas as pd
    if not isinstance(chart, dict) or "table" not in chart or set(chart) - KEYS:
        raise ChartError(f"each chart is an object with table, and optionally kind, x, y, title. Write {HOW}.")
    name, kind = str(chart["table"]), chart.get("kind", "bar")
    if name not in tables:
        raise ChartError(f"no answer table {name!r}; the answer's tables are: {', '.join(tables) or 'none'} "
                         "(a chart draws a table passed to answer(tables=...)).")
    if kind not in KINDS:
        raise ChartError(f"kind {kind!r} is not one of {', '.join(KINDS)}.")
    data = tables[name]
    x = str(chart.get("x") or data.columns[0])
    y = chart.get("y") or [c for c in data.columns if c != x and pd.api.types.is_numeric_dtype(data[c])]
    y = [str(c) for c in ([y] if isinstance(y, str) else y)]
    missing = [c for c in [x, *y] if c not in data.columns]
    if missing or not y:
        raise ChartError(f"table {name!r} has no column {', '.join(missing) or 'with numbers to draw'}; its "
                         f"columns are {', '.join(map(str, data.columns))}.")
    text = [c for c in y if not pd.api.types.is_numeric_dtype(data[c])]
    if text:
        raise ChartError(f"y column {', '.join(text)} of {name!r} does not hold numbers.")
    limit = MAX_POINTS if kind == "line" else MAX_BARS
    if len(data) > limit:
        raise ChartError(f"{name!r} has {len(data):,} rows, more than {limit} {'points' if kind == 'line' else 'bars'}"
                         ": answer with a shorter table (the top rows, or aggregated) for the chart.")
    series = {c: [None if pd.isna(v) else float(v) for v in data[c]] for c in y}
    return str(chart.get("title") or name), kind, [str(v) for v in data[x]], series
PALETTE = ["#1a73e8", "#e8710a", "#188038", "#d93025", "#9334e6", "#12b5cb", "#f9ab00", "#5f6368"]
WIDTH, HEIGHT = 760, 360
LABEL = 36                  # longest category name a horizontal bar chart shows in full
FONT = 'font-family="Roboto, \'Segoe UI\', system-ui, sans-serif"'


def svg(kind: str, labels: list[str], series: dict[str, list[float | None]], title: str = "") -> str:
    """One chart. `labels` are the categories (x), `series` the y columns by name, one value per label."""
    if kind not in KINDS:
        raise ValueError(f"chart kind {kind!r}: use one of {', '.join(KINDS)}")
    values = [v for vs in series.values() for v in vs if v is not None] or [0.0]
    if kind == "line":                     # a line shows movement: its axis fits the data (bars must start at 0)
        lo, hi = min(values), max(values)
        pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1
        lo, hi = lo - pad, hi + pad
    else:
        lo, hi = min(values + [0.0]), max(values + [0.0])
    ticks = nice_ticks(lo, hi)
    legend, rows = _legend(list(series)) if len(series) > 1 else ("", 0)
    top = 16 + 22 * rows
    if kind == "barh":                     # as tall as its bars need: thin bars for a long list, not fat ones for few
        height = top + 40 + len(labels) * (18 + 10 * len(series))
        body = _hbars([str(x) for x in labels], series, ticks, top, height)
    else:
        height = HEIGHT
        body = (_bars if kind == "bar" else _lines)([str(x) for x in labels], series, ticks, top=top)
    return (f'<div class="chart-wrap"><svg class="chart" viewBox="0 0 {WIDTH} {height}" role="img" aria-label="{escape(title)}" '
            f'xmlns="http://www.w3.org/2000/svg" {FONT} font-size="12">{legend}{body}</svg></div>')


# ---------------------------------------------------------------- scales and labels

def nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    """Round axis values covering lo..hi: steps of 1, 2 or 5 times a power of ten."""
    if hi == lo:
        hi = lo + 1
    raw = (hi - lo) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 5, 10) if m * power >= raw)
    start = math.floor(lo / step) * step
    ticks, t = [], start
    while t < hi + step * 0.999:
        ticks.append(round(t, 10))
        t += step
    return ticks


UNITS = ((1e9, 1e9, "B"), (1e6, 1e6, "M"), (1e4, 1e3, "K"))     # K from 10,000: 9,500 stays 9,500


def short(v: float) -> str:
    """A number on its own, shortened: 1,250 / 12.5K / 3.4M / 1.05B / 0."""
    a = abs(v)
    for at, size, unit in UNITS:
        if a >= at:
            return f"{v / size:,.2f}".rstrip("0").rstrip(".") + unit
    return f"{v:,.0f}" if a >= 10 or v == int(v) else f"{v:,.2g}"


def tick_labels(ticks: list[float]) -> list[str]:
    """An axis's labels: each shortened on its own (0, 500K, 1M), unless two would then read the same (10,001 and
    10,002 both "10K"): then in a unit no bigger than the step, with the decimals the step needs (10,001; 1,250.5K)."""
    texts = [short(t) for t in ticks]
    if len(set(texts)) == len(texts):
        return texts
    gap = min(abs(b - a) for a, b in zip(ticks, ticks[1:]))
    size, unit = next(((size, unit) for _, size, unit in UNITS if size <= gap), (1, ""))   # a unit the step shows in
    decimals = max(0, -math.floor(math.log10(gap / size) + 1e-9))
    return ["0" if t == 0 else f"{t / size:,.{decimals}f}" + unit for t in ticks]


def text_width(text: str) -> float:
    """Roughly how wide a label is at 12px (a little wide on purpose: a gap is better than an overlap)."""
    return 6.8 * len(text)


def full(v: float | None) -> str:
    """The exact value on hover."""
    if v is None:
        return "no value"
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.4g}" if abs(v) < 1 else f"{v:,.2f}"


def _cut(text: str, n: int) -> str:
    """Shortened in the middle, so names that differ only at the end ("... 2024", "... 2025") stay apart."""
    if len(text) <= n:
        return text
    tail = (n - 1) * 2 // 5
    return text[: n - 1 - tail] + "…" + text[len(text) - tail:]


def _label(text: str, n: int) -> str:
    """A label's text, cut to n characters; a cut one shows its full name on hover."""
    cut = _cut(text, n)
    return escape(cut) + (f"<title>{escape(text)}</title>" if cut != text else "")


def _legend(names: list[str]) -> tuple[str, int]:
    """Coloured keys, wrapped onto as many rows as they need; the rows count sets the plot's top."""
    out, x, row = [], 56, 0
    for i, name in enumerate(names):
        text = _cut(name, 24)
        width = 30 + text_width(text)
        if x + width > WIDTH - 16 and x > 56:
            x, row = 56, row + 1
        y = 10 + 22 * row
        out.append(f'<rect x="{x}" y="{y}" width="12" height="12" rx="2" fill="{PALETTE[i % len(PALETTE)]}"/>'
                   f'<text x="{x + 18}" y="{y + 10}" class="ink">{_label(name, 24)}</text>')
        x += width
    return "".join(out), row + 1


def _y_axis(ticks, y_of, left, right) -> str:
    out = []
    for t, text in zip(ticks, tick_labels(ticks)):
        y = y_of(t)
        out.append(f'<line x1="{left}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" class="{"zero" if t == 0 else "grid"}"/>'
                   f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" class="muted">{text}</text>')
    return "".join(out)


# ---------------------------------------------------------------- the three kinds

SLANT = math.radians(40)    # rotated category labels are slanted this much
ROW = 15                    # least distance between two labels, across their baselines


def _frame(labels, ticks, top, slots: float, first: float, line: bool):
    """The plot area and which category labels to show, so no two touch and none leaves the picture.
    `slots` is how many label positions share the width (bars: one per bar; a line: n - 1 gaps), `first` where the
    first label sits from the plot's left edge, as a share of one slot. Labels are slanted when they do not fit
    flat (on a line only when they are long: dates stay flat and are thinned instead); then every k-th is shown."""
    texts = [_cut(x, 18) for x in labels]
    widest = max((text_width(t) for t in texts), default=6)
    gauge = 16 + max(text_width(t) for t in tick_labels(ticks))
    left = gauge
    spacing = (WIDTH - 16 - left) / max(slots, 1)
    rotate = (widest + 10 > spacing) and (not line or max(len(x) for x in labels) > 12) if labels else False
    if rotate:      # a slanted label runs down and to the left of its point: make room for the first one
        left = max(gauge, widest * math.cos(SLANT) + 8 - first * spacing)
        spacing = (WIDTH - 16 - left) / max(slots, 1)
        every = max(1, math.ceil(ROW / (spacing * math.sin(SLANT))))
        bottom = 22 + widest * math.sin(SLANT) + 6
    else:
        every = max(1, math.ceil((widest + 12) / spacing))
        bottom = 30
    plot = (left, top, WIDTH - 16, HEIGHT - bottom)
    lo, hi = ticks[0], ticks[-1]
    y_of = lambda v: plot[3] - (v - lo) / (hi - lo) * (plot[3] - plot[1])
    n = len(labels)
    if line and n > 1:      # evenly spread, first and last always shown
        k = max(2, (n - 1) // every + 1)
        shown = sorted({round(j * (n - 1) / (k - 1)) for j in range(k)})
    else:
        shown = list(range(0, n, every))
    return plot, y_of, rotate, set(shown)


def _x_label(x, y, text, rotate):
    if rotate:
        return (f'<text transform="translate({x:.1f},{y + 16}) rotate(-40)" text-anchor="end" class="muted">'
                f'{_label(text, 18)}</text>')
    half = text_width(_cut(text, 18)) / 2
    x = min(max(x, half + 2), WIDTH - half - 2)          # the first and last stay inside the picture
    return f'<text x="{x:.1f}" y="{y + 20}" text-anchor="middle" class="muted">{_label(text, 18)}</text>'


def _bars(labels, series, ticks, top):
    (left, top_, right, bottom), y_of, rotate, shown = _frame(labels, ticks, top, len(labels), 0.5, line=False)
    out = [_y_axis(ticks, y_of, left, right)]
    band = (right - left) / max(len(labels), 1)
    width = band * 0.72 / len(series)
    for i, label in enumerate(labels):
        x0 = left + band * i + band * 0.14
        for j, (name, vs) in enumerate(series.items()):
            v = vs[i]
            if v is None:
                continue
            y, base = y_of(v), y_of(max(ticks[0], 0) if ticks[0] > 0 else 0)
            out.append(f'<rect class="mark" x="{x0 + j * width:.1f}" y="{min(y, base):.1f}" width="{width - 2:.1f}" '
                       f'height="{abs(base - y):.1f}" rx="2" fill="{PALETTE[j % len(PALETTE)]}">'
                       f'<title>{escape(label)} · {escape(name)}: {full(v)}</title></rect>')
        if i in shown:
            out.append(_x_label(left + band * (i + 0.5), bottom, label, rotate))
    return "".join(out)


def _hbars(labels, series, ticks, top, height):
    left = 24 + 7 * min(max((len(x) for x in labels), default=1), LABEL)
    right, bottom = WIDTH - 24, height - 28
    lo, hi = ticks[0], ticks[-1]
    x_of = lambda v: left + (v - lo) / (hi - lo) * (right - left)
    out = []
    for t, text in zip(ticks, tick_labels(ticks)):
        x = x_of(t)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top}" y2="{bottom}" class="{"zero" if t == 0 else "grid"}"/>'
                   f'<text x="{x:.1f}" y="{bottom + 18}" text-anchor="middle" class="muted">{text}</text>')
    band = (bottom - top) / max(len(labels), 1)
    height = band * 0.72 / len(series)
    base = x_of(0 if lo <= 0 else lo)
    for i, label in enumerate(labels):
        y0 = top + band * i + band * 0.14
        out.append(f'<text x="{left - 8}" y="{top + band * (i + 0.5) + 4:.1f}" text-anchor="end" class="ink">'
                   f'{_label(label, LABEL)}</text>')
        for j, (name, vs) in enumerate(series.items()):
            v = vs[i]
            if v is None:
                continue
            x = x_of(v)
            out.append(f'<rect class="mark" x="{min(x, base):.1f}" y="{y0 + j * height:.1f}" width="{abs(x - base):.1f}" '
                       f'height="{height - 2:.1f}" rx="2" fill="{PALETTE[j % len(PALETTE)]}">'
                       f'<title>{escape(label)} · {escape(name)}: {full(v)}</title></rect>')
    return "".join(out)


def _lines(labels, series, ticks, top):
    n = len(labels)
    (left, top_, right, bottom), y_of, rotate, shown = _frame(labels, ticks, top, max(n - 1, 1), 0, line=True)
    out = [_y_axis(ticks, y_of, left, right)]
    x_of = lambda i: left + 12 + (right - left - 24) * (i / (n - 1) if n > 1 else 0.5)
    for i, label in enumerate(labels):
        if i in shown:
            out.append(_x_label(x_of(i), bottom, label, rotate))
    for j, (name, vs) in enumerate(series.items()):
        colour = PALETTE[j % len(PALETTE)]
        points = [(x_of(i), y_of(v)) for i, v in enumerate(vs) if v is not None]
        if len(points) > 1:
            out.append(f'<polyline fill="none" stroke="{colour}" stroke-width="2.5" stroke-linejoin="round" '
                       f'points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in points)}"/>')
        for i, v in enumerate(vs):
            if v is not None:
                out.append(f'<circle class="mark" cx="{x_of(i):.1f}" cy="{y_of(v):.1f}" r="{4 if n <= 40 else 2.5}" '
                           f'fill="{colour}"><title>{escape(labels[i])} · {escape(name)}: {full(v)}</title></circle>')
    return "".join(out)
