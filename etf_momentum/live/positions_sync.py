"""执行后的持仓同步与对账。

设计原则：**券商查询是唯一真值**。`holdings.yaml` 只是执行后的派生镜像，
成交落地后由这里原子重写；对账只报告差异，不擅自覆盖（P0）。
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from ..config import Config
from ..domain import BUY, Position
from .holdings import Holdings

HEADER = (
    "# 当前持仓镜像。由 Web 界面或自动执行后写入。\n"
    "# 账户真值以券商 App 为准；本文件只用于计算权重差。\n\n"
)


def save_holdings(path: str | Path, holdings: Holdings) -> None:
    """原子写：先写临时文件再 os.replace，避免半截文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "cash": round(float(holdings.cash), 2),
        "positions": [
            {
                "code": pos.code,
                "shares": int(pos.shares),
                "cost_price": round(float(pos.cost_price), 4),
            }
            for pos in sorted(holdings.positions.values(), key=lambda p: p.code)
            if pos.shares > 0
        ],
    }
    text = HEADER + yaml.safe_dump(
        payload, allow_unicode=True, sort_keys=False, default_flow_style=False
    )
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)


def apply_fill(
    cfg: Config,
    *,
    code: str,
    side: str,
    shares: int,
    price: float,
    fee: float,
) -> dict:
    """把一笔成交落到持仓镜像：更新现金、持仓、加权成本。"""
    path = cfg.base_dir / "holdings.yaml"
    holdings = Holdings.load(path)

    amount = shares * price
    if side == BUY:
        holdings.cash -= amount + fee
        pos = holdings.positions.get(code) or Position(code=code)
        total_cost = pos.shares * pos.cost_price + amount + fee
        new_shares = pos.shares + shares
        pos.shares = new_shares
        pos.cost_price = (total_cost / new_shares) if new_shares > 0 else 0.0
        holdings.positions[code] = pos
    else:
        holdings.cash += amount - fee
        pos = holdings.positions.get(code)
        if pos is not None:
            pos.shares -= shares
            if pos.shares <= 0:
                holdings.positions.pop(code, None)

    holdings.cash = round(holdings.cash, 2)
    save_holdings(path, holdings)
    return {
        "cash": holdings.cash,
        "code": code,
        "shares": holdings.positions.get(code).shares if code in holdings.positions else 0,
    }


def reconcile(
    cfg: Config,
    *,
    broker_cash: float,
    broker_positions: dict[str, int],
) -> dict:
    """本地镜像 vs 券商真值的差异清单。只报告，不自动覆盖。"""
    holdings = Holdings.load(cfg.base_dir / "holdings.yaml")
    diffs: list[dict] = []

    codes = set(holdings.positions) | set(broker_positions)
    for code in sorted(codes):
        local = holdings.positions.get(code).shares if code in holdings.positions else 0
        remote = int(broker_positions.get(code, 0))
        if local != remote:
            diffs.append(
                {
                    "kind": "position",
                    "code": code,
                    "local": local,
                    "remote": remote,
                    "diff": local - remote,
                }
            )

    if abs(holdings.cash - broker_cash) > 0.01:
        diffs.append(
            {
                "kind": "cash",
                "local": round(holdings.cash, 2),
                "remote": round(float(broker_cash), 2),
                "diff": round(holdings.cash - float(broker_cash), 2),
            }
        )

    return {
        "diffs": diffs,
        "applied": False,
        "checked_codes": len(codes),
        "local_cash": round(holdings.cash, 2),
        "remote_cash": round(float(broker_cash), 2),
    }
