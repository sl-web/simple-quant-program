"""绩效指标，文档 §5.4 FR-11。

全部口径在这里定义一次，看板与报告都从这里取数，
避免出现"总览页 8.86%、回测页 11.42%"这种两处对不上的情况。
"""

from __future__ import annotations

import math

import pandas as pd

TRADING_DAYS = 252
WEEKS_PER_YEAR = 52
RISK_FREE = 0.02


def annual_return(equity: pd.Series) -> float:
    if len(equity) < 2 or equity.iloc[0] <= 0:
        return 0.0
    years = len(equity) / TRADING_DAYS
    if years <= 0:
        return 0.0
    return float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)


def max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    peak = equity.cummax()
    return float((equity / peak - 1).min())


def volatility(equity: pd.Series) -> float:
    rets = equity.pct_change().dropna()
    if rets.empty:
        return 0.0
    return float(rets.std() * math.sqrt(TRADING_DAYS))


def sharpe(equity: pd.Series) -> float:
    rets = equity.pct_change().dropna()
    if len(rets) < 2 or rets.std() == 0:
        return 0.0
    excess = rets.mean() * TRADING_DAYS - RISK_FREE
    return float(excess / (rets.std() * math.sqrt(TRADING_DAYS)))


def weekly_win_rate(equity: pd.Series) -> float:
    """按周结算的胜率，与文档 §5.4 的"周胜率"一致。"""
    if equity.empty:
        return 0.0
    weekly = equity.resample("W").last().pct_change().dropna()
    if weekly.empty:
        return 0.0
    return float((weekly > 0).sum() / len(weekly))


def annual_turnover(
    fills, avg_equity: float, years: float
) -> float:
    """年换手率，文档 §5.4 FR-11。

    口径：区间内买卖成交金额合计 / 平均资产 / 年数。
    用"买卖合计"而不是单边，是为了让数字直接对应实际付出的佣金规模。
    """
    if avg_equity <= 0 or years <= 0:
        return 0.0
    traded = sum(abs(f.shares) * f.price for f in fills)
    return float(traded / avg_equity / years)


def summarize(equity: pd.Series, benchmark: pd.Series | None = None) -> dict[str, float]:
    ann = annual_return(equity)
    mdd = max_drawdown(equity)
    bench_ann = annual_return(benchmark) if benchmark is not None and len(benchmark) else 0.0

    return {
        "annual_return": ann,
        "max_drawdown": mdd,
        "sharpe": sharpe(equity),
        "calmar": ann / abs(mdd) if mdd < 0 else 0.0,
        "volatility": volatility(equity),
        "win_rate": weekly_win_rate(equity),
        "excess_return": ann - bench_ann,
        "benchmark_annual": bench_ann,
        "total_return": float(equity.iloc[-1] / equity.iloc[0] - 1) if len(equity) > 1 else 0.0,
        "annual_turnover": 0.0,
    }


def format_metrics(m: dict[str, float]) -> str:
    rows = [
        ("年化收益", f"{m['annual_return']:+.2%}"),
        ("最大回撤", f"{m['max_drawdown']:.2%}"),
        ("夏普比率", f"{m['sharpe']:.2f}"),
        ("卡玛比率", f"{m['calmar']:.2f}"),
        ("年化波动", f"{m['volatility']:.2%}"),
        ("周胜率", f"{m['win_rate']:.1%}"),
        ("超额收益", f"{m['excess_return']:+.2%}"),
        ("年换手率", f"{m['annual_turnover']:.2f}x"),
    ]
    width = max(len(k) for k, _ in rows)
    return "\n".join(f"  {k.ljust(width)}  {v:>10}" for k, v in rows)
