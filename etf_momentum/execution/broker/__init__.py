"""券商适配器。"""

from .base import BrokerAdapter, BrokerOrderUpdate
from .paper import PaperBroker

__all__ = ["BrokerAdapter", "BrokerOrderUpdate", "PaperBroker", "build_broker"]


def build_broker(
    cfg,
    *,
    initial_cash: float | None = None,
    initial_positions: dict[str, int] | None = None,
    failure: str | None = None,
):
    """按配置构造适配器。P0 只有 paper，qmt 预留到 P1。"""
    if cfg.execution.broker == "paper":
        return PaperBroker(
            state_path=cfg.base_dir / "runtime" / "paper_account.json",
            cost=cfg.cost,
            initial_cash=(
                initial_cash
                if initial_cash is not None
                else cfg.execution.paper_initial_cash
            ),
            initial_positions=initial_positions,
            failure=failure,
        )
    if cfg.execution.broker == "qmt":
        raise RuntimeError(
            "QMT 适配器尚未接入（P1）。当前请把 execution.broker 设为 paper，"
            "或按 broker/qmt.py 的契约实现后启用。"
        )
    raise ValueError(f"未知 broker：{cfg.execution.broker}")
