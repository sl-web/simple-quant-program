"""API 服务层回归测试：保证 Web 与 CLI 口径一致。

这些测试直接调用 service，不启动 HTTP 服务。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from etf_momentum.api import service
from etf_momentum.config import load_config

ROOT = Path(__file__).resolve().parents[1]


class ApiServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = load_config(ROOT / "config.yaml")

    def test_overview_matches_backtest(self) -> None:
        """总览 KPI 必须与回测接口逐项相等，避免两处数字对不上。"""
        overview = service.overview(self.cfg, force=True)
        backtest = service.run_backtest(self.cfg)
        for key in ("annual_return", "max_drawdown", "sharpe", "calmar", "annual_turnover"):
            self.assertAlmostEqual(
                overview["kpis"][key],
                backtest["metrics"][key],
                places=9,
                msg=f"{key} 在总览与回测之间不一致",
            )

    def test_backtest_override_takes_effect(self) -> None:
        result = service.run_backtest(self.cfg, momentum_window=20, top_n=2, slippage=0.002)
        self.assertEqual(result["params"]["strategy"]["momentum_window"], 20)
        self.assertEqual(result["params"]["strategy"]["top_n"], 2)
        self.assertAlmostEqual(result["params"]["cost"]["slippage"], 0.002)

    def test_invalid_override_raises(self) -> None:
        with self.assertRaises(ValueError):
            service.run_backtest(self.cfg, momentum_window=1)
        with self.assertRaises(ValueError):
            service.run_backtest(self.cfg, max_risk_weight=1.5)

    def test_payload_is_json_safe(self) -> None:
        """NaN / inf 会让前端 JSON.parse 失败，必须已被清洗。"""
        payload = service.overview(self.cfg, force=True)
        text = json.dumps(payload, allow_nan=False)
        self.assertIn("kpis", text)
        signal = service.signal_payload(self.cfg)
        json.dumps(signal, allow_nan=False)

    def test_signal_weights_bounded(self) -> None:
        signal = service.signal_payload(self.cfg)
        self.assertAlmostEqual(signal["target_total"], 1.0, places=6)
        self.assertLessEqual(signal["risk_weight"], self.cfg.strategy.max_risk_weight + 1e-9)


if __name__ == "__main__":
    unittest.main()
