"""动量轮动 → 目标权重，文档 §4.2。

权重推导（关键：让 weights 的相对比例与 max_risk_weight 上限同时成立）：

    风险仓总权重 R = min(Σ weights[:k], max_risk_weight)
    第 i 名权重     = weights[i] × R / Σ weights[:k]
    防御仓权重      = 1 − R

于是：
    k=3 → 0.7/1.0 缩放 → 24.5% / 24.5% / 21.0%，防御 30%
    k=2 → 0.7/0.7 不缩放 → 35% / 35%，       防御 30%
    k=1 → 0.35，                              防御 65%
    k=0 → 全部防御仓
"""

from __future__ import annotations

import pandas as pd

from ..config import Config
from ..domain import Target
from ..factors.momentum import rank_desc


def risky_codes(config: Config) -> list[str]:
    """风险资产候选。防御标的（国债）不参与动量排名。"""
    return [a.code for a in config.universe if a.code != config.strategy.defensive_code]


def build_targets(
    momentum: pd.Series,
    config: Config,
    tradable: set[str] | None = None,
) -> list[Target]:
    """输入某日动量截面，输出全池的目标权重（含 0 权重项，便于下游识别观望）。"""
    s = config.strategy
    names = config.name_of
    defensive = s.defensive_code

    candidates = [c for c in risky_codes(config) if c in momentum.index]
    if tradable is not None:
        excluded = [c for c in candidates if c not in tradable]
        candidates = [c for c in candidates if c in tradable]
    else:
        excluded = []

    values = momentum[candidates].sort_values(ascending=False)
    ranks = rank_desc(values)

    selected: list[str] = []
    for code in values.index:
        if len(selected) >= s.top_n:
            break
        if values[code] > s.min_momentum:
            selected.append(code)

    risk_total = 0.0
    weights: dict[str, float] = {}
    if selected:
        raw = sum(s.weights[: len(selected)])
        risk_total = min(raw, s.max_risk_weight)
        for i, code in enumerate(selected):
            weights[code] = s.weights[i] * risk_total / raw

    weights[defensive] = weights.get(defensive, 0.0) + (1.0 - risk_total)

    targets: list[Target] = []
    for code in selected:
        r = int(ranks[code])
        targets.append(
            Target(
                code=code,
                weight=round(weights[code], 6),
                reason=f"{s.momentum_window} 日动量排名第 {r}，窗口收益 {values[code]:+.1%}",
            )
        )

    for code in excluded:
        targets.append(Target(code=code, weight=0.0, reason="近 20 日均成交额不足，已剔除"))

    for code in values.index:
        if code in selected:
            continue
        r = int(ranks[code])
        targets.append(
            Target(
                code=code,
                weight=0.0,
                reason=f"{s.momentum_window} 日动量排名第 {r}，窗口收益 {values[code]:+.1%}，未入选",
            )
        )

    targets.append(
        Target(
            code=defensive,
            weight=round(weights[defensive], 6),
            reason="防御仓：风险资产未满仓部分",
        )
    )

    # 归一化到 1，消除浮点误差
    total = sum(t.weight for t in targets)
    if total > 0 and abs(total - 1.0) > 1e-9:
        targets = [Target(t.code, t.weight / total, t.reason) for t in targets]

    targets.sort(key=lambda t: t.weight, reverse=True)
    return targets
