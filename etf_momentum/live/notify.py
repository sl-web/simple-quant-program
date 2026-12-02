"""推送。默认打到控制台，配好 key 可推到微信。

只依赖标准库 urllib，避免为一个 HTTP POST 引入 requests。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod

from ..config import NotifyConfig
from ..domain import ACTION_LABEL, Order

SERVERCHAN_URL = "https://sctapi.ftqq.com/{key}.send"


class Notifier(ABC):
    @abstractmethod
    def send(self, title: str, body: str) -> bool: ...


class ConsoleNotifier(Notifier):
    def send(self, title: str, body: str) -> bool:
        print("\n" + "=" * 62)
        print(title)
        print("=" * 62)
        print(body)
        print("=" * 62 + "\n")
        return True


class ServerChanNotifier(Notifier):
    """Server酱（https://sct.ftqq.com），微信服务号推送。"""

    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("notify.serverchan_key 为空")
        self.key = key

    def send(self, title: str, body: str) -> bool:
        data = urllib.parse.urlencode({"title": title, "desp": body}).encode("utf-8")
        req = urllib.request.Request(
            SERVERCHAN_URL.format(key=self.key),
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("code") == 0
        except Exception as exc:  # pragma: no cover
            print(f"[warn] 推送失败：{exc}")
            return False


def build_notifier(cfg: NotifyConfig) -> Notifier:
    if cfg.channel == "serverchan":
        return ServerChanNotifier(cfg.serverchan_key)
    return ConsoleNotifier()


def format_orders(trade_date: str, orders: list[Order], total_fee: float) -> str:
    if not orders:
        return f"{trade_date} 无调仓动作，无需操作。"

    lines = [f"{trade_date} 调仓清单（按此下单单，共 {len(orders)} 笔）", ""]
    for i, o in enumerate(orders, 1):
        lines.append(
            f"{i}. {ACTION_LABEL.get(o.side, o.side)} {o.name}({o.code}) "
            f"{o.shares:,} 份 @ {o.ref_price:.3f}"
            f" ≈ ¥{o.est_amount:,.0f}，佣金 ¥{o.est_fee:.2f}"
            + (f"（{o.note}）" if o.note else "")
        )
    lines += ["", f"预估总佣金 ¥{total_fee:.2f}", "", "执行后请回填成交价：etfm fill"]
    return "\n".join(lines)
