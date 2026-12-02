"""静态看板生成。

对外只暴露一个入口：generate_dashboard(cfg) → 生成单文件 HTML 并返回路径。
"""

from __future__ import annotations

from pathlib import Path

from ..config import Config
from .dashboard import DashboardData, build_dashboard_data, render_html


def generate_dashboard(cfg: Config, output: str | Path | None = None) -> Path:
    """生成看板 HTML，返回文件路径。"""
    data: DashboardData = build_dashboard_data(cfg)
    target = Path(output) if output else cfg.report_dir / "dashboard.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(data), encoding="utf-8")
    return target


__all__ = ["DashboardData", "build_dashboard_data", "render_html", "generate_dashboard"]
