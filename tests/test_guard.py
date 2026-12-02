"""风控预检测试：每条硬规则都要能独立拒单。"""

from __future__ import annotations

import unittest
from datetime import datetime

from etf_momentum.config import ExecutionConfig
from etf_momentum.domain import BUY, SELL
from etf_momentum.execution.guard import RiskGuard
from etf_momentum.execution.plan import ExecutionOrder

CFG = ExecutionConfig(
    mode="paper",
    broker="paper",
    sessions=("09:30-11:30", "13:00-15:00"),
    max_order_amount=50000,
    max_daily_amount=250000,
    large_order_threshold=30000,
    max_slippage=0.01,
)
NOW = datetime(2026, 12, 2, 14, 0)  # 周三 14:00，处于交易时段
UNIVERSE = {"510300", "510500", "518880", "511010"}


def make_order(code="510300", side=BUY, shares=1000, price=4.0, signal_id=1) -> ExecutionOrder:
    return ExecutionOrder(
        code=code,
        name=code,
        side=side,
        shares=shares,
        limit_price=price,
        est_amount=shares * price,
        est_fee=5.0,
        signal_id=signal_id,
    )


def run(order, **kwargs):
    params = dict(
        orders=[order],
        universe=UNIVERSE,
        cash=1_000_000.0,
        positions={"510300": 100_000},
        prices={"510300": 4.0},
        daily_used=0.0,
        kill_reason=None,
        now=NOW,
        market={"510300": {"prev_close": 4.0, "close": 4.0, "volume": 1000}},
    )
    params.update(kwargs)
    return RiskGuard(CFG).check(**params)


class GuardTest(unittest.TestCase):
    def test_happy_path(self) -> None:
        report = run(make_order())
        self.assertTrue(report.ok)
        self.assertEqual(len(report.safe_orders), 1)
        self.assertEqual(report.rejected, [])

    def test_kill_switch_blocks_whole_batch(self) -> None:
        report = run(make_order(), kill_reason="手动停止")
        self.assertFalse(report.ok)
        self.assertIn("killswitch", [c.key for c in report.blocking_failures])

    def test_outside_session_blocks(self) -> None:
        report = run(make_order(), now=datetime(2026, 12, 2, 20, 0))
        self.assertFalse(report.ok)
        self.assertIn("session", [c.key for c in report.blocking_failures])

    def test_weekend_blocks(self) -> None:
        report = run(make_order(), now=datetime(2026, 12, 5, 14, 0))  # 周六
        self.assertFalse(report.ok)

    def test_whitelist(self) -> None:
        report = run(make_order(code="999999"))
        self.assertFalse(report.ok)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("白名单", report.rejected[0]["reason"])

    def test_single_order_limit(self) -> None:
        report = run(make_order(shares=20000, price=4.0))  # 8 万
        self.assertTrue(report.ok)  # 逐笔拒绝不影响整批
        self.assertEqual(report.safe_orders, [])
        self.assertIn("单笔", report.rejected[0]["reason"])

    def test_daily_limit_blocks(self) -> None:
        report = run(make_order(), daily_used=249_000)
        self.assertFalse(report.ok)
        self.assertIn("max_daily", [c.key for c in report.blocking_failures])

    def test_insufficient_position(self) -> None:
        report = run(make_order(side=SELL, shares=2000), positions={"510300": 100})
        self.assertTrue(report.ok)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("可卖", report.rejected[0]["reason"])

    def test_insufficient_cash(self) -> None:
        report = run(make_order(), cash=100.0)
        self.assertTrue(report.ok)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("资金不足", report.rejected[0]["reason"])

    def test_limit_up_blocks_buy(self) -> None:
        market = {"510300": {"prev_close": 4.0, "close": 4.44, "volume": 1000}}
        report = run(make_order(), market=market)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("涨停", report.rejected[0]["reason"])

    def test_limit_down_blocks_sell(self) -> None:
        market = {"510300": {"prev_close": 4.0, "close": 3.56, "volume": 1000}}
        report = run(make_order(side=SELL, shares=1000), market=market)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("跌停", report.rejected[0]["reason"])

    def test_suspended_blocks(self) -> None:
        market = {"510300": {"prev_close": 4.0, "close": 4.0, "volume": 0}}
        report = run(make_order(), market=market)
        self.assertEqual(report.safe_orders, [])
        self.assertIn("停牌", report.rejected[0]["reason"])

    def test_price_deviation_blocks(self) -> None:
        report = run(make_order(price=5.0), prices={"510300": 4.0})
        self.assertEqual(report.safe_orders, [])
        self.assertIn("限价偏离", report.rejected[0]["reason"])

    def test_large_order_requires_confirm(self) -> None:
        report = run(make_order(shares=9000, price=4.0))  # 3.6 万 > 3 万
        self.assertTrue(report.ok)
        self.assertTrue(report.requires_confirm)

    def test_cash_after_accounts_for_sell_proceeds(self) -> None:
        order = make_order(side=SELL, shares=1000)
        report = run(order, cash=0.0, positions={"510300": 5000})
        self.assertTrue(report.ok)
        self.assertGreater(report.totals["cash_after"], 0)


if __name__ == "__main__":
    unittest.main()
