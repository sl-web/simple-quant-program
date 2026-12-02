"""本地纸面撮合。

用途：
1. P0 阶段验证状态机、风控、幂等、对账，不触达任何券商；
2. 单元测试里注入"部分成交 / 拒单 / 超时"，覆盖异常分支。

账户状态持久化在 `runtime/paper_account.json`，服务重启后不会凭空重置。
"""

from __future__ import annotations

import json
from pathlib import Path

from ...config import CostConfig
from ...domain import BUY
from ..plan import ExecutionOrder
from ..state import OrderStatus
from .base import BrokerOrderUpdate


class PaperBroker:
    name = "paper"

    def __init__(
        self,
        state_path: str | Path,
        cost: CostConfig,
        initial_cash: float = 200000.0,
        initial_positions: dict[str, int] | None = None,
        fill_ratio: float = 1.0,
        failure: str | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.cost = cost
        self.fill_ratio = fill_ratio
        self.failure = failure  # None | "reject" | "timeout" | "offline"
        self._seq = 0
        if not self.state_path.exists():
            self._save(
                {
                    "cash": float(initial_cash),
                    "positions": dict(initial_positions or {}),
                    "orders": {},
                }
            )

    # ------------------------------------------------------------ 状态

    def _load(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):  # pragma: no cover
            return {"cash": 0.0, "positions": {}, "orders": {}}

    def _save(self, state: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    # ------------------------------------------------------------ 契约

    def connect(self) -> None:
        if self.failure == "offline":
            raise RuntimeError("纸面通道不可用（模拟券商维护）")

    def query_cash(self) -> float:
        return float(self._load()["cash"])

    def query_positions(self) -> dict[str, int]:
        positions = self._load().get("positions", {})
        return {code: int(shares) for code, shares in positions.items() if int(shares) > 0}

    def place(self, order: ExecutionOrder, intent_id: str) -> BrokerOrderUpdate:
        if self.failure == "timeout":
            raise TimeoutError("纸面通道超时（模拟），结果未知，禁止重发")
        state = self._load()

        if self.failure == "reject":
            return self._reject(state, intent_id, "PAPER_REJECT", "纸面通道模拟拒单")

        cash = float(state["cash"])
        positions: dict[str, int] = dict(state.get("positions", {}))

        want = int(order.shares)
        fill = int(want * max(0.0, min(self.fill_ratio, 1.0)))
        fill = fill // 100 * 100

        if order.side == BUY:
            affordable = int(cash / (order.limit_price * 1.001) // 100 * 100)
            fill = min(fill, max(affordable, 0))
            if fill <= 0:
                return self._reject(
                    state, intent_id, "INSUFFICIENT_CASH", f"可用资金 {cash:.2f} 不足"
                )
            amount = fill * order.limit_price
            fee = self.cost.fee(amount, "BUY")
            state["cash"] = round(cash - amount - fee, 2)
            positions[order.code] = positions.get(order.code, 0) + fill
        else:
            available = int(positions.get(order.code, 0))
            fill = min(fill, available)
            if fill <= 0:
                return self._reject(
                    state,
                    intent_id,
                    "INSUFFICIENT_POSITION",
                    f"可卖 {available} 份，委托 {want} 份",
                )
            amount = fill * order.limit_price
            fee = self.cost.fee(amount, "SELL")
            state["cash"] = round(cash + amount - fee, 2)
            positions[order.code] = available - fill

        state["positions"] = {k: v for k, v in positions.items() if v > 0}

        self._seq += 1
        broker_order_id = f"PAPER-{intent_id[:8]}-{self._seq}"
        status = OrderStatus.FILLED if fill >= want else OrderStatus.PARTIAL
        update = BrokerOrderUpdate(
            broker_order_id=broker_order_id,
            status=status,
            filled_shares=fill,
            avg_price=order.limit_price,
            fee=fee,
        )
        state.setdefault("orders", {})[broker_order_id] = {
            "status": status.value,
            "filled_shares": fill,
            "avg_price": order.limit_price,
            "fee": fee,
            "reject_code": "",
            "reject_reason": "",
        }
        self._save(state)
        return update

    def _reject(
        self, state: dict, intent_id: str, code: str, reason: str
    ) -> BrokerOrderUpdate:
        """拒单也要落账：否则 query_order 会误判成 UNKNOWN。"""
        self._seq += 1
        broker_order_id = f"PAPER-{intent_id[:8]}-{self._seq}"
        state.setdefault("orders", {})[broker_order_id] = {
            "status": OrderStatus.REJECTED.value,
            "filled_shares": 0,
            "avg_price": 0.0,
            "fee": 0.0,
            "reject_code": code,
            "reject_reason": reason,
        }
        self._save(state)
        return BrokerOrderUpdate(
            broker_order_id=broker_order_id,
            status=OrderStatus.REJECTED,
            reject_code=code,
            reject_reason=reason,
        )

    def cancel(self, broker_order_id: str) -> bool:
        state = self._load()
        record = state.get("orders", {}).get(broker_order_id)
        if not record:
            return False
        if record["status"] in {
            OrderStatus.FILLED.value,
            OrderStatus.CANCELLED.value,
            OrderStatus.REJECTED.value,
        }:
            return False
        record["status"] = OrderStatus.CANCELLED.value
        self._save(state)
        return True

    def query_order(self, broker_order_id: str) -> BrokerOrderUpdate:
        state = self._load()
        record = state.get("orders", {}).get(broker_order_id)
        if not record:
            return BrokerOrderUpdate(
                broker_order_id=broker_order_id,
                status=OrderStatus.UNKNOWN,
                reject_reason="纸面账本中找不到该委托",
            )
        return BrokerOrderUpdate(
            broker_order_id=broker_order_id,
            status=OrderStatus(record["status"]),
            filled_shares=int(record.get("filled_shares", 0)),
            avg_price=float(record.get("avg_price", 0.0)),
            fee=float(record.get("fee", 0.0)),
            reject_code=record.get("reject_code", ""),
            reject_reason=record.get("reject_reason", ""),
        )

    # ------------------------------------------------------------ 测试/运维

    def reset(self, cash: float, positions: dict[str, int] | None = None) -> None:
        self._save({"cash": float(cash), "positions": dict(positions or {}), "orders": {}})
