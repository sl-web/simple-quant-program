"""API 服务层：把现有 config / 回测 / 信号 / 记账能力包装成 JSON。

原则：不在这里重算任何业务口径。指标来自 backtest.metrics，信号来自
live.pipeline，持仓来自 holdings.yaml —— 保证 Web、CLI、静态看板三处同源。
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from ..backtest.engine import Backtester
from ..config import Config, load_config
from ..data.store import BarStore
from ..domain import ACTION_LABEL, HOLD, WATCH
from ..live.holdings import Holdings
from ..live.ledger import Ledger
from ..live.pipeline import daily_signal

MAX_POINTS = 600
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL = 30.0


# ------------------------------------------------------------------ 基础工具


def _f(value: Any) -> float | None:
    """把 NaN / inf 转成 None，保证 JSON 合法。"""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _downsample(series: pd.Series, max_points: int = MAX_POINTS) -> pd.Series:
    if len(series) <= max_points:
        return series
    step = math.ceil(len(series) / max_points)
    sampled = series.iloc[::step]
    if sampled.index[-1] != series.index[-1]:
        sampled = pd.concat([sampled, series.iloc[[-1]]])
    return sampled


def _dates(index: pd.DatetimeIndex) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in index]


def _cached(key: str, builder):
    hit = _CACHE.get(key)
    now = time.time()
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    value = builder()
    _CACHE[key] = (now, value)
    return value


def clear_cache() -> None:
    _CACHE.clear()


def _strategy_params(cfg: Config) -> dict:
    s = cfg.strategy
    return {
        "name": s.name,
        "momentum_window": s.momentum_window,
        "top_n": s.top_n,
        "weights": list(s.weights),
        "max_risk_weight": s.max_risk_weight,
        "min_momentum": s.min_momentum,
        "weight_threshold": s.weight_threshold,
        "defensive_code": s.defensive_code,
        "rebalance_rule": s.rebalance_rule,
    }


def _cost_params(cfg: Config) -> dict:
    c = cfg.cost
    return {
        "commission_rate": c.commission_rate,
        "commission_min": c.commission_min,
        "stamp_duty": c.stamp_duty,
        "slippage": c.slippage,
    }


def _order_dict(o, cfg: Config, target_reason: dict[str, str]) -> dict:
    return {
        "code": o.code,
        "name": o.name,
        "side": o.side,
        "side_label": ACTION_LABEL.get(o.side, o.side),
        "shares": int(o.shares),
        "ref_price": _f(o.ref_price),
        "est_amount": _f(o.est_amount),
        "est_fee": _f(o.est_fee),
        "note": o.note,
        "reason": target_reason.get(o.code, ""),
    }


def _target_dict(t, names: dict[str, str], sig_map: dict) -> dict:
    s = sig_map.get(t.code)
    return {
        "code": t.code,
        "name": names.get(t.code, t.code),
        "target_weight": _f(t.weight),
        "prev_weight": _f(s.prev_weight) if s else 0.0,
        "action": s.action if s else (HOLD if t.weight > 0 else WATCH),
        "action_label": ACTION_LABEL.get(
            s.action if s else (HOLD if t.weight > 0 else WATCH), ""
        ),
        "reason": t.reason,
    }


# ------------------------------------------------------------------ 数据加载


def _load(cfg: Config):
    store = BarStore(cfg.data.cache_dir)
    bars = store.load_many(cfg.codes)
    close = store.close_matrix(cfg.codes)
    if close.empty:
        raise RuntimeError("本地没有行情缓存，请先执行 `etfm fetch` 或在页面上点击更新数据。")
    bench_df = store.load(cfg.backtest.benchmark)
    bench = bench_df["close"] if not bench_df.empty else None
    return store, bars, close, bench


def _latest_prices(close: pd.DataFrame) -> tuple[pd.Timestamp, dict[str, float]]:
    asof = close.index[-1]
    prices = {
        c: float(v) for c, v in close.loc[asof].items() if pd.notna(v) and v > 0
    }
    return asof, prices


# ------------------------------------------------------------------ 概览


def overview(cfg: Config, force: bool = False) -> dict:
    key = f"overview:{cfg.base_dir}"

    def build() -> dict:
        store, bars, close, bench = _load(cfg)
        bt = Backtester(cfg, bars, close, bench).run()
        sig = daily_signal(cfg, push=False, persist=False)
        asof, prices = _latest_prices(close)

        holdings = Holdings.load(cfg.base_dir / "holdings.yaml")
        total_mv = sum(
            p.shares * prices.get(c, 0.0) for c, p in holdings.positions.items()
        )
        total_assets = total_mv + holdings.cash
        ledger = Ledger(cfg.ledger.db_path)

        def target_weight(code: str) -> float:
            for t in sig["targets"]:
                if t.code == code:
                    return t.weight
            return 0.0

        m = bt.metrics
        eq = _downsample(bt.equity)
        bench_curve = (
            _downsample(bt.benchmark.reindex(bt.equity.index).ffill())
            if bt.benchmark is not None and not bt.benchmark.empty
            else None
        )
        base = float(bt.equity.iloc[0])

        history = []
        for plan in reversed(bt.plans[-6:]):
            for o in plan.orders:
                history.append(
                    {
                        "date": plan.trade_date.isoformat(),
                        "side": o.side,
                        "side_label": ACTION_LABEL.get(o.side, o.side),
                        "code": o.code,
                        "name": o.name,
                        "shares": int(o.shares),
                        "slippage": _f(cfg.cost.slippage),
                    }
                )
        history = history[:10]

        risk_weight = sum(
            t.weight
            for t in sig["targets"]
            if t.code != cfg.strategy.defensive_code
        )

        return {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "data_asof": asof.date().isoformat(),
            "source": cfg.data.source,
            "is_demo": cfg.data.source == "mock",
            "stale": (date.today() - asof.date()).days > 5,
            "strategy": _strategy_params(cfg),
            "cost": _cost_params(cfg),
            "kpis": {
                "annual_return": _f(m["annual_return"]),
                "max_drawdown": _f(m["max_drawdown"]),
                "sharpe": _f(m["sharpe"]),
                "calmar": _f(m["calmar"]),
                "volatility": _f(m["volatility"]),
                "win_rate": _f(m["win_rate"]),
                "excess_return": _f(m["excess_return"]),
                "annual_turnover": _f(m["annual_turnover"]),
                "total_return": _f(m["total_return"]),
                "benchmark_annual": _f(m["benchmark_annual"]),
                "risk_weight": _f(risk_weight),
            },
            "equity": {
                "dates": _dates(eq.index),
                "strategy": [round(v / base - 1, 6) for v in eq.values],
                "benchmark": (
                    [round(v / base - 1, 6) for v in bench_curve.values]
                    if bench_curve is not None
                    else []
                ),
            },
            "orders": [
                _order_dict(o, cfg, {t.code: t.reason for t in sig["targets"]})
                for o in sig["orders"]
            ],
            "targets": [
                _target_dict(t, cfg.name_of, {s.code: s for s in sig["signals"]})
                for t in sig["targets"]
            ],
            "history": history,
            "status": {
                "label": "等待人工执行" if ledger.unfilled() else "已执行",
                "state": "waiting" if ledger.unfilled() else "done",
                "pending": len(ledger.unfilled()),
            },
            "positions": {
                "cash": _f(holdings.cash),
                "total_mv": _f(total_mv),
                "position_ratio": _f(total_mv / total_assets) if total_assets else 0.0,
            },
            "counts": {
                "rebalances": len(bt.plans),
                "fills": len(bt.fills),
                "total_fee": _f(sum(f.fee for f in bt.fills)),
            },
        }

    if force:
        _CACHE.pop(key, None)
    return _cached(key, build)


# ------------------------------------------------------------------ 今日信号


def signal_payload(cfg: Config, as_of: str | None = None, persist: bool = False) -> dict:
    sig = daily_signal(cfg, as_of=as_of, push=False, persist=persist)
    sig_map = {s.code: s for s in sig["signals"]}
    reasons = {t.code: t.reason for t in sig["targets"]}
    ledger = Ledger(cfg.ledger.db_path)
    risk_weight = sum(
        t.weight for t in sig["targets"] if t.code != cfg.strategy.defensive_code
    )

    if persist:
        clear_cache()

    return {
        "date": sig["date"].isoformat(),
        "nav": _f(sig["nav"]),
        "total_fee": _f(sig["total_fee"]),
        "top_n": cfg.strategy.top_n,
        "defensive_code": cfg.strategy.defensive_code,
        "targets": [_target_dict(t, cfg.name_of, sig_map) for t in sig["targets"]],
        "orders": [_order_dict(o, cfg, reasons) for o in sig["orders"]],
        "signal_ids": sig["signal_ids"],
        "target_total": _f(sum(t.weight for t in sig["targets"])),
        "risk_weight": _f(risk_weight),
        "min_commission_count": sum(
            1 for o in sig["orders"] if "最低佣金" in (o.note or "")
        ),
        "status": {
            "label": "等待人工执行" if ledger.unfilled() else "已执行",
            "state": "waiting" if ledger.unfilled() else "done",
            "pending": len(ledger.unfilled()),
        },
    }


# ------------------------------------------------------------------ 持仓


def positions_payload(cfg: Config) -> dict:
    store, bars, close, bench = _load(cfg)
    asof, prices = _latest_prices(close)
    holdings = Holdings.load(cfg.base_dir / "holdings.yaml")

    rows = []
    total_mv = 0.0
    total_cost = 0.0
    for code, pos in sorted(holdings.positions.items()):
        price = prices.get(code)
        if not price or pos.shares <= 0:
            rows.append(
                {
                    "code": code,
                    "name": cfg.name_of.get(code, code),
                    "shares": int(pos.shares),
                    "cost_price": _f(pos.cost_price),
                    "price": _f(price),
                    "market_value": 0.0,
                    "cost_amount": _f(pos.shares * pos.cost_price),
                    "pnl": _f(-pos.shares * pos.cost_price),
                    "pnl_pct": -1.0,
                    "weight": 0.0,
                }
            )
            continue
        mv = pos.shares * price
        cost = pos.shares * pos.cost_price
        rows.append(
            {
                "code": code,
                "name": cfg.name_of.get(code, code),
                "shares": int(pos.shares),
                "cost_price": _f(pos.cost_price),
                "price": _f(price),
                "market_value": _f(mv),
                "cost_amount": _f(cost),
                "pnl": _f(mv - cost),
                "pnl_pct": _f((mv - cost) / cost) if cost > 0 else 0.0,
                "weight": 0.0,
            }
        )
        total_mv += mv
        total_cost += cost

    for r in rows:
        r["weight"] = _f(r["market_value"] / total_mv) if total_mv > 0 else 0.0
    rows.sort(key=lambda r: r["market_value"], reverse=True)

    total_assets = total_mv + holdings.cash
    return {
        "data_asof": asof.date().isoformat(),
        "cash": _f(holdings.cash),
        "summary": {
            "total_mv": _f(total_mv),
            "total_cost": _f(total_cost),
            "total_pnl": _f(total_mv - total_cost),
            "pnl_pct": _f((total_mv - total_cost) / total_cost) if total_cost else 0.0,
            "position_ratio": _f(total_mv / total_assets) if total_assets else 0.0,
            "total_assets": _f(total_assets),
        },
        "rows": rows,
        "available_codes": [
            {"code": a.code, "name": a.name} for a in cfg.universe
        ],
    }


def save_positions(cfg: Config, cash: float, positions: list[dict]) -> dict:
    valid = {a.code for a in cfg.universe}
    seen: set[str] = set()
    cleaned = []
    for item in positions:
        code = str(item.get("code", "")).strip()
        if not code:
            continue
        if code not in valid:
            raise ValueError(f"标的 {code} 不在 config.yaml 的 universe 中")
        if code in seen:
            raise ValueError(f"标的 {code} 重复")
        shares = int(item.get("shares", 0))
        cost_price = float(item.get("cost_price", 0.0))
        if shares < 0 or cost_price < 0:
            raise ValueError("份额与成本价不能为负")
        if shares == 0:
            continue
        seen.add(code)
        cleaned.append({"code": code, "shares": shares, "cost_price": round(cost_price, 4)})

    path = cfg.base_dir / "holdings.yaml"
    header = (
        "# 当前持仓镜像。由 Web 界面或手工编辑维护。\n"
        "# 账户真值以券商 App 为准；本文件只用于计算权重差。\n\n"
    )
    body = yaml.safe_dump(
        {"cash": round(float(cash), 2), "positions": cleaned},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    path.write_text(header + body, encoding="utf-8")
    clear_cache()
    return positions_payload(cfg)


# ------------------------------------------------------------------ 回测


def override_config(
    cfg: Config,
    *,
    momentum_window: int | None = None,
    top_n: int | None = None,
    max_risk_weight: float | None = None,
    commission_rate: float | None = None,
    commission_min: float | None = None,
    slippage: float | None = None,
    start: str | None = None,
    end: str | None = None,
) -> Config:
    strategy = cfg.strategy
    cost = cfg.cost
    bt = cfg.backtest

    if momentum_window is not None:
        if not 5 <= momentum_window <= 250:
            raise ValueError("动量窗口需在 5–250 个交易日之间")
        strategy = replace(strategy, momentum_window=int(momentum_window))
    if top_n is not None:
        if not 1 <= top_n <= len(cfg.strategy.weights):
            raise ValueError(f"持有数量需在 1–{len(cfg.strategy.weights)} 之间")
        strategy = replace(strategy, top_n=int(top_n))
    if max_risk_weight is not None:
        if not 0 < max_risk_weight <= 1:
            raise ValueError("风险仓位上限需在 (0, 1] 之间")
        strategy = replace(strategy, max_risk_weight=float(max_risk_weight))
    if commission_rate is not None:
        if commission_rate < 0:
            raise ValueError("佣金费率不能为负")
        cost = replace(cost, commission_rate=float(commission_rate))
    if commission_min is not None:
        if commission_min < 0:
            raise ValueError("最低佣金不能为负")
        cost = replace(cost, commission_min=float(commission_min))
    if slippage is not None:
        if not 0 <= slippage <= 0.02:
            raise ValueError("滑点需在 0–2% 之间")
        cost = replace(cost, slippage=float(slippage))
    if start or end:
        bt = replace(bt, start=start or bt.start, end=end or bt.end)

    return replace(cfg, strategy=strategy, cost=cost, backtest=bt)


def run_backtest(cfg: Config, **overrides) -> dict:
    cfg2 = override_config(cfg, **overrides)
    key = (
        f"bt:{cfg2.strategy.momentum_window}:{cfg2.strategy.top_n}:"
        f"{cfg2.strategy.max_risk_weight}:{cfg2.cost.commission_rate}:"
        f"{cfg2.cost.commission_min}:{cfg2.cost.slippage}:"
        f"{cfg2.backtest.start}:{cfg2.backtest.end}"
    )

    def build() -> dict:
        store, bars, close, bench = _load(cfg2)
        bt = Backtester(cfg2, bars, close, bench).run()
        eq = _downsample(bt.equity)
        bench_curve = (
            _downsample(bt.benchmark.reindex(bt.equity.index).ffill())
            if bt.benchmark is not None and not bt.benchmark.empty
            else None
        )
        base = float(bt.equity.iloc[0])
        dd = _downsample(bt.equity / bt.equity.cummax() - 1)
        m = bt.metrics

        plans = []
        for plan in bt.plans[-12:]:
            plans.append(
                {
                    "date": plan.trade_date.isoformat(),
                    "orders": [
                        {
                            "code": o.code,
                            "name": o.name,
                            "side": o.side,
                            "side_label": ACTION_LABEL.get(o.side, o.side),
                            "shares": int(o.shares),
                            "ref_price": _f(o.ref_price),
                            "est_amount": _f(o.est_amount),
                            "est_fee": _f(o.est_fee),
                            "note": o.note,
                        }
                        for o in plan.orders
                    ],
                }
            )

        return {
            "params": {
                "initial_cash": _f(cfg2.backtest.initial_cash),
                "start": cfg2.backtest.start,
                "end": cfg2.backtest.end,
                "benchmark": cfg2.backtest.benchmark,
                "strategy": _strategy_params(cfg2),
                "cost": _cost_params(cfg2),
            },
            "metrics": {
                "annual_return": _f(m["annual_return"]),
                "max_drawdown": _f(m["max_drawdown"]),
                "sharpe": _f(m["sharpe"]),
                "calmar": _f(m["calmar"]),
                "volatility": _f(m["volatility"]),
                "win_rate": _f(m["win_rate"]),
                "excess_return": _f(m["excess_return"]),
                "annual_turnover": _f(m["annual_turnover"]),
                "total_return": _f(m["total_return"]),
                "benchmark_annual": _f(m["benchmark_annual"]),
            },
            "equity": {
                "dates": _dates(eq.index),
                "strategy": [round(v / base - 1, 6) for v in eq.values],
                "benchmark": (
                    [round(v / base - 1, 6) for v in bench_curve.values]
                    if bench_curve is not None
                    else []
                ),
            },
            "drawdown": {
                "dates": _dates(dd.index),
                "values": [round(v, 6) for v in dd.values],
            },
            "counts": {
                "rebalances": len(bt.plans),
                "fills": len(bt.fills),
                "total_fee": _f(sum(f.fee for f in bt.fills)),
            },
            "plans": plans,
        }

    return _cached(key, build)


# ------------------------------------------------------------------ 记账


def ledger_signals(cfg: Config, trade_date: str | None = None, limit: int = 50) -> dict:
    ledger = Ledger(cfg.ledger.db_path)
    rows = ledger.list_signals(trade_date, limit)
    return {
        "items": [
            {
                "id": r["id"],
                "trade_date": r["trade_date"],
                "code": r["code"],
                "name": r["name"],
                "target_weight": _f(r["target_weight"]),
                "prev_weight": _f(r["prev_weight"]),
                "action": r["action"],
                "action_label": ACTION_LABEL.get(r["action"], r["action"]),
                "reason": r["reason"],
                "close_price": _f(r["close_price"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ],
        "avg_slippage": _f(ledger.avg_slippage()),
    }


def unfilled(cfg: Config) -> dict:
    ledger = Ledger(cfg.ledger.db_path)
    rows = ledger.unfilled()
    return {
        "items": [
            {
                "id": r["id"],
                "trade_date": r["trade_date"],
                "code": r["code"],
                "name": r["name"],
                "action": r["action"],
                "action_label": ACTION_LABEL.get(r["action"], r["action"]),
                "target_weight": _f(r["target_weight"]),
                "close_price": _f(r["close_price"]),
                "prev_weight": _f(r["prev_weight"]),
            }
            for r in rows
        ],
        "avg_slippage": _f(ledger.avg_slippage()),
    }


def record_fill(
    cfg: Config,
    signal_id: int,
    shares: int,
    price: float,
    fee: float,
    filled_at: str = "",
) -> dict:
    if shares <= 0:
        raise ValueError("成交份数必须为正")
    if price <= 0:
        raise ValueError("成交价必须为正")
    ledger = Ledger(cfg.ledger.db_path)
    slip = ledger.record_fill(
        signal_id=signal_id,
        shares=int(shares),
        fill_price=float(price),
        fee=float(fee),
        filled_at=filled_at or datetime.now().strftime("%Y-%m-%d %H:%M"),
    )
    clear_cache()
    return {"slippage": _f(slip), "signal_id": signal_id}


# ------------------------------------------------------------------ 数据与健康


def fetch_data(cfg: Config, end: str | None = None) -> dict:
    from ..data.akshare_provider import build_provider

    provider = build_provider(cfg.data.source)
    store = BarStore(cfg.data.cache_dir)
    results = []
    for asset in cfg.universe:
        try:
            df = store.update(provider, asset.code, cfg.data.start_date, end)
            results.append(
                {
                    "code": asset.code,
                    "name": asset.name,
                    "rows": len(df),
                    "start": df.index.min().date().isoformat() if len(df) else None,
                    "end": df.index.max().date().isoformat() if len(df) else None,
                    "ok": True,
                }
            )
        except Exception as exc:  # 单只失败不阻断其他标的
            results.append(
                {
                    "code": asset.code,
                    "name": asset.name,
                    "rows": 0,
                    "ok": False,
                    "error": str(exc),
                }
            )
    clear_cache()
    return {"source": provider.name, "items": results}


def health(cfg: Config) -> dict:
    store = BarStore(cfg.data.cache_dir)
    close = store.close_matrix(cfg.codes)
    asof = close.index[-1].date() if not close.empty else None
    return {
        "ok": True,
        "source": cfg.data.source,
        "data_asof": asof.isoformat() if asof else None,
        "stale": (date.today() - asof).days > 5 if asof else True,
        "codes": len(cfg.codes),
        "rows": int(len(close)),
    }


def config_payload(cfg: Config) -> dict:
    return {
        "strategy": _strategy_params(cfg),
        "cost": _cost_params(cfg),
        "backtest": {
            "initial_cash": _f(cfg.backtest.initial_cash),
            "start": cfg.backtest.start,
            "end": cfg.backtest.end,
            "benchmark": cfg.backtest.benchmark,
        },
        "data": {
            "source": cfg.data.source,
            "start_date": cfg.data.start_date,
            "adjust": cfg.data.adjust,
            "min_turnover_20d": _f(cfg.data.min_turnover_20d),
        },
        "universe": [{"code": a.code, "name": a.name, "kind": a.kind} for a in cfg.universe],
        "notify": {"channel": cfg.notify.channel},
    }


def load(config_path: str | Path | None = None) -> Config:
    return load_config(config_path)
