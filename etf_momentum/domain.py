"""领域模型：贯穿 策略 → 执行 → 回测 → 记账 的通用数据结构。

刻意保持轻量，行情主数据用 pandas DataFrame 承载（列存更适合时序运算），
只有跨越模块边界的对象才用 dataclass 显式建模。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

BUY = "BUY"
SELL = "SELL"
HOLD = "HOLD"
WATCH = "WATCH"

# 文档 §5.2 FR-06：动作的展示映射由前端负责，这里只产出语义值
ACTION_LABEL = {BUY: "买入", SELL: "卖出", HOLD: "持有", WATCH: "观望"}


@dataclass(frozen=True)
class Target:
    """目标持仓的一项。策略层的唯一输出形式 —— 只有权重，没有股数。"""

    code: str
    weight: float
    reason: str = ""


@dataclass(frozen=True)
class Signal:
    """写入 ledger.signal 表的一条记录，文档 §6.3。"""

    trade_date: date
    code: str
    target_weight: float
    prev_weight: float
    action: str
    reason: str

    @property
    def delta(self) -> float:
        return self.target_weight - self.prev_weight


@dataclass
class Order:
    """执行层产物：可人工照单下单的指令，文档 §5.2 FR-07。"""

    code: str
    name: str
    side: str
    shares: int
    ref_price: float
    est_amount: float
    est_fee: float
    note: str = ""


@dataclass
class Fill:
    """成交回报，由人工回填。"""

    code: str
    side: str
    shares: int
    price: float
    fee: float
    filled_at: str = ""


@dataclass
class Position:
    code: str
    shares: int = 0
    cost_price: float = 0.0

    @property
    def cost_amount(self) -> float:
        return self.shares * self.cost_price


@dataclass
class RebalancePlan:
    """一次调仓的完整描述，回测与实盘共用。"""

    trade_date: date
    targets: list[Target]
    signals: list[Signal] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
