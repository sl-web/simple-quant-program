"""订单状态机。

状态迁移是执行层唯一的真相来源：任何写库前都要先过 `ensure_transition`，
避免出现 FILLED 又被改回 SUBMITTED 这类"账实不符"。

    PENDING_CONFIRM → SUBMITTED → PARTIAL → FILLED
                            ├──→ CANCELLED
                            ├──→ REJECTED
                            └──→ UNKNOWN → FILLED | PARTIAL | CANCELLED | REJECTED
    PENDING_CONFIRM → EXPIRED
"""

from __future__ import annotations

from enum import Enum


class OrderStatus(str, Enum):
    PENDING_CONFIRM = "PENDING_CONFIRM"
    SUBMITTED = "SUBMITTED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"
    EXPIRED = "EXPIRED"

    def __str__(self) -> str:  # 让 f-string / JSON 输出干净的值
        return self.value


_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING_CONFIRM: frozenset(
        {OrderStatus.SUBMITTED, OrderStatus.EXPIRED, OrderStatus.REJECTED}
    ),
    OrderStatus.SUBMITTED: frozenset(
        {
            OrderStatus.PARTIAL,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
            OrderStatus.UNKNOWN,
        }
    ),
    OrderStatus.PARTIAL: frozenset(
        {OrderStatus.PARTIAL, OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.UNKNOWN}
    ),
    # UNKNOWN 只能通过查单收敛，禁止再次 submit
    OrderStatus.UNKNOWN: frozenset(
        {OrderStatus.FILLED, OrderStatus.PARTIAL, OrderStatus.CANCELLED, OrderStatus.REJECTED}
    ),
    OrderStatus.FILLED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
}

TERMINAL = frozenset(
    {
        OrderStatus.FILLED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
        OrderStatus.EXPIRED,
    }
)

ACTIVE = frozenset(
    {
        OrderStatus.PENDING_CONFIRM,
        OrderStatus.SUBMITTED,
        OrderStatus.PARTIAL,
        OrderStatus.UNKNOWN,
    }
)

# 这些状态仍然占着当日额度
OCCUPYING = frozenset(
    {
        OrderStatus.SUBMITTED,
        OrderStatus.PARTIAL,
        OrderStatus.FILLED,
        OrderStatus.UNKNOWN,
    }
)


def can_transition(source: OrderStatus | str, target: OrderStatus | str) -> bool:
    src = OrderStatus(source)
    dst = OrderStatus(target)
    if src == dst:
        return True  # 同步成交数量时状态不变，属于合法更新
    return dst in _TRANSITIONS.get(src, frozenset())


def ensure_transition(source: OrderStatus | str, target: OrderStatus | str) -> None:
    if not can_transition(source, target):
        raise ValueError(f"非法状态迁移：{source} → {target}")


def is_terminal(status: OrderStatus | str) -> bool:
    return OrderStatus(status) in TERMINAL
