"""执行层全链路测试：preview → confirm → 落账 → 对账。

用临时 base_dir 隔离，不碰项目的 holdings.yaml / db。
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from etf_momentum.config import load_config
from etf_momentum.execution.engine import ExecutionEngine
from etf_momentum.live.holdings import Holdings

ROOT = Path(__file__).resolve().parents[1]


class ExecutionFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        cfg = load_config(ROOT / "config.yaml")
        self.base = base
        self.cfg = replace(
            cfg,
            base_dir=base,
            ledger=replace(cfg.ledger, db_path=base / "ledger.sqlite"),
            execution=replace(
                cfg.execution,
                mode="paper",
                broker="paper",
                allow_live=False,
                kill_file=base / "KILL",
            ),
        )
        (base / "holdings.yaml").write_text(
            "cash: 200000\npositions: []\n", encoding="utf-8"
        )
        self.engine = ExecutionEngine(
            self.cfg, now_fn=lambda: datetime(2026, 12, 2, 14, 0)
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_preview_confirm_settles_positions(self) -> None:
        preview = self.engine.preview()
        self.assertTrue(preview["can_submit"])
        self.assertGreater(len(preview["orders"]), 0)
        self.assertEqual(preview["mode"], "paper")
        self.assertFalse(preview["is_live"])

        result = self.engine.confirm(
            preview["confirm_token"], preview["totals"]["amount"]
        )
        self.assertGreater(len(result["submitted"]), 0)
        for item in result["submitted"]:
            self.assertEqual(item["status"], "FILLED")
            self.assertGreater(item["filled_shares"], 0)

        holdings = Holdings.load(self.base / "holdings.yaml")
        self.assertGreater(len(holdings.positions), 0)
        self.assertLess(holdings.cash, 200000)

        with closing(sqlite3.connect(self.base / "ledger.sqlite")) as conn:
            trades = conn.execute("SELECT COUNT(*) FROM trade").fetchone()[0]
            orders = conn.execute("SELECT COUNT(*) FROM execution_order").fetchone()[0]
        self.assertGreater(trades, 0)
        self.assertEqual(orders, len(result["submitted"]))

        reconcile = self.engine.reconcile()
        self.assertEqual(reconcile["diffs"], [])

    def test_single_order_limit_triggers_split(self) -> None:
        preview = self.engine.preview()
        limit = self.cfg.execution.max_order_amount
        for order in preview["orders"]:
            self.assertLessEqual(order["est_amount"], limit + 1e-6)
        # 60000 左右的国债仓必须被拆成多笔
        self.assertGreater(
            len([o for o in preview["orders"] if o["code"] == self.cfg.strategy.defensive_code]),
            1,
        )

    def test_kill_switch_blocks_submit(self) -> None:
        self.engine.kill_switch(True, "test")
        preview = self.engine.preview()
        self.assertFalse(preview["can_submit"])
        with self.assertRaises(RuntimeError):
            self.engine.confirm(preview["confirm_token"])
        self.engine.kill_switch(False)

    def test_token_is_single_use(self) -> None:
        preview = self.engine.preview()
        self.engine.confirm(preview["confirm_token"], preview["totals"]["amount"])
        with self.assertRaises(ValueError):
            self.engine.confirm(preview["confirm_token"], preview["totals"]["amount"])

    def test_large_order_requires_ack(self) -> None:
        preview = self.engine.preview()
        if not preview["requires_confirm"]:
            self.skipTest("当前批次未触发大额阈值")
        with self.assertRaises(ValueError):
            self.engine.confirm(preview["confirm_token"])


if __name__ == "__main__":
    unittest.main()
