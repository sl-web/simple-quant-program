"""核心链路的回归测试。

用标准库 unittest，不依赖 pytest：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest
from pathlib import Path

import pandas as pd

from etf_momentum.config import load_config
from etf_momentum.data.mock_provider import MockProvider
from etf_momentum.report.dashboard import build_dashboard_data, render_html
from etf_momentum.strategy.rotation import build_targets

ROOT = Path(__file__).resolve().parents[1]


class MockProviderTest(unittest.TestCase):
    def test_incremental_slice_matches_full_history(self) -> None:
        """增量拉取与全量拉取的最后一天价格必须一致。

        回归用例：曾因每次都从起始价重新生成路径，导致 fetch 二次运行时
        末日价格被重置为 base，净值单日出现 -40% 的假暴跌。
        """
        p = MockProvider()
        full = p.fetch("510300", start="2021-01-01", end="2026-11-30")
        tail = p.fetch("510300", start="2026-11-27", end="2026-11-30")

        self.assertFalse(full.empty)
        self.assertFalse(tail.empty)
        self.assertEqual(full.index[-1], tail.index[-1])
        self.assertAlmostEqual(
            float(full["close"].iloc[-1]), float(tail["close"].iloc[-1]), places=6
        )

    def test_incremental_not_price_reset(self) -> None:
        """末日与前一日的涨跌幅应在 ETF 合理区间内。"""
        p = MockProvider()
        df = p.fetch("510300", start="2026-11-01", end="2026-11-30")
        pct = df["close"].pct_change().dropna()
        self.assertLess(float(pct.abs().max()), 0.11)


class RotationTest(unittest.TestCase):
    def setUp(self) -> None:
        cfg_path = ROOT / "config.yaml"
        if not cfg_path.exists():
            self.skipTest("缺少 config.yaml")
        self.cfg = load_config(cfg_path)

    def test_weights_sum_to_one_and_risk_capped(self) -> None:
        mom = pd.Series(
            {
                "510300": 0.10,
                "510500": 0.22,
                "159915": 0.15,
                "513100": 0.05,
                "518880": 0.31,
            }
        )
        targets = build_targets(mom, self.cfg)
        total = sum(t.weight for t in targets)
        risk = sum(
            t.weight
            for t in targets
            if t.code != self.cfg.strategy.defensive_code
        )

        self.assertAlmostEqual(total, 1.0, places=6)
        self.assertLessEqual(risk, self.cfg.strategy.max_risk_weight + 1e-9)
        self.assertEqual(len([t for t in targets if t.weight > 0]), self.cfg.strategy.top_n + 1)

    def test_negative_momentum_falls_back_to_defensive(self) -> None:
        mom = pd.Series({c: -0.05 for c in ["510300", "510500", "159915", "513100", "518880"]})
        targets = build_targets(mom, self.cfg)
        weights = {t.code: t.weight for t in targets}
        self.assertAlmostEqual(weights[self.cfg.strategy.defensive_code], 1.0, places=6)


class DashboardTest(unittest.TestCase):
    def test_html_is_static_and_complete(self) -> None:
        cfg_path = ROOT / "config.yaml"
        if not cfg_path.exists():
            self.skipTest("缺少 config.yaml")
        cfg = load_config(cfg_path)
        data = build_dashboard_data(cfg)
        html = render_html(data)

        self.assertNotIn("<script", html.lower(), "看板不得依赖 JavaScript（NFR-02）")
        for section in ("overview", "signals", "positions", "backtest"):
            self.assertIn(f'id="{section}"', html)
        self.assertIn("<svg", html)
        self.assertIn("演示数据", html)  # mock 数据必须带徽章（ISS-04）


if __name__ == "__main__":
    unittest.main()
