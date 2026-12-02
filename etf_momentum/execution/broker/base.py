"""券商适配器契约。

只保留执行层真正需要的最小面：连接、查资金、查持仓、下单、撤单、查单。
QMT / 掘金 / PTrade 都实现这组方法，engine 不感知具体券商。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..plan import ExecutionOrder
from ..state import OrderStatus


@dataclass(frozen=True)
class BrokerOrderUpdate:
    """券商对一笔委托的最新回报。"""

    broker_order_id: str
    status: OrderStatus
    filled_shares: int = 0
    avg_price: float = 0.0
    fee: float = 0.0
    reject_code: str = ""
    reject_reason: str = ""


@runtime_checkable
class BrokerAdapter(Protocol):
    name: str

    def connect(self) -> None:
        """建立/校验通道。失败应抛 RuntimeError（API 映射为 503）。"""

    def query_cash(self) -> float:
        """可用资金。执行层以此为准，不信任 holdings.yaml。"""

    def query_positions(self) -> dict[str, int]:
        """可卖持仓：code → 份数。"""

    def place(self, order: ExecutionOrder, intent_id: str) -> BrokerOrderUpdate:
        """提交委托。超时必须抛 TimeoutError，由 engine 置 UNKNOWN。"""

    def cancel(self, broker_order_id: str) -> bool:
        """撤单。返回是否受理。"""

    def query_order(self, broker_order_id: str) -> BrokerOrderUpdate:
        """查询委托状态，用于收敛 PARTIAL / UNKNOWN。"""
