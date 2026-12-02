"""执行编排：preview → confirm → sync。

边界：
- preview 只读（除幂等地落 signal_batch / signal），不连券商、不写订单；
- confirm 才真正提交，且必须过 kill switch、时段、账户真值与风控二检；
- 先落库 SUBMITTED 再发单，保证"发出去的每一单都有账"；
- 超时一律 UNKNOWN，只允许 query_order 收敛，绝不重发。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime

import pandas as pd

from ..config import Config
from ..data.store import BarStore
from ..domain import ACTION_LABEL, SELL, Signal
from ..execution.broker import BrokerAdapter, build_broker
from ..execution.guard import GuardReport, RiskGuard
from ..execution.plan import (
    ExecutionOrder,
    intent_id,
    link_orders,
    snapshot_hash,
)
from ..execution.state import ACTIVE, TERMINAL, OrderStatus, ensure_transition
from ..live import positions_sync
from ..live.holdings import Holdings
from ..live.killswitch import KillSwitch
from ..live.ledger import Ledger
from ..live.pipeline import daily_signal

TOKEN_TTL_SECONDS = 600

STATUS_LABEL = {
    "PENDING_CONFIRM": "待确认",
    "SUBMITTED": "已报",
    "PARTIAL": "部分成交",
    "FILLED": "全部成交",
    "CANCELLED": "已撤",
    "REJECTED": "已拒绝",
    "UNKNOWN": "结果未知",
    "EXPIRED": "已过期",
}


@dataclass
class _Plan:
    trade_date: date
    batch_id: int
    orders: list[ExecutionOrder]
    prices: dict[str, float]
    market: dict[str, dict]
    cash: float
    positions: dict[str, int]


class ExecutionEngine:
    def __init__(
        self,
        cfg: Config,
        *,
        broker: BrokerAdapter | None = None,
        ledger: Ledger | None = None,
        killswitch: KillSwitch | None = None,
        now_fn=None,
    ) -> None:
        self.cfg = cfg
        self.ledger = ledger or Ledger(cfg.ledger.db_path)
        self.kill = killswitch or KillSwitch(
            cfg.execution.kill_file, cfg.ledger.db_path
        )
        self._broker = broker
        self._tokens: dict[str, dict] = {}
        self._lock = threading.Lock()
        # 可注入时钟：测试用固定交易日，避免周末/时段导致结果不稳定
        self._now = now_fn or datetime.now

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    # ------------------------------------------------------------ 依赖

    @property
    def broker(self) -> BrokerAdapter:
        if self._broker is None:
            holdings = Holdings.load(self.cfg.base_dir / "holdings.yaml")
            positions = {
                code: pos.shares for code, pos in holdings.positions.items() if pos.shares > 0
            }
            self._broker = build_broker(
                self.cfg,
                initial_cash=holdings.cash or self.cfg.execution.paper_initial_cash,
                initial_positions=positions,
            )
        return self._broker

    # ------------------------------------------------------------ 预览

    def preview(self, as_of: str | None = None) -> dict:
        plan = self._build_plan(as_of)
        report = self._guard(plan)

        expires_at = time.time() + TOKEN_TTL_SECONDS
        raw = json.dumps(
            [asdict(o) for o in plan.orders], sort_keys=True, ensure_ascii=False
        )
        token = hashlib.sha1(
            f"{raw}|{plan.batch_id}|{time.time_ns()}".encode("utf-8")
        ).hexdigest()[:24]
        self._tokens[token] = {
            "orders": [asdict(o) for o in plan.orders],
            "trade_date": plan.trade_date.isoformat(),
            "batch_id": plan.batch_id,
            "expires_at": expires_at,
        }
        self._purge_tokens()

        return {
            "preview_id": token[:8],
            "confirm_token": token,
            "expires_at": datetime.fromtimestamp(expires_at).isoformat(timespec="seconds"),
            "trade_date": plan.trade_date.isoformat(),
            "batch_id": plan.batch_id,
            "mode": self.cfg.execution.mode,
            "broker": self.cfg.execution.broker,
            "is_live": self.cfg.execution.is_live,
            "account": {
                "cash": round(plan.cash, 2),
                "positions": plan.positions,
            },
            "orders": [self._execution_order_dict(o) for o in plan.orders],
            "checks": [asdict(c) for c in report.checks],
            "rejected": report.rejected,
            "totals": report.totals,
            "requires_confirm": report.requires_confirm,
            "can_submit": report.ok and len(report.safe_orders) > 0,
            "blocking": [
                {"key": c.key, "detail": c.detail} for c in report.blocking_failures
            ],
            "status": self.state(),
        }

    # ------------------------------------------------------------ 提交

    def confirm(self, token: str, ack_amount: float | None = None) -> dict:
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None:
                raise ValueError("确认令牌无效，请重新预览")
            if time.time() > entry["expires_at"]:
                self._tokens.pop(token, None)
                raise ValueError("确认令牌已过期（10 分钟），请重新预览")

            if self.kill.is_engaged():
                raise RuntimeError(f"Kill switch 已启用：{self.kill.reason()}")

            trade_date = date.fromisoformat(entry["trade_date"])
            batch_id = int(entry["batch_id"])
            orders = [ExecutionOrder(**item) for item in entry["orders"]]
            prices, market = self._market(trade_date)
            cash = float(self.broker.query_cash())
            positions = {
                code: int(shares) for code, shares in self.broker.query_positions().items()
            }

            plan = _Plan(
                trade_date=trade_date,
                batch_id=batch_id,
                orders=orders,
                prices=prices,
                market=market,
                cash=cash,
                positions=positions,
            )
            report = self._guard(plan)
            if not report.ok:
                detail = "；".join(f"{c.label}：{c.detail}" for c in report.blocking_failures)
                raise ValueError(f"风控未通过，整批未提交：{detail}")

            if report.requires_confirm:
                if ack_amount is None:
                    raise ValueError(
                        f"本批含大额订单，请回填确认金额（合计 ¥{report.totals['amount']:,.2f}）"
                    )
                if abs(float(ack_amount) - report.totals["amount"]) > 1.0:
                    raise ValueError(
                        f"确认金额与订单合计不一致：输入 ¥{float(ack_amount):,.2f}，"
                        f"应为 ¥{report.totals['amount']:,.2f}"
                    )

            now = self._stamp()
            submitted: list[dict] = []
            place_rejected: list[dict] = []

            for order in report.safe_orders:
                iid = intent_id(
                    trade_date=trade_date.isoformat(),
                    batch_id=batch_id,
                    code=order.code,
                    side=order.side,
                    shares=order.shares,
                    limit_price=order.limit_price,
                    split_index=order.split_index,
                )
                existing = self.ledger.find_execution_by_intent(iid)
                if existing is not None:
                    item = self._order_dict(existing)
                    item["duplicate"] = True
                    submitted.append(item)
                    continue

                order_id = self.ledger.insert_execution_order(
                    intent_id=iid,
                    batch_id=batch_id,
                    signal_id=order.signal_id,
                    trade_date=trade_date,
                    code=order.code,
                    side=order.side,
                    shares=order.shares,
                    order_type=self.cfg.execution.order_type,
                    limit_price=order.limit_price,
                    status=OrderStatus.SUBMITTED.value,
                    broker=self.cfg.execution.broker,
                )

                try:
                    update = self.broker.place(order, iid)
                except TimeoutError:
                    self.ledger.update_execution_order(
                        order_id,
                        status=OrderStatus.UNKNOWN.value,
                        reject_reason="提交超时，结果未知，禁止重发；请稍后同步查单",
                        last_sync_at=now,
                    )
                    submitted.append(self._order_dict(self.ledger.get_execution_order(order_id)))
                    continue
                except Exception as exc:  # 通道异常：单笔失败不拖垮整批
                    self.ledger.update_execution_order(
                        order_id,
                        status=OrderStatus.REJECTED.value,
                        reject_reason=str(exc),
                        last_sync_at=now,
                    )
                    place_rejected.append(
                        {"code": order.code, "side": order.side, "reason": str(exc)}
                    )
                    continue

                self.ledger.update_execution_order(
                    order_id,
                    status=update.status.value,
                    broker_order_id=update.broker_order_id,
                    filled_shares=update.filled_shares,
                    avg_price=update.avg_price,
                    fee=update.fee,
                    reject_code=update.reject_code,
                    reject_reason=update.reject_reason,
                    submitted_at=now,
                    last_sync_at=now,
                )
                refreshed = self.ledger.get_execution_order(order_id)
                if (
                    update.status in (OrderStatus.FILLED, OrderStatus.CANCELLED)
                    and update.filled_shares > 0
                    and refreshed is not None
                ):
                    self._settle(refreshed, update)
                submitted.append(self._order_dict(self.ledger.get_execution_order(order_id)))

            self._tokens.pop(token, None)
            self.ledger.set_batch_status(batch_id, "EXECUTING")

            return {
                "batch_id": batch_id,
                "trade_date": trade_date.isoformat(),
                "submitted": submitted,
                "rejected": report.rejected + place_rejected,
                "totals": report.totals,
                "requires_confirm": report.requires_confirm,
            }

    # ------------------------------------------------------------ 同步与撤单

    def sync(self, order_id: int | None = None) -> dict:
        now = self._stamp()
        if order_id is not None:
            row = self.ledger.get_execution_order(order_id)
            if row is None:
                raise ValueError(f"订单 {order_id} 不存在")
            rows = [row]
        else:
            rows = [
                row
                for row in self.ledger.list_execution_orders(limit=300)
                if row["status"] in {s.value for s in ACTIVE if s != OrderStatus.PENDING_CONFIRM}
            ]

        items: list[dict] = []
        for row in rows:
            if not row["broker_order_id"]:
                items.append(self._order_dict(row))
                continue

            update = self.broker.query_order(row["broker_order_id"])
            try:
                ensure_transition(row["status"], update.status.value)
            except ValueError as exc:
                self.ledger.update_execution_order(
                    row["id"],
                    last_sync_at=now,
                    reject_reason=f"忽略非法迁移：{exc}",
                )
                items.append(self._order_dict(self.ledger.get_execution_order(row["id"])))
                continue

            self.ledger.update_execution_order(
                row["id"],
                status=update.status.value,
                filled_shares=update.filled_shares,
                avg_price=update.avg_price,
                fee=update.fee,
                reject_code=update.reject_code,
                reject_reason=update.reject_reason,
                last_sync_at=now,
            )
            refreshed = self.ledger.get_execution_order(row["id"])
            if (
                update.status in (OrderStatus.FILLED, OrderStatus.CANCELLED)
                and update.filled_shares > 0
                and refreshed is not None
            ):
                self._settle(refreshed, update)
            items.append(self._order_dict(self.ledger.get_execution_order(row["id"])))

        return {"items": items}

    def cancel(self, order_id: int) -> dict:
        row = self.ledger.get_execution_order(order_id)
        if row is None:
            raise ValueError(f"订单 {order_id} 不存在")
        if row["status"] in {s.value for s in TERMINAL}:
            raise ValueError(f"订单已终态（{row['status']}），不可撤销")

        if row["broker_order_id"]:
            self.broker.cancel(row["broker_order_id"])
        ensure_transition(row["status"], OrderStatus.CANCELLED.value)
        self.ledger.update_execution_order(
            order_id,
            status=OrderStatus.CANCELLED.value,
            last_sync_at=self._stamp(),
        )
        return self._order_dict(self.ledger.get_execution_order(order_id))

    # ------------------------------------------------------------ 查询与运维

    def orders(
        self, trade_date: str | None = None, status: str | None = None, limit: int = 100
    ) -> dict:
        rows = self.ledger.list_execution_orders(trade_date, status, limit)
        return {"items": [self._order_dict(row) for row in rows]}

    def state(self) -> dict:
        connected = True
        error = ""
        try:
            self.broker.connect()
        except Exception as exc:  # 通道不可用也要能读状态
            connected = False
            error = str(exc)
        return {
            "mode": self.cfg.execution.mode,
            "broker": self.cfg.execution.broker,
            "is_live": self.cfg.execution.is_live,
            "allow_live": self.cfg.execution.allow_live,
            "connected": connected,
            "error": error,
            "kill": self.kill.is_engaged(),
            "kill_reason": self.kill.reason() if self.kill.is_engaged() else "",
            "max_order_amount": self.cfg.execution.max_order_amount,
            "max_daily_amount": self.cfg.execution.max_daily_amount,
            "large_order_threshold": self.cfg.execution.large_order_threshold,
            "sessions": list(self.cfg.execution.sessions),
        }

    def kill_switch(self, on: bool, reason: str = "") -> dict:
        if on:
            self.kill.engage(reason or "手动停止")
        else:
            self.kill.release()
        return self.state()

    def reconcile(self) -> dict:
        return positions_sync.reconcile(
            self.cfg,
            broker_cash=float(self.broker.query_cash()),
            broker_positions={
                code: int(shares) for code, shares in self.broker.query_positions().items()
            },
        )

    # ------------------------------------------------------------ 内部

    def _build_plan(self, as_of: str | None) -> _Plan:
        sig = daily_signal(self.cfg, as_of=as_of, push=False, persist=False)
        trade_date: date = sig["date"]
        prices, market = self._market(trade_date)

        prev_map = {s.code: s.prev_weight for s in sig["signals"]}
        rows = [
            (t.code, float(t.weight), float(prev_map.get(t.code, 0.0)))
            for t in sig["targets"]
        ]
        digest = snapshot_hash(rows)

        batch_id = self.ledger.create_batch(trade_date, digest)
        db_signals = self.ledger.signals_of_batch(batch_id)
        if db_signals:
            signals = [self._row_to_signal(row) for row in db_signals]
            signal_ids = [int(row["id"]) for row in db_signals]
        else:
            signal_ids = self.ledger.save_signals(
                trade_date, sig["signals"], self.cfg.name_of, prices
            )
            self.ledger.attach_signals(batch_id, signal_ids)
            signals = sig["signals"]

        orders = link_orders(sig["orders"], signals, signal_ids)
        orders = self._split_orders(orders)
        cash = float(self.broker.query_cash())
        positions = {
            code: int(shares) for code, shares in self.broker.query_positions().items()
        }
        return _Plan(
            trade_date=trade_date,
            batch_id=batch_id,
            orders=orders,
            prices=prices,
            market=market,
            cash=cash,
            positions=positions,
        )

    def _guard(self, plan: _Plan) -> GuardReport:
        return RiskGuard(self.cfg.execution).check(
            orders=plan.orders,
            universe=set(self.cfg.codes),
            cash=plan.cash,
            positions=plan.positions,
            prices=plan.prices,
            daily_used=self.ledger.daily_executed_amount(plan.trade_date.isoformat()),
            kill_reason=self.kill.reason() if self.kill.is_engaged() else None,
            market=plan.market,
            now=self._now(),
        )

    def _split_orders(self, orders: list[ExecutionOrder]) -> list[ExecutionOrder]:
        """单笔金额超过上限时按整手拆单。

        20 万资金买 30% 国债 ≈ 6 万，在 5 万单笔上限下必须拆成两笔，
        否则永远下不了这个仓位。拆出来的子单用 split_index 区分幂等键。
        """
        limit = self.cfg.execution.max_order_amount
        if limit <= 0:
            return orders

        result: list[ExecutionOrder] = []
        for order in orders:
            if order.est_amount <= limit or order.limit_price <= 0:
                result.append(order)
                continue

            per_lot = order.limit_price * 100
            max_lots = int(limit // per_lot)
            if max_lots <= 0:
                # 连 100 份都超限，交给风控明确拒绝，不静默吞掉
                result.append(order)
                continue

            remaining = order.shares
            index = 0
            while remaining >= 100:
                take = min(max_lots * 100, remaining)
                take = take // 100 * 100
                if take <= 0:
                    break
                amount = round(take * order.limit_price, 2)
                result.append(
                    replace(
                        order,
                        shares=take,
                        est_amount=amount,
                        est_fee=self.cfg.cost.fee(amount, order.side),
                        split_index=index,
                    )
                )
                remaining -= take
                index += 1
        return result

    def _market(self, as_of: date | str | None) -> tuple[dict[str, float], dict[str, dict]]:
        store = BarStore(self.cfg.data.cache_dir)
        bars = store.load_many(self.cfg.codes)
        close = store.close_matrix(self.cfg.codes)
        if close.empty:
            raise RuntimeError("本地没有行情缓存，请先更新行情")

        stamp = pd.Timestamp(as_of) if as_of else close.index[-1]
        window_close = close[close.index <= stamp]
        if window_close.empty:
            window_close = close
        last = window_close.index[-1]
        prices = {
            code: float(value)
            for code, value in close.loc[last].items()
            if pd.notna(value) and value > 0
        }

        market: dict[str, dict] = {}
        for code, frame in bars.items():
            view = frame[frame.index <= last].tail(2)
            if len(view) < 2:
                continue
            market[code] = {
                "prev_close": float(view["close"].iloc[-2]),
                "close": float(view["close"].iloc[-1]),
                "volume": float(view["volume"].iloc[-1]) if "volume" in view else 0.0,
            }
        return prices, market

    def _settle(self, row, update) -> None:
        settled = int(row["settled_shares"] or 0)
        filled = int(update.filled_shares)
        delta = filled - settled
        if delta <= 0:
            return
        price = float(update.avg_price or row["limit_price"] or 0.0)
        if price <= 0:
            return
        fee_share = round(float(update.fee) * delta / max(filled, 1), 2)

        self.ledger.record_trade_for_order(
            execution_order_id=int(row["id"]),
            signal_id=int(row["signal_id"]),
            code=row["code"],
            side=row["side"],
            shares=delta,
            price=price,
            fee=fee_share,
        )
        positions_sync.apply_fill(
            self.cfg,
            code=row["code"],
            side=row["side"],
            shares=delta,
            price=price,
            fee=fee_share,
        )
        self.ledger.update_execution_order(
            int(row["id"]), settled_shares=settled + delta
        )

    def _purge_tokens(self) -> None:
        now = time.time()
        for key in [k for k, v in self._tokens.items() if v["expires_at"] < now]:
            self._tokens.pop(key, None)

    @staticmethod
    def _row_to_signal(row) -> Signal:
        return Signal(
            trade_date=date.fromisoformat(row["trade_date"]),
            code=row["code"],
            target_weight=float(row["target_weight"]),
            prev_weight=float(row["prev_weight"]),
            action=row["action"],
            reason=row["reason"] or "",
        )

    def _order_dict(self, row) -> dict:
        limit_price = row["limit_price"]
        shares = int(row["shares"])
        return {
            "id": int(row["id"]),
            "intent_id": row["intent_id"],
            "batch_id": int(row["batch_id"]),
            "signal_id": int(row["signal_id"]),
            "trade_date": row["trade_date"],
            "code": row["code"],
            "name": self.cfg.name_of.get(row["code"], row["code"]),
            "side": row["side"],
            "side_label": ACTION_LABEL.get(row["side"], row["side"]),
            "shares": shares,
            "order_type": row["order_type"],
            "limit_price": limit_price,
            "est_amount": round(shares * float(limit_price), 2) if limit_price else 0.0,
            "status": row["status"],
            "status_label": STATUS_LABEL.get(row["status"], row["status"]),
            "broker": row["broker"],
            "broker_order_id": row["broker_order_id"],
            "filled_shares": int(row["filled_shares"] or 0),
            "avg_price": row["avg_price"],
            "fee": row["fee"],
            "reject_code": row["reject_code"],
            "reject_reason": row["reject_reason"],
            "created_at": row["created_at"],
            "submitted_at": row["submitted_at"],
            "last_sync_at": row["last_sync_at"],
        }

    def _execution_order_dict(self, order: ExecutionOrder) -> dict:
        return {
            "code": order.code,
            "name": order.name,
            "side": order.side,
            "side_label": ACTION_LABEL.get(order.side, order.side),
            "shares": order.shares,
            "limit_price": order.limit_price,
            "est_amount": order.est_amount,
            "est_fee": order.est_fee,
            "signal_id": order.signal_id,
            "reason": order.reason,
            "note": order.note,
            "split_index": order.split_index,
        }
