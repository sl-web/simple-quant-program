"""下单前的硬风控。

纯函数，不触网、不写库：账户快照、行情、当日额度都由调用方传入，
这样可以在单元测试里逐条构造"资金不足 / 涨停 / 超限"等场景。

检查顺序（短路优先级）：
    killswitch → 交易时段 → 白名单 → 涨跌停/停牌 → 限价偏离
    → 单笔限额 → 单日累计 → 卖出持仓 → 买入资金 → 大额二次确认
整批阻断项（kill / 时段 / 白名单 / 日限额）失败即整批不下；
逐笔项（单笔限额 / 持仓 / 资金 / 涨跌停）只剔除该笔。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..config import ExecutionConfig
from ..domain import BUY, SELL
from .plan import ExecutionOrder

UP_LIMIT = 0.099
DOWN_LIMIT = -0.099


@dataclass(frozen=True)
class GuardCheck:
    key: str
    label: str
    ok: bool
    blocking: bool = True
    detail: str = ""


@dataclass
class GuardReport:
    checks: list[GuardCheck] = field(default_factory=list)
    safe_orders: list[ExecutionOrder] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    requires_confirm: bool = False

    @property
    def ok(self) -> bool:
        """整批是否可以继续（逐笔拒绝不影响整批）。"""
        return all(check.ok or not check.blocking for check in self.checks)

    @property
    def blocking_failures(self) -> list[GuardCheck]:
        return [c for c in self.checks if not c.ok and c.blocking]


class RiskGuard:
    def __init__(self, cfg: ExecutionConfig) -> None:
        self.cfg = cfg

    def check(
        self,
        *,
        orders: list[ExecutionOrder],
        universe: set[str],
        cash: float,
        positions: dict[str, int],
        prices: dict[str, float],
        daily_used: float = 0.0,
        kill_reason: str | None = None,
        now: datetime | None = None,
        market: dict[str, dict] | None = None,
    ) -> GuardReport:
        cfg = self.cfg
        checks: list[GuardCheck] = []
        rejected: list[dict] = []
        safe: list[ExecutionOrder] = list(orders)
        market = market or {}

        # 1. Kill switch（第一判据）
        killed = bool(kill_reason)
        checks.append(
            GuardCheck(
                "killswitch",
                "Kill switch",
                not killed,
                True,
                kill_reason or "未启用",
            )
        )

        # 2. 交易时段
        in_session, session_detail = self._in_session(now or datetime.now())
        checks.append(GuardCheck("session", "交易时段", in_session, True, session_detail))

        # 3. 白名单
        outside = [o for o in safe if o.code not in universe]
        if outside:
            for o in outside:
                rejected.append(
                    {"code": o.code, "side": o.side, "reason": "标的不在 universe 白名单"}
                )
            safe = [o for o in safe if o.code in universe]
        checks.append(
            GuardCheck(
                "universe",
                "标的白名单",
                not outside,
                True,
                "全部在标的池内" if not outside else f"{len(outside)} 笔越界",
            )
        )

        # 4. 涨跌停 / 停牌（逐笔）
        blocked_market: list[str] = []
        for order in list(safe):
            reason = self._market_reject(order, market.get(order.code))
            if reason:
                blocked_market.append(f"{order.name}：{reason}")
                rejected.append({"code": order.code, "side": order.side, "reason": reason})
                safe.remove(order)
        checks.append(
            GuardCheck(
                "market",
                "涨跌停/停牌",
                not blocked_market,
                False,
                "正常" if not blocked_market else "；".join(blocked_market),
            )
        )

        # 5. 限价偏离（逐笔）
        off_price: list[str] = []
        for order in list(safe):
            close = prices.get(order.code)
            if not close or close <= 0:
                continue
            deviation = abs(order.limit_price / close - 1)
            if deviation > cfg.max_slippage:
                off_price.append(
                    f"{order.name} 限价 {order.limit_price:.3f} 偏离收盘 {close:.3f} 超 {cfg.max_slippage:.2%}"
                )
                rejected.append(
                    {"code": order.code, "side": order.side, "reason": "限价偏离过大"}
                )
                safe.remove(order)
        checks.append(
            GuardCheck(
                "limit_price",
                "限价合理性",
                not off_price,
                False,
                "正常" if not off_price else "；".join(off_price),
            )
        )

        # 6. 单笔限额（逐笔）
        over: list[str] = []
        for order in list(safe):
            if order.est_amount > cfg.max_order_amount:
                over.append(f"{order.name} ¥{order.est_amount:,.0f}")
                rejected.append(
                    {
                        "code": order.code,
                        "side": order.side,
                        "reason": f"单笔超过上限 ¥{cfg.max_order_amount:,.0f}",
                    }
                )
                safe.remove(order)
        checks.append(
            GuardCheck(
                "max_order",
                "单笔限额",
                not over,
                False,
                f"上限 ¥{cfg.max_order_amount:,.0f}"
                + ("" if not over else "；超限：" + "，".join(over)),
            )
        )

        # 7. 单日累计（整批）
        batch_amount = sum(o.est_amount for o in safe)
        total_amount = daily_used + batch_amount
        checks.append(
            GuardCheck(
                "max_daily",
                "单日累计限额",
                total_amount <= cfg.max_daily_amount,
                True,
                f"已用 ¥{daily_used:,.0f} + 本批 ¥{batch_amount:,.0f}"
                f" = ¥{total_amount:,.0f} / 上限 ¥{cfg.max_daily_amount:,.0f}",
            )
        )

        # 8/9. 持仓与资金（逐笔，按 SELL → BUY 顺序）
        remaining_cash = float(cash)
        for order in sorted(safe, key=lambda o: 0 if o.side == SELL else 1):
            if order.side == SELL:
                available = int(positions.get(order.code, 0))
                if available < order.shares:
                    rejected.append(
                        {
                            "code": order.code,
                            "side": order.side,
                            "reason": f"可卖 {available} 份，委托 {order.shares} 份",
                        }
                    )
                    safe.remove(order)
                    continue
                remaining_cash += order.est_amount - order.est_fee
            else:
                need = order.est_amount + order.est_fee
                if need > remaining_cash:
                    rejected.append(
                        {
                            "code": order.code,
                            "side": order.side,
                            "reason": f"资金不足：需要 ¥{need:,.2f}，可用 ¥{remaining_cash:,.2f}",
                        }
                    )
                    safe.remove(order)
                    continue
                remaining_cash -= need

        position_issues = [r for r in rejected if "可卖" in r["reason"]]
        cash_issues = [r for r in rejected if "资金不足" in r["reason"]]
        checks.append(
            GuardCheck(
                "position",
                "卖出持仓充足",
                not position_issues,
                False,
                "正常" if not position_issues else "；".join(r["reason"] for r in position_issues),
            )
        )
        checks.append(
            GuardCheck(
                "cash",
                "买入资金充足",
                not cash_issues,
                False,
                f"可用 ¥{cash:,.2f}"
                + ("" if not cash_issues else "；" + "；".join(r["reason"] for r in cash_issues)),
            )
        )

        # 10. 大额二次确认
        largest = max((o.est_amount for o in safe), default=0.0)
        requires_confirm = largest >= cfg.large_order_threshold > 0
        checks.append(
            GuardCheck(
                "large_order",
                "大额二次确认",
                True,
                False,
                f"最大单笔 ¥{largest:,.0f}"
                + (f"，超过 ¥{cfg.large_order_threshold:,.0f} 需二次确认" if requires_confirm else ""),
            )
        )

        totals = {
            "amount": round(sum(o.est_amount for o in safe), 2),
            "fee": round(sum(o.est_fee for o in safe), 2),
            "buy_amount": round(sum(o.est_amount for o in safe if o.side == BUY), 2),
            "sell_amount": round(sum(o.est_amount for o in safe if o.side == SELL), 2),
            "cash_before": round(cash, 2),
            "cash_after": round(remaining_cash, 2),
            "count": len(safe),
        }

        return GuardReport(
            checks=checks,
            safe_orders=safe,
            rejected=rejected,
            totals=totals,
            requires_confirm=requires_confirm,
        )

    # ------------------------------------------------------------ 工具

    def _in_session(self, now: datetime) -> tuple[bool, str]:
        if not self.cfg.sessions:
            return True, "未配置时段限制"
        current = now.strftime("%H:%M")
        for window in self.cfg.sessions:
            start, end = window.split("-", 1)
            if start <= current <= end:
                if now.weekday() >= 5:
                    return False, f"当前是周末（{current}），不执行交易"
                return True, f"{current} 在 {window} 内"
        return False, f"{current} 不在交易时段 {' / '.join(self.cfg.sessions)}"

    @staticmethod
    def _market_reject(order: ExecutionOrder, info: dict | None) -> str:
        if not info:
            return ""
        volume = info.get("volume")
        if volume is not None and float(volume) <= 0:
            return "成交量为 0，疑似停牌"
        prev = info.get("prev_close")
        close = info.get("close")
        if prev and close:
            change = float(close) / float(prev) - 1
            if order.side == BUY and change >= UP_LIMIT:
                return "当日涨停，不追买"
            if order.side == SELL and change <= DOWN_LIMIT:
                return "当日跌停，不卖出"
        return ""
