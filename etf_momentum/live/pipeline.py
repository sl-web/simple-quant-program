"""每日信号管线。

流程与回测共用 strategy / execution 两个模块，只是把"撮合"
换成了"生成清单 + 推送 + 留档"。这是文档 §4.4 口径一致要求的落点。
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from ..config import Config
from ..data.store import BarStore
from ..data.universe import tradable_codes
from ..domain import BUY, HOLD, SELL, WATCH, Signal
from ..execution.sizing import build_orders, weights_from_positions
from ..factors.momentum import momentum_row
from ..strategy.rotation import build_targets
from .holdings import Holdings
from .ledger import Ledger
from .notify import build_notifier, format_orders


def _action_of(target_w: float, prev_w: float, threshold: float) -> str:
    if target_w - prev_w > threshold:
        return BUY
    if prev_w - target_w > threshold:
        return SELL
    return HOLD if target_w > 0 else WATCH


def daily_signal(
    config: Config,
    as_of: pd.Timestamp | str | None = None,
    push: bool = True,
    persist: bool = True,
) -> dict:
    store = BarStore(config.data.cache_dir)
    bars = store.load_many(config.codes)
    close = store.close_matrix(config.codes)

    if close.empty:
        raise RuntimeError(
            "本地没有行情缓存。先执行 `etfm fetch`，"
            "或确认 config.yaml 的 data.source 设置。"
        )

    day = pd.Timestamp(as_of) if as_of else close.index[-1]
    if day > close.index[-1]:
        print(f"[warn] {day.date()} 无行情，回退到最近交易日 {close.index[-1].date()}")
        day = close.index[-1]

    mom = momentum_row(close, day, config.strategy.momentum_window)
    if mom.empty:
        raise RuntimeError(f"{day.date()} 动量数据不足，需要至少 {config.strategy.momentum_window} 个交易日历史")

    ok = tradable_codes(bars, day, config.data.min_turnover_20d)
    targets = build_targets(mom, config, ok)

    prices = {
        c: float(v)
        for c, v in close.loc[day].items()
        if pd.notna(v) and v > 0
    }

    holdings = Holdings.load(config.base_dir / "holdings.yaml")
    nav = holdings.nav(prices) or config.backtest.initial_cash
    prev_weights, _ = weights_from_positions(holdings.positions, prices)

    orders = build_orders(
        targets, holdings.positions, nav, prices, config.cost, config.strategy, config.name_of
    )

    signals = [
        Signal(
            trade_date=day.date(),
            code=t.code,
            target_weight=t.weight,
            prev_weight=prev_weights.get(t.code, 0.0),
            action=_action_of(t.weight, prev_weights.get(t.code, 0.0), config.strategy.weight_threshold),
            reason=t.reason,
        )
        for t in targets
    ]

    total_fee = sum(o.est_fee for o in orders)

    ids: list[int] = []
    if persist:
        ledger = Ledger(config.ledger.db_path)
        ids = ledger.save_signals(day.date(), signals, config.name_of, prices)

    message = format_orders(day.strftime("%Y-%m-%d"), orders, total_fee)
    if push:
        title = f"调仓提醒 {day.strftime('%m-%d')} · {len(orders)} 笔" if orders else f"{day.strftime('%m-%d')} 无调仓"
        build_notifier(config.notify).send(title, message)

    return {
        "date": day.date(),
        "targets": targets,
        "orders": orders,
        "signals": signals,
        "nav": nav,
        "total_fee": total_fee,
        "signal_ids": ids,
        "message": message,
    }
