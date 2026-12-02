"""配置加载：yaml → 强类型 dataclass。

所有业务参数唯一来源是 config.yaml，代码里不出现魔法数字。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_NAME = "config.yaml"


@dataclass(frozen=True)
class Asset:
    code: str
    name: str
    kind: str


@dataclass(frozen=True)
class StrategyConfig:
    name: str
    momentum_window: int
    top_n: int
    weights: tuple[float, ...]
    max_risk_weight: float
    min_momentum: float
    rebalance_rule: str
    weight_threshold: float
    defensive_code: str

    def __post_init__(self) -> None:
        if len(self.weights) < self.top_n:
            raise ValueError(
                f"weights 长度 {len(self.weights)} 少于 top_n {self.top_n}"
            )
        if not 0 < self.max_risk_weight <= 1:
            raise ValueError("max_risk_weight 必须落在 (0, 1]")
        if self.momentum_window <= 0:
            raise ValueError("momentum_window 必须为正")


@dataclass(frozen=True)
class CostConfig:
    commission_rate: float
    commission_min: float
    stamp_duty: float
    slippage: float

    def buy_price(self, close: float) -> float:
        """买入按滑点上浮，文档 §4.4。"""
        return close * (1 + self.slippage)

    def sell_price(self, close: float) -> float:
        """卖出按滑点下浮。"""
        return close * (1 - self.slippage)

    def fee(self, amount: float, side: str) -> float:
        """佣金 + 印花税。ETF 印花税为 0，但保留字段以便扩展到股票。"""
        commission = max(amount * self.commission_rate, self.commission_min)
        duty = amount * self.stamp_duty if side == "SELL" else 0.0
        return round(commission + duty, 2)

    def hits_min_commission(self, amount: float) -> bool:
        return amount * self.commission_rate <= self.commission_min


@dataclass(frozen=True)
class DataConfig:
    source: str
    cache_dir: Path
    adjust: str
    start_date: str
    min_turnover_20d: float


@dataclass(frozen=True)
class BacktestConfig:
    initial_cash: float
    start: str
    end: str
    benchmark: str


@dataclass(frozen=True)
class NotifyConfig:
    channel: str
    serverchan_key: str


@dataclass(frozen=True)
class LedgerConfig:
    db_path: Path


@dataclass(frozen=True)
class ExecutionConfig:
    """自动下单执行层参数。

    默认必须是 paper：不触达任何券商。实盘需要 mode=live 且 allow_live=true
    双开关同时成立，缺一不可（硬闸门）。
    """

    mode: str = "paper"  # paper | sim | live
    broker: str = "paper"  # paper | qmt
    account_id: str = ""
    allow_live: bool = False
    require_confirm: bool = True
    order_type: str = "limit"
    limit_buffer: float = 0.002
    max_order_amount: float = 50000.0
    max_daily_amount: float = 250000.0
    large_order_threshold: float = 30000.0
    allow_partial_fill: bool = True
    max_slippage: float = 0.01
    sessions: tuple[str, ...] = ("09:30-11:30", "13:00-15:00")
    kill_file: Path = Path("runtime/KILL")
    paper_initial_cash: float = 200000.0

    def __post_init__(self) -> None:
        if self.mode not in {"paper", "sim", "live"}:
            raise ValueError(f"execution.mode 非法：{self.mode}（paper|sim|live）")
        if self.broker not in {"paper", "qmt"}:
            raise ValueError(f"execution.broker 非法：{self.broker}（paper|qmt）")
        if self.mode == "live" and not self.allow_live:
            raise ValueError(
                "实盘需要 mode=live 且 allow_live=true 双开关同时打开；"
                "这是防止误触真实资金的硬闸门。"
            )
        if self.broker == "paper" and self.mode == "live":
            raise ValueError("broker=paper 不支持 mode=live")
        if self.max_order_amount <= 0 or self.max_daily_amount <= 0:
            raise ValueError("execution 金额上限必须为正")
        if self.max_daily_amount < self.max_order_amount:
            raise ValueError("execution.max_daily_amount 不能小于 max_order_amount")
        if self.large_order_threshold < 0:
            raise ValueError("execution.large_order_threshold 不能为负")
        if not 0 <= self.limit_buffer <= 0.05:
            raise ValueError("execution.limit_buffer 需在 0–5% 之间")
        for window in self.sessions:
            if "-" not in window:
                raise ValueError(f"execution.sessions 格式应为 HH:MM-HH:MM：{window}")

    @property
    def is_live(self) -> bool:
        return self.mode == "live"


@dataclass(frozen=True)
class Config:
    strategy: StrategyConfig
    universe: tuple[Asset, ...]
    cost: CostConfig
    data: DataConfig
    backtest: BacktestConfig
    notify: NotifyConfig
    ledger: LedgerConfig
    execution: ExecutionConfig
    report_dir: Path
    base_dir: Path

    @property
    def codes(self) -> list[str]:
        return [a.code for a in self.universe]

    @property
    def name_of(self) -> dict[str, str]:
        return {a.code: a.name for a in self.universe}


def _resolve(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (base / p)


def load_config(path: str | Path | None = None) -> Config:
    """加载配置。相对路径以配置文件所在目录为基准。"""
    cfg_path = Path(path) if path else Path(DEFAULT_CONFIG_NAME)
    if not cfg_path.exists():
        raise FileNotFoundError(f"找不到配置文件：{cfg_path.resolve()}")

    base = cfg_path.resolve().parent
    with cfg_path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f)

    s = raw["strategy"]
    strategy = StrategyConfig(
        name=s["name"],
        momentum_window=int(s["momentum_window"]),
        top_n=int(s["top_n"]),
        weights=tuple(float(w) for w in s["weights"]),
        max_risk_weight=float(s["max_risk_weight"]),
        min_momentum=float(s["min_momentum"]),
        rebalance_rule=str(s["rebalance_rule"]),
        weight_threshold=float(s["weight_threshold"]),
        defensive_code=str(s["defensive_code"]),
    )

    universe = tuple(
        Asset(code=str(a["code"]), name=str(a["name"]), kind=str(a.get("kind", "")))
        for a in raw["universe"]
    )
    if strategy.defensive_code not in {a.code for a in universe}:
        raise ValueError(
            f"defensive_code {strategy.defensive_code} 不在 universe 中"
        )

    c = raw["cost"]
    cost = CostConfig(
        commission_rate=float(c["commission_rate"]),
        commission_min=float(c["commission_min"]),
        stamp_duty=float(c["stamp_duty"]),
        slippage=float(c["slippage"]),
    )

    d = raw["data"]
    data = DataConfig(
        source=str(d["source"]),
        cache_dir=_resolve(base, d["cache_dir"]),
        adjust=str(d["adjust"]),
        start_date=str(d["start_date"]),
        min_turnover_20d=float(d["min_turnover_20d"]),
    )

    b = raw["backtest"]
    backtest = BacktestConfig(
        initial_cash=float(b["initial_cash"]),
        start=str(b["start"]),
        end=str(b["end"]),
        benchmark=str(b["benchmark"]),
    )

    n = raw["notify"]
    notify = NotifyConfig(
        channel=str(n["channel"]), serverchan_key=str(n.get("serverchan_key", ""))
    )

    ledger = LedgerConfig(db_path=_resolve(base, raw["ledger"]["db_path"]))
    report_dir = _resolve(base, raw["report"]["output_dir"])

    e = raw.get("execution", {}) or {}
    execution = ExecutionConfig(
        mode=str(e.get("mode", "paper")),
        broker=str(e.get("broker", "paper")),
        account_id=str(e.get("account_id", "")),
        allow_live=bool(e.get("allow_live", False)),
        require_confirm=bool(e.get("require_confirm", True)),
        order_type=str(e.get("order_type", "limit")),
        limit_buffer=float(e.get("limit_buffer", 0.002)),
        max_order_amount=float(e.get("max_order_amount", 50000)),
        max_daily_amount=float(e.get("max_daily_amount", 150000)),
        large_order_threshold=float(e.get("large_order_threshold", 30000)),
        allow_partial_fill=bool(e.get("allow_partial_fill", True)),
        max_slippage=float(e.get("max_slippage", 0.01)),
        sessions=tuple(
            str(x) for x in e.get("sessions", ["09:30-11:30", "13:00-15:00"])
        ),
        kill_file=_resolve(base, str(e.get("kill_file", "runtime/KILL"))),
        paper_initial_cash=float(
            e.get("paper_initial_cash", raw["backtest"]["initial_cash"])
        ),
    )

    return Config(
        strategy=strategy,
        universe=universe,
        cost=cost,
        data=data,
        backtest=backtest,
        notify=notify,
        ledger=ledger,
        execution=execution,
        report_dir=report_dir,
        base_dir=base,
    )
