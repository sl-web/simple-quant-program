"""订单状态机测试。"""

from __future__ import annotations

import unittest

from etf_momentum.execution.state import (
    TERMINAL,
    OrderStatus,
    can_transition,
    ensure_transition,
    is_terminal,
)


class OrderStateTest(unittest.TestCase):
    def test_happy_path(self) -> None:
        path = [
            OrderStatus.PENDING_CONFIRM,
            OrderStatus.SUBMITTED,
            OrderStatus.PARTIAL,
            OrderStatus.FILLED,
        ]
        for source, target in zip(path, path[1:]):
            self.assertTrue(can_transition(source, target))
            ensure_transition(source, target)

    def test_unknown_can_converge(self) -> None:
        for target in (
            OrderStatus.FILLED,
            OrderStatus.PARTIAL,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
        ):
            self.assertTrue(can_transition(OrderStatus.UNKNOWN, target))

    def test_terminal_cannot_move(self) -> None:
        for status in (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED):
            with self.assertRaises(ValueError):
                ensure_transition(status, OrderStatus.SUBMITTED)

    def test_cannot_resubmit_after_unknown(self) -> None:
        with self.assertRaises(ValueError):
            ensure_transition(OrderStatus.UNKNOWN, OrderStatus.SUBMITTED)

    def test_same_state_allowed(self) -> None:
        self.assertTrue(can_transition(OrderStatus.SUBMITTED, OrderStatus.SUBMITTED))

    def test_terminal_set(self) -> None:
        self.assertTrue(is_terminal(OrderStatus.FILLED))
        self.assertFalse(is_terminal(OrderStatus.SUBMITTED))
        self.assertEqual(
            TERMINAL,
            {
                OrderStatus.FILLED,
                OrderStatus.CANCELLED,
                OrderStatus.REJECTED,
                OrderStatus.EXPIRED,
            },
        )


if __name__ == "__main__":
    unittest.main()
