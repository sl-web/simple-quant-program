"""执行订单：在 `domain.Order` 之上补上身份（signal_id / intent_id）。

刻意不修改 `domain.Order`：它被回测 `RebalancePlan`、报表和 JSON 测试共同消费。
执行身份是实盘独有的概念，用包装类型叠加，避免污染回测口径。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..domain import BUY, SELL, Order, Signal


@dataclass(frozen=True)
class ExecutionOrder:
    """可提交给券商的订单。金额与价格来自 build_orders，不做二次计算。"""

    code: str
    name: str
    side: str
    shares: int
    limit_price: float
    est_amount: float
    est_fee: float
    signal_id: int
    reason: str = ""
    note: str = ""
    split_index: int = 0

    @property
    def is_buy(self) -> bool:
        return self.side == BUY


def link_orders(
    orders: list[Order],
    signals: list[Signal],
    signal_ids: list[int],
) -> list[ExecutionOrder]:
    """把 orders 按 code 绑定到已落库的 signal。

    `save_signals` 返回的 id 顺序与 signals 一致；orders 是 SELL 优先的子集，
    因此只能按 code 对齐 —— 这里显式做映射，并拒绝任何找不到身份的单。
    """
    if len(signals) != len(signal_ids):
        raise ValueError("signals 与 signal_ids 数量不一致")

    by_code: dict[str, tuple[Signal, int]] = {}
    for sig, sid in zip(signals, signal_ids):
        if sig.action not in (BUY, SELL):
            continue
        if sig.code in by_code:
            raise ValueError(f"标的 {sig.code} 在同一批次出现多条可执行信号")
        by_code[sig.code] = (sig, sid)

    linked: list[ExecutionOrder] = []
    for order in orders:
        found = by_code.get(order.code)
        if found is None:
            raise ValueError(
                f"订单 {order.name}({order.code}) 找不到对应的 signal_id，"
                "拒绝执行（避免无主订单）"
            )
        signal, sid = found
        linked.append(
            ExecutionOrder(
                code=order.code,
                name=order.name,
                side=order.side,
                shares=int(order.shares),
                limit_price=round(float(order.ref_price), 3),
                est_amount=float(order.est_amount),
                est_fee=float(order.est_fee),
                signal_id=sid,
                reason=signal.reason,
                note=order.note,
            )
        )
    return linked


def intent_id(
    *,
    trade_date: str,
    batch_id: int,
    code: str,
    side: str,
    shares: int,
    limit_price: float,
    split_index: int = 0,
) -> str:
    """幂等键：同一批次、同一标的、同一方向的数量价格只允许一单。

    拆单后的子单用 split_index 区分，避免互相顶掉。
    """
    raw = (
        f"{trade_date}|{batch_id}|{code}|{side}|{shares}|"
        f"{limit_price:.3f}|{split_index}"
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def snapshot_hash(
    targets: list[tuple[str, float, float]], extra: str = ""
) -> str:
    """目标权重 + 当前权重 的快照哈希，用于判断"信号是否变过"。"""
    raw = "|".join(
        f"{code}:{target:.8f}:{prev:.8f}" for code, target, prev in sorted(targets)
    )
    if extra:
        raw = f"{raw}#{extra}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]
