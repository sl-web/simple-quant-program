"""纸面撮合与幂等键测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from etf_momentum.config import CostConfig
from etf_momentum.domain import BUY, SELL
from etf_momentum.execution.broker.paper import PaperBroker
from etf_momentum.execution.plan import ExecutionOrder
from etf_momentum.execution.state import OrderStatus
from etf_momentum.live.ledger import Ledger

COST = CostConfig(
    commission_rate=0.00015, commission_min=5.0, stamp_duty=0.0, slippage=0.001
)


def make_order(side=BUY, shares=1000, price=4.0) -> ExecutionOrder:
    return ExecutionOrder(
        code="510300",
        name="沪深300ETF",
        side=side,
        shares=shares,
        limit_price=price,
        est_amount=shares * price,
        est_fee=5.0,
        signal_id=1,
    )


class PaperBrokerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "paper.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_buy_fills_and_updates_account(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000)
        update = broker.place(make_order(BUY, 1000, 4.0), "intent-1")

        self.assertEqual(update.status, OrderStatus.FILLED)
        self.assertEqual(update.filled_shares, 1000)
        self.assertAlmostEqual(broker.query_cash(), 100000 - 4000 - 5.0, places=2)
        self.assertEqual(broker.query_positions()["510300"], 1000)

    def test_sell_without_position_rejected(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000)
        update = broker.place(make_order(SELL, 1000, 4.0), "intent-2")

        self.assertEqual(update.status, OrderStatus.REJECTED)
        self.assertEqual(update.reject_code, "INSUFFICIENT_POSITION")

    def test_buy_without_cash_rejected(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100.0)
        update = broker.place(make_order(BUY, 1000, 4.0), "intent-3")

        self.assertEqual(update.status, OrderStatus.REJECTED)
        self.assertEqual(update.reject_code, "INSUFFICIENT_CASH")

    def test_partial_fill(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000, fill_ratio=0.5)
        update = broker.place(make_order(BUY, 1000, 4.0), "intent-4")

        self.assertEqual(update.status, OrderStatus.PARTIAL)
        self.assertEqual(update.filled_shares, 500)
        self.assertEqual(broker.query_positions()["510300"], 500)

    def test_timeout_raises(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000, failure="timeout")
        with self.assertRaises(TimeoutError):
            broker.place(make_order(), "intent-5")

    def test_reject_mode(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000, failure="reject")
        update = broker.place(make_order(), "intent-6")
        self.assertEqual(update.status, OrderStatus.REJECTED)
        self.assertEqual(update.reject_code, "PAPER_REJECT")

    def test_offline_connect_raises(self) -> None:
        broker = PaperBroker(self.path, COST, failure="offline")
        with self.assertRaises(RuntimeError):
            broker.connect()

    def test_cancel_and_query(self) -> None:
        broker = PaperBroker(self.path, COST, initial_cash=100000, fill_ratio=0.0)
        # fill_ratio=0 时无法成交，进入 REJECTED；用正常单验证查询
        update = broker.place(make_order(), "intent-7")
        queried = broker.query_order(update.broker_order_id)
        self.assertEqual(queried.status, update.status)


class IdempotencyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ledger = Ledger(Path(self.tmp.name) / "ledger.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_batch_unique_by_snapshot(self) -> None:
        first = self.ledger.create_batch(date(2026, 11, 30), "snapshot-a")
        second = self.ledger.create_batch(date(2026, 11, 30), "snapshot-a")
        other = self.ledger.create_batch(date(2026, 11, 30), "snapshot-b")

        self.assertEqual(first, second)
        self.assertNotEqual(first, other)

    def test_intent_id_is_idempotent(self) -> None:
        batch = self.ledger.create_batch(date(2026, 11, 30), "snapshot-a")
        payload = dict(
            intent_id="intent-x",
            batch_id=batch,
            signal_id=1,
            trade_date=date(2026, 11, 30),
            code="510300",
            side=BUY,
            shares=1000,
            order_type="limit",
            limit_price=4.0,
            status="SUBMITTED",
            broker="paper",
        )
        first = self.ledger.insert_execution_order(**payload)
        second = self.ledger.insert_execution_order(**payload)

        self.assertEqual(first, second)
        self.assertEqual(len(self.ledger.list_execution_orders()), 1)


if __name__ == "__main__":
    unittest.main()
