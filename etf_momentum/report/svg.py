"""内联 SVG 图表生成。

需求文档 NFR-01 / NFR-02 要求看板零外部依赖、禁用 JavaScript 仍可完整阅读，
所以所有图表都在服务端算好坐标，输出纯 SVG 字符串。

图表规范（文档 §7.4）：
- 净值类不叠加面积填充；回撤图例外
- 网格线极淡虚线，不用实线
- 坐标轴不显示轴线与刻度线，仅保留标签
- 首尾 X 轴标签分别左对齐 / 右对齐，避免超出画布被裁切
"""

from __future__ import annotations

import math

import pandas as pd

# 文档 §7.1 配色
C_UP = "#C0392B"
C_DOWN = "#1A8A4E"
C_ACCENT = "#1E4E79"
C_BENCH = "#B4B9BF"
C_GRID = "#ECEDEA"
C_MUTED = "#969BA1"
C_BORDER = "#E6E7E4"

FONT = "PingFang SC, Microsoft YaHei, system-ui, sans-serif"

# 标的固定色，保证同一标的在环形图与图例中颜色一致
SERIES_COLORS = {
    "510300": "#1E4E79",
    "510500": "#3C7FB1",
    "159915": "#4C8C5A",
    "513100": "#7A6BA8",
    "518880": "#C08A2E",
    "511010": "#9AA6B2",
}
FALLBACK_COLORS = ["#1E4E79", "#3C7FB1", "#4C8C5A", "#7A6BA8", "#C08A2E", "#9AA6B2"]


def color_of(code: str, index: int = 0) -> str:
    return SERIES_COLORS.get(code, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])


def _fmt_pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:+.{digits}f}%"


def _nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    """在 [lo, hi] 内生成对阅读友好的刻度值。"""
    if not math.isfinite(lo) or not math.isfinite(hi) or hi <= lo:
        lo, hi = -0.05, 0.05
    span = hi - lo
    raw_step = span / max(count, 1)
    magnitude = 10 ** math.floor(math.log10(raw_step)) if raw_step > 0 else 0.01
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * magnitude
        if step >= raw_step:
            break
    else:  # pragma: no cover - 数值异常时的兜底
        step = raw_step

    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    ticks = []
    value = start
    while value <= end + step * 0.5:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _line_points(
    values: list[float],
    x_of,
    y_of,
) -> str:
    return " ".join(f"{x_of(i):.1f},{y_of(v):.1f}" for i, v in enumerate(values))


def _x_labels(index: pd.DatetimeIndex, count: int = 6) -> list[tuple[int, str]]:
    """均匀取若干 X 轴标签，返回 (位置下标, 文本)。"""
    n = len(index)
    if n == 0:
        return []
    count = min(count, n)
    picks: list[int] = []
    for i in range(count):
        pos = round(i * (n - 1) / max(count - 1, 1))
        if pos not in picks:
            picks.append(pos)

    span_years = (index[-1] - index[0]).days / 365.25
    labels = []
    for i in picks:
        stamp = index[i]
        text = stamp.strftime("%Y-%m") if span_years > 1.2 else stamp.strftime("%m-%d")
        labels.append((i, text))
    return labels


def equity_chart(
    strategy: pd.Series,
    benchmark: pd.Series | None = None,
    height: int = 232,
    width: int = 640,
) -> str:
    """策略与基准的累计收益率双线对比（文档 FR-02 / FR-12）。

    不叠加面积填充：净值低于 1 时面积方向会误导。
    """
    if strategy is None or len(strategy) < 2:
        return _empty_chart(width, height, "净值数据不足")

    strat = strategy / strategy.iloc[0] - 1
    bench = None
    if benchmark is not None and len(benchmark) > 1:
        bench = benchmark.reindex(strategy.index).ffill()
        bench = bench / bench.iloc[0] - 1

    values = list(strat.dropna().values)
    if bench is not None:
        values += list(bench.dropna().values)

    lo, hi = min(values), max(values)
    pad = max((hi - lo) * 0.12, 0.005)
    ticks = _nice_ticks(lo - pad, hi + pad, 4)
    y_lo, y_hi = ticks[0], ticks[-1]

    left, right, top, bottom = 46, 10, 12, 24
    plot_w = width - left - right
    plot_h = height - top - bottom
    n = len(strat)

    def x_of(i: int) -> float:
        return left + (i * plot_w / max(n - 1, 1))

    def y_of(v: float) -> float:
        span = y_hi - y_lo or 1.0
        return top + (1 - (v - y_lo) / span) * plot_h

    parts: list[str] = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="策略与基准累计收益率对比" xmlns="http://www.w3.org/2000/svg">'
    ]

    # 网格 + Y 标签
    for tick in ticks:
        y = y_of(tick)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" '
            f'stroke="{C_GRID}" stroke-width="1" stroke-dasharray="3 4"/>'
        )
        parts.append(
            f'<text x="{left - 8}" y="{y + 3.5:.1f}" text-anchor="end" '
            f'font-size="10" fill="{C_MUTED}" font-family="{FONT}">{_fmt_pct(tick)}</text>'
        )

    # 基准线（虚线）
    if bench is not None:
        b = bench.ffill().fillna(0.0)
        pts = _line_points(list(b.values), x_of, y_of)
        parts.append(
            f'<polyline points="{pts}" fill="none" stroke="{C_BENCH}" '
            f'stroke-width="1.4" stroke-dasharray="5 4"/>'
        )

    # 策略线（实线）
    pts = _line_points(list(strat.fillna(0.0).values), x_of, y_of)
    parts.append(
        f'<polyline points="{pts}" fill="none" stroke="{C_ACCENT}" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
    )

    # X 标签：首尾分别对齐，避免被画布裁切
    for pos, text in _x_labels(strategy.index):
        x = x_of(pos)
        anchor = "start" if pos == 0 else ("end" if pos == n - 1 else "middle")
        parts.append(
            f'<text x="{x:.1f}" y="{height - 6}" text-anchor="{anchor}" '
            f'font-size="10" fill="{C_MUTED}" font-family="{FONT}">{text}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def drawdown_chart(
    equity: pd.Series,
    height: int = 232,
    width: int = 640,
) -> str:
    """回撤曲线：从 0 向下填充，红线 + 淡红区域（文档 FR-12）。"""
    if equity is None or len(equity) < 2:
        return _empty_chart(width, height, "回撤数据不足")

    dd = equity / equity.cummax() - 1
    lo = float(dd.min())
    if lo >= 0:
        lo = -0.01
    ticks = _nice_ticks(min(lo * 1.15, -0.01), 0.0, 3)

    left, right, top, bottom = 46, 10, 12, 24
    plot_w = width - left - right
    plot_h = height - top - bottom
    n = len(dd)
    y_hi = 0.0
    y_lo = ticks[0]

    def x_of(i: int) -> float:
        return left + (i * plot_w / max(n - 1, 1))

    def y_of(v: float) -> float:
        span = y_hi - y_lo or 1.0
        return top + (1 - (v - y_lo) / span) * plot_h

    values = list(dd.fillna(0.0).values)
    line_pts = _line_points(values, x_of, y_of)
    base_y = y_of(0.0)
    area = (
        f"M {x_of(0):.1f},{base_y:.1f} "
        + line_pts
        + f" L {x_of(n - 1):.1f},{base_y:.1f} Z"
    )

    parts: list[str] = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="策略回撤曲线" xmlns="http://www.w3.org/2000/svg">'
    ]
    for tick in ticks:
        y = y_of(tick)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" '
            f'stroke="{C_GRID}" stroke-width="1" stroke-dasharray="3 4"/>'
        )
        parts.append(
            f'<text x="{left - 8}" y="{y + 3.5:.1f}" text-anchor="end" '
            f'font-size="10" fill="{C_MUTED}" font-family="{FONT}">{_fmt_pct(tick)}</text>'
        )

    parts.append(f'<path d="{area}" fill="{C_UP}" fill-opacity="0.10" stroke="none"/>')
    parts.append(
        f'<polyline points="{line_pts}" fill="none" stroke="{C_UP}" '
        f'stroke-width="1.5" stroke-linejoin="round"/>'
    )

    for pos, text in _x_labels(dd.index):
        x = x_of(pos)
        anchor = "start" if pos == 0 else ("end" if pos == n - 1 else "middle")
        parts.append(
            f'<text x="{x:.1f}" y="{height - 6}" text-anchor="{anchor}" '
            f'font-size="10" fill="{C_MUTED}" font-family="{FONT}">{text}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def donut_svg(
    items: list[tuple[str, float, str]],
    size: int = 148,
    thickness: int = 17,
) -> str:
    """目标权重环形图（文档 FR-04）。

    items: [(标签, 权重, 颜色)]，权重之和按 1 处理。
    """
    total = sum(w for _, w, _ in items)
    if total <= 0:
        return _empty_chart(size, size, "无权重数据")

    radius = (size - thickness) / 2
    cx = cy = size / 2
    circumference = 2 * math.pi * radius

    parts: list[str] = [
        f'<svg class="donut" viewBox="0 0 {size} {size}" role="img" '
        f'aria-label="目标权重分布" xmlns="http://www.w3.org/2000/svg">'
    ]
    # 底环
    parts.append(
        f'<circle cx="{cx}" cy="{cy}" r="{radius:.2f}" fill="none" '
        f'stroke="#F0F1EF" stroke-width="{thickness}"/>'
    )

    offset = 0.0
    for _, weight, color in items:
        frac = weight / total
        length = circumference * frac
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{radius:.2f}" fill="none" '
            f'stroke="{color}" stroke-width="{thickness}" '
            f'stroke-dasharray="{length:.2f} {circumference - length:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {cx} {cy})" stroke-linecap="butt"/>'
        )
        offset += length

    parts.append("</svg>")
    return "".join(parts)


def _empty_chart(width: int, height: int, text: str) -> str:
    return (
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{text}" xmlns="http://www.w3.org/2000/svg">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="none"/>'
        f'<text x="{width / 2}" y="{height / 2}" text-anchor="middle" font-size="12" '
        f'fill="{C_MUTED}" font-family="{FONT}">{text}</text></svg>'
    )
