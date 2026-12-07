"""Charts for the analyst's pages, as inline SVG drawn here: no chart library, no JavaScript, no network.

Charts are presentation, so they are not in the analysis script: an optional `page.json` beside the script lists
them, each drawing one of the answer's tables (so every number a chart shows is one the script produced):

    {"charts": [{"table": "Change by division", "kind": "barh", "y": "change", "title": "RWA change"}]}

`kit page` (and `kit run`, at its end) reads it with `read_spec` and draws each chart with `svg`.

The closed environment has no chart package to rely on and a page must open offline, so the kit draws the kinds an
analysis needs: `bar` (categories across), `barh` (long category names, ranked lists), `line` (dates or ordered
steps) and `pie` (shares of one total, a few slices). Several y columns give grouped bars (or stacked ones with
`"stacked": true`) or several lines with a legend. Hovering a bar, slice or point shows its exact value (SVG
<title>); on a long line, a crosshair shows every series at the date under the mouse, and clicking a legend key
hides or shows its series (the page's own small script; no library). The axis shows rounded ticks (1.2M). The
colours are Claude's warm palette (clay first), readable in light and dark themes.
"""
from __future__ import annotations

import json
import math
from html import escape
from pathlib import Path

KINDS = ("bar", "barh", "line", "pie")
SPEC = "page.json"
KEYS = {"table", "kind", "x", "y", "title", "stacked"}
MAX_BARS, MAX_POINTS, MAX_SERIES, MAX_SLICES = 60, 5000, 12, 8   # MAX_SERIES: past it two series share a colour
DOTS = 60                   # a line gets a hover dot per point up to this many; longer ones use the crosshair
HOW = ('page.json: {"charts": [{"table": "<an answer table\'s title>", "kind": "bar|barh|line|pie", '
       '"x": "<category column>", "y": "<number column>" or [...], "stacked": true (bar, barh), "title": "<optional>"}]}')


def hint(tables: list[str]) -> str:
    """Said whenever a page has tables but no chart: the agent learns how to add one at the moment it matters,
    instead of drawing a chart itself from the result files (which it may not read)."""
    first = tables[0] if tables else "<an answer table's title>"
    return ("No chart on the page. If one helps (values by category or over dates), or the analyst asked for it: "
            f'write page.json beside the script, e.g. {{"charts": [{{"table": "{first}", "kind": "line", "x": '
            '"as_of_date"}]} (kind: line for dates; bar or barh for categories, with "stacked": true for parts of a '
            'whole; pie for shares of one positive total, at most 8 slices; "y": a number column or a list, default '
            "all; at most 12 series), then the kit's `page` command redraws answer.html from this run without "
            "running anything. Never draw a chart yourself.")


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


def prepare(chart, tables: dict) -> tuple[str, str, list[str], dict[str, list[float | None]], bool]:
    """One chart of page.json against the answer's tables ({title: DataFrame}): its title, kind, labels, series
    and whether bars are stacked, or a ChartError saying exactly what to change."""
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
    limit = {"line": MAX_POINTS, "pie": MAX_SLICES}.get(kind, MAX_BARS)
    if len(data) > limit:
        what = {"line": "points", "pie": "slices"}.get(kind, "bars")
        raise ChartError(f"{name!r} has {len(data):,} rows, more than {limit} {what}: answer with a shorter table "
                         "(the top rows, the rest as one \"Other\" row, or aggregated) for the chart.")
    stacked = bool(chart.get("stacked"))
    if stacked and kind not in ("bar", "barh"):
        raise ChartError('"stacked" is for bar and barh charts.')
    if kind == "pie":
        if not chart.get("y"):
            y = y[:1]                                      # no "y": the table's first number column (the amounts)
        if len(y) != 1:
            raise ChartError(f'a pie shows one number column: name it in "y" (one of {", ".join(y)}).')
        values = data[y[0]].dropna()
        if (values < 0).any() or values.sum() <= 0:
            raise ChartError(f"{name!r} has negative values or no total in {y[0]!r}: a pie shows shares of a "
                             "positive total; use a bar chart.")
    if len(y) > MAX_SERIES:
        raise ChartError(f"{name!r} would draw {len(y)} series, more than {MAX_SERIES} (two would share a colour): "
                         'chart the largest ones (name them in "y") or answer with a shorter table for the chart.')
    series = {c: [None if pd.isna(v) else float(v) for v in data[c]] for c in y}
    return str(chart.get("title") or name), kind, [str(v) for v in data[x]], series, stacked
PALETTE = ["#d97757", "#6a9bcc", "#788c5d", "#c46686", "#e0a44d", "#4f8c8a", "#8a6bb5", "#9b5338", "#3f6fa8",
           "#8a877e", "#d4a27f", "#2f6b54"]   # Claude's warm palette, clay first: one distinct colour per series
                                              # (hue, or lightness where hues are near), readable light and dark
WIDTH, HEIGHT = 760, 360
LABEL = 36                  # longest category name a horizontal bar chart shows in full
FONT = 'font-family="ui-sans-serif, system-ui, -apple-system, \'Segoe UI\', Roboto, sans-serif"'


def svg(kind: str, labels: list[str], series: dict[str, list[float | None]], title: str = "",
        stacked: bool = False) -> str:
    """One chart. `labels` are the categories (x), `series` the y columns by name, one value per label."""
    if kind not in KINDS:
        raise ValueError(f"chart kind {kind!r}: use one of {', '.join(KINDS)}")
    if kind == "pie":
        if len(series) != 1:
            raise ValueError("a pie shows one series")
        return _pie(labels, next(iter(series.values())), next(iter(series)), title)
    values = [v for vs in series.values() for v in vs if v is not None] or [0.0]
    if stacked:                             # the axis covers each category's stacked total, up and down
        values = [sum(max(vs[i] or 0, 0) for vs in series.values()) for i in range(len(labels))] + \
                 [sum(min(vs[i] or 0, 0) for vs in series.values()) for i in range(len(labels))] + [0.0]
    if kind == "line":                     # a line shows movement: its axis fits the data (bars must start at 0)
        lo, hi = min(values), max(values)
        pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1
        lo = max(0.0, lo - pad) if lo >= 0 else lo - pad    # never below zero when every value is 0 or more
        hi = hi + pad
    else:
        lo, hi = min(values + [0.0]), max(values + [0.0])
    ticks = nice_ticks(lo, hi)
    legend, rows = _legend(list(series)) if len(series) > 1 else ("", 0)
    top = 16 + 22 * rows
    data = ""
    if kind == "barh":                     # as tall as its bars need: thin bars for a long list, not fat ones for few
        height = top + 40 + len(labels) * (18 + (10 if stacked else 10 * len(series)))
        body = _hbars([str(x) for x in labels], series, ticks, top, height, stacked)
    elif kind == "bar":
        height = HEIGHT
        body = _bars([str(x) for x in labels], series, ticks, top, stacked)
    else:
        height = HEIGHT
        body, data = _lines([str(x) for x in labels], series, ticks, top=top)
    return (f'<div class="chart-wrap"{data}><svg class="chart" viewBox="0 0 {WIDTH} {height}" role="img" '
            f'aria-label="{escape(title)}" xmlns="http://www.w3.org/2000/svg" {FONT} font-size="12">{legend}{body}'
            '</svg></div>')


# ---------------------------------------------------------------- scales and labels

def nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    """Round axis values covering lo..hi: steps of 1, 2, 2.5 or 5 times a power of ten (2.5 keeps a 98K top
    at 100K or 125K rather than 150K)."""
    if hi == lo:
        hi = lo + 1
    raw = (hi - lo) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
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
        out.append(f'<g class="key" data-s="{i}"><rect x="{x}" y="{y}" width="12" height="12" rx="2" '
                   f'fill="{PALETTE[i % len(PALETTE)]}"/><text x="{x + 18}" y="{y + 10}" class="ink">'
                   f'{_label(name, 24)}</text></g>')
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


def _bars(labels, series, ticks, top, stacked=False):
    (left, top_, right, bottom), y_of, rotate, shown = _frame(labels, ticks, top, len(labels), 0.5, line=False)
    out = [_y_axis(ticks, y_of, left, right)]
    band = (right - left) / max(len(labels), 1)
    width = band * 0.72 / (1 if stacked else len(series))
    for i, label in enumerate(labels):
        x0 = left + band * i + band * 0.14
        up = down = 0.0                                   # stacked: where the next segment starts, each way
        for j, (name, vs) in enumerate(series.items()):
            v = vs[i]
            if v is None:
                continue
            if stacked:
                start = up if v >= 0 else down
                end = start + v
                up, down = (end, down) if v >= 0 else (up, end)
                y, base, x = y_of(end), y_of(start), x0
            else:
                y, base, x = y_of(v), y_of(max(ticks[0], 0) if ticks[0] > 0 else 0), x0 + j * width
            out.append(f'<rect class="mark" data-s="{j}" x="{x:.1f}" y="{min(y, base):.1f}" width="{width - 2:.1f}" '
                       f'height="{abs(base - y):.1f}" rx="2" fill="{PALETTE[j % len(PALETTE)]}">'
                       f'<title>{escape(label)} · {escape(name)}: {full(v)}</title></rect>')
        if i in shown:
            out.append(_x_label(left + band * (i + 0.5), bottom, label, rotate))
    return "".join(out)


def _hbars(labels, series, ticks, top, height, stacked=False):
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
    height = band * 0.72 / (1 if stacked else len(series))
    zero = x_of(0 if lo <= 0 else lo)
    for i, label in enumerate(labels):
        y0 = top + band * i + band * 0.14
        out.append(f'<text x="{left - 8}" y="{top + band * (i + 0.5) + 4:.1f}" text-anchor="end" class="ink">'
                   f'{_label(label, LABEL)}</text>')
        right_end = left_end = 0.0
        for j, (name, vs) in enumerate(series.items()):
            v = vs[i]
            if v is None:
                continue
            if stacked:
                start = right_end if v >= 0 else left_end
                end = start + v
                right_end, left_end = (end, left_end) if v >= 0 else (right_end, end)
                x, base, y = x_of(end), x_of(start), y0
            else:
                x, base, y = x_of(v), zero, y0 + j * height
            out.append(f'<rect class="mark" data-s="{j}" x="{min(x, base):.1f}" y="{y:.1f}" width="{abs(x - base):.1f}" '
                       f'height="{height - 2:.1f}" rx="2" fill="{PALETTE[j % len(PALETTE)]}">'
                       f'<title>{escape(label)} · {escape(name)}: {full(v)}</title></rect>')
    return "".join(out)


def _pie(labels: list[str], values: list[float | None], name: str, title: str) -> str:
    """Shares of one positive total: a ring with the legend beside it, each key with its share; hovering a slice
    shows its value and share. At most MAX_SLICES slices, so every colour and label stays apart."""
    pairs = [(label, v) for label, v in zip(labels, values) if v]
    total = sum(v for _, v in pairs) or 1.0
    cx, cy, r, inner = 190, 180, 140, 80
    out, angle = [], -math.pi / 2
    for j, (label, v) in enumerate(pairs):
        share = v / total
        tip = f"<title>{escape(label)} · {escape(name)}: {full(v)} ({share:.1%})</title>"
        colour = PALETTE[j % len(PALETTE)]
        if share >= 0.9999:                           # one slice: a whole ring (an arc cannot close on itself)
            out.append(f'<circle class="mark" data-s="{j}" cx="{cx}" cy="{cy}" r="{(r + inner) / 2}" fill="none" '
                       f'stroke="{colour}" stroke-width="{r - inner}">{tip}</circle>')
            break
        end = angle + share * 2 * math.pi
        big = 1 if share > 0.5 else 0
        p = lambda a, rad: (cx + rad * math.cos(a), cy + rad * math.sin(a))
        (x1, y1), (x2, y2), (x3, y3), (x4, y4) = p(angle, r), p(end, r), p(end, inner), p(angle, inner)
        out.append(f'<path class="mark" data-s="{j}" fill="{colour}" d="M{x1:.1f},{y1:.1f} A{r},{r} 0 {big} 1 '
                   f'{x2:.1f},{y2:.1f} L{x3:.1f},{y3:.1f} A{inner},{inner} 0 {big} 0 {x4:.1f},{y4:.1f} Z">{tip}</path>')
        angle = end
    for j, (label, v) in enumerate(pairs):
        y = 60 + j * 30
        out.append(f'<g class="key" data-s="{j}"><rect x="380" y="{y}" width="14" height="14" rx="2" '
                   f'fill="{PALETTE[j % len(PALETTE)]}"/><text x="402" y="{y + 12}" class="ink">'
                   f'{_label(label, 30)}</text><text x="{WIDTH - 24}" y="{y + 12}" text-anchor="end" class="muted">'
                   f'{v / total:.1%}</text></g>')
    out.append(f'<text x="{cx}" y="{cy + 5}" text-anchor="middle" class="ink">{escape(short(total))}</text>')
    return (f'<div class="chart-wrap"><svg class="chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
            f'aria-label="{escape(title)}" xmlns="http://www.w3.org/2000/svg" {FONT} font-size="12">{"".join(out)}'
            '</svg></div>')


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
            out.append(f'<polyline data-s="{j}" fill="none" stroke="{colour}" stroke-width="2.5" '
                       f'stroke-linejoin="round" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in points)}"/>')
        if n <= DOTS:                                     # a dot per point to hover; long lines use the crosshair
            for i, v in enumerate(vs):
                if v is not None:
                    out.append(f'<circle class="mark" data-s="{j}" cx="{x_of(i):.1f}" cy="{y_of(v):.1f}" '
                               f'r="{4 if n <= 40 else 2.5}" fill="{colour}"><title>{escape(labels[i])} · '
                               f'{escape(name)}: {full(v)}</title></circle>')
    out.append(f'<line class="cross" x1="0" x2="0" y1="{top_}" y2="{bottom}" visibility="hidden"/>')
    data = {"x0": left + 12, "x1": right - 12, "labels": labels,
            "series": [{"name": k, "colour": PALETTE[j % len(PALETTE)], "values": vs}
                       for j, (k, vs) in enumerate(series.items())]}
    return "".join(out), f" data-line='{escape(json.dumps(data, separators=(',', ':')), quote=True)}'"
