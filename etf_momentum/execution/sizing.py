"""权重差 → 具体份数，文档 §5.2 FR-07 / §4.3。

三条硬规则：
1. 100 份整数倍（ETF 最小交易单位）
2. 权重差绝对值 < threshold 不产生交易，避免手续费磨损
3. 佣金按 max(金额 × 费率, 最低收费) 计算，并在备注中标出是否触发最低收费
"""

from __future__ import annotations

import math

from ..config import CostConfig, StrategyConfig
from ..domain import BUY, SELL, Order, Position, Target


def weights_from_positions(
    positions: dict[str, Position], prices: dict[str, float]
) -> tuple[dict[str, float], float]:
    """按当前持仓计算各标的权重与总资产。"""
    values = {
        code: pos.shares * prices[code]
        for code, pos in positions.items()
        if pos.shares > 0 and code in prices
    }
    nav = sum(values.values())
    if nav <= 0:
        return {}, 0.0
    return {code: v / nav for code, v in values.items()}, nav


def _round_lot(shares: float) -> int:
    """向下取整到 100 份。宁可少买一手，也不要超额占用资金。"""
    if shares <= 0:
        return 0
    return int(math.floor(shares / 100.0) * 100)


def build_orders(
    targets: list[Target],
    positions: dict[str, Position],
    nav: float,
    prices: dict[str, float],
    cost: CostConfig,
    strategy: StrategyConfig,
    names: dict[str, str] | None = None,
) -> list[Order]:
    """生成下单清单。卖出排在买入之前 —— 实盘也要先腾出资金。"""
    if nav <= 0:
        return []

    names = names or {}
    orders: list[Order] = []

    for t in targets:
        price = prices.get(t.code)
        if not price or price <= 0:
            continue

        prev = positions.get(t.code, Position(code=t.code))
        cur_value = prev.shares * price
        target_value = nav * t.weight
        diff = target_value - cur_value

        # 规则 2：差额占比过小不交易
        if abs(diff) / nav < strategy.weight_threshold:
            continue

        side = BUY if diff > 0 else SELL
        exec_price = cost.buy_price(price) if side == BUY else cost.sell_price(price)
        lots = _round_lot(abs(diff) / exec_price)
        if lots == 0:
            continue

        amount = lots * exec_price
        fee = cost.fee(amount, side)
        note = "触发最低佣金" if cost.hits_min_commission(amount) else "按万 1.5 计"

        orders.append(
            Order(
                code=t.code,
                name=names.get(t.code, t.code),
                side=side,
                shares=lots,
                ref_price=round(exec_price, 4),
                est_amount=round(amount, 2),
                est_fee=fee,
                note=note,
            )
        )

    orders.sort(key=lambda o: 0 if o.side == SELL else 1)
    return orders
