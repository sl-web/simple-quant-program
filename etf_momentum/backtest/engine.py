"""事件驱动回测引擎。

刻意不用向量化回测：向量化无法准确表达"100 份取整""最低 5 元佣金"
"现金不足买不满"这些离散约束，而这些恰恰是小资金策略的真实成本来源。
逐日循环慢一点，但算出来的数字敢用。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from ..config import Config
from ..data.universe import tradable_codes
from ..domain import BUY, HOLD, SELL, WATCH, Fill, Position, RebalancePlan, Signal
from ..execution.sizing import build_orders, weights_from_positions
from ..factors.momentum import momentum_row
from ..strategy.rotation import build_targets
from .metrics import TRADING_DAYS, annual_turnover, summarize


@dataclass
class BacktestResult:
    equity: pd.Series
    benchmark: pd.Series
    fills: list[Fill] = field(default_factory=list)
    plans: list[RebalancePlan] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)


def _month_end_days(index: pd.DatetimeIndex) -> set[pd.Timestamp]:
    if len(index) == 0:
        return set()
    key = index.to_period("M")
    s = pd.Series(index, index=list(key))
    return set(s.groupby(level=0).max())


def _action_of(target_w: float, prev_w: float, threshold: float) -> str:
    if target_w - prev_w > threshold:
        return BUY
    if prev_w - target_w > threshold:
        return SELL
    if target_w > 0:
        return HOLD
    return WATCH


class Backtester:
    def __init__(
        self,
        config: Config,
        bars: dict[str, pd.DataFrame],
        close: pd.DataFrame,
        benchmark_close: pd.Series | None = None,
    ) -> None:
        self.config = config
        self.bars = bars
        self.close = close
        self.benchmark_close = benchmark_close
        self.cash = config.backtest.initial_cash
        self.positions: dict[str, Position] = {}

    # ---------- 账户 ----------

    def _nav(self, prices: dict[str, float]) -> float:
        mv = sum(
            p.shares * prices.get(code, 0.0) for code, p in self.positions.items()
        )
        return self.cash + mv

    def _sell(self, code: str, shares: int, price: float, day: pd.Timestamp) -> Fill | None:
        pos = self.positions.get(code)
        if not pos or pos.shares <= 0:
            return None
        shares = min(shares, pos.shares)
        if shares <= 0:
            return None

        exec_price = self.config.cost.sell_price(price)
        amount = shares * exec_price
        fee = self.config.cost.fee(amount, SELL)

        self.cash += amount - fee
        pos.shares -= shares
        if pos.shares == 0:
            self.positions.pop(code, None)

        return Fill(code=code, side=SELL, shares=shares, price=round(exec_price, 4),
                    fee=fee, filled_at=day.strftime("%Y-%m-%d"))

    def _buy(self, code: str, shares: int, price: float, day: pd.Timestamp) -> Fill | None:
        exec_price = self.config.cost.buy_price(price)

        # 现金约束：买不满就按整手缩减，绝不允许现金为负
        lots = int(math.floor(shares / 100.0) * 100)
        while lots >= 100:
            amount = lots * exec_price
            fee = self.config.cost.fee(amount, BUY)
            if amount + fee <= self.cash + 1e-9:
                break
            lots -= 100
        if lots < 100:
            return None

        amount = lots * exec_price
        fee = self.config.cost.fee(amount, BUY)
        self.cash -= amount + fee

        pos = self.positions.get(code, Position(code=code))
        total_cost = pos.shares * pos.cost_price + amount + fee
        pos.shares += lots
        pos.cost_price = total_cost / pos.shares
        self.positions[code] = pos

        return Fill(code=code, side=BUY, shares=lots, price=round(exec_price, 4),
                    fee=fee, filled_at=day.strftime("%Y-%m-%d"))

    # ---------- 调仓 ----------

    def _rebalance(self, day: pd.Timestamp) -> RebalancePlan | None:
        cfg = self.config
        mom = momentum_row(self.close, day, cfg.strategy.momentum_window)
        if mom.empty:
            return None

        prices = {
            c: float(v)
            for c, v in self.close.loc[day].items()
            if pd.notna(v) and v > 0
        }
        if not prices:
            return None

        ok_codes = tradable_codes(self.bars, day, cfg.data.min_turnover_20d)
        targets = build_targets(mom, cfg, ok_codes)

        prev_weights, nav = weights_from_positions(self.positions, prices)
        if nav <= 0:
            nav = self.cash

        orders = build_orders(
            targets, self.positions, nav, prices, cfg.cost, cfg.strategy, cfg.name_of
        )

        signals = [
            Signal(
                trade_date=day.date(),
                code=t.code,
                target_weight=t.weight,
                prev_weight=prev_weights.get(t.code, 0.0),
                action=_action_of(t.weight, prev_weights.get(t.code, 0.0), cfg.strategy.weight_threshold),
                reason=t.reason,
            )
            for t in targets
        ]

        for o in orders:
            price = prices.get(o.code)
            if price is None:
                continue
            if o.side == SELL:
                f = self._sell(o.code, o.shares, price, day)
            else:
                f = self._buy(o.code, o.shares, price, day)
            if f:
                self._fills.append(f)

        return RebalancePlan(trade_date=day.date(), targets=targets, signals=signals, orders=orders)

    # ---------- 主循环 ----------

    def run(self) -> BacktestResult:
        cfg = self.config
        idx = self.close.loc[cfg.backtest.start : cfg.backtest.end].index
        if len(idx) == 0:
            raise ValueError("回测区间内没有行情数据")

        rebal_days = _month_end_days(idx)
        self._fills: list[Fill] = []
        plans: list[RebalancePlan] = []
        equity: list[float] = []

        for day in idx:
            prices = {
                c: float(v)
                for c, v in self.close.loc[day].items()
                if pd.notna(v) and v > 0
            }

            if day in rebal_days:
                plan = self._rebalance(day)
                if plan:
                    plans.append(plan)

            equity.append(self._nav(prices))

        eq = pd.Series(equity, index=idx, name="equity")

        bench = pd.Series(dtype="float64")
        if self.benchmark_close is not None and not self.benchmark_close.empty:
            b = self.benchmark_close.reindex(idx).ffill().dropna()
            if len(b) > 1:
                bench = (b / b.iloc[0]) * cfg.backtest.initial_cash
                bench.name = "benchmark"

        metrics = summarize(eq, bench if not bench.empty else None)
        metrics["annual_turnover"] = annual_turnover(
            self._fills,
            float(eq.mean()) if len(eq) else 0.0,
            len(eq) / TRADING_DAYS,
        )

        return BacktestResult(
            equity=eq,
            benchmark=bench,
            fills=self._fills,
            plans=plans,
            metrics=metrics,
        )
