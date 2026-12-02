"""当前持仓：由人工维护的 YAML 文件。

系统不下单，所以"我现在到底持有什么"只能来自人。这是刻意的设计：
账户真值永远以券商 App 为准，这里只做一份用于计算权重的镜像。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..domain import Position

TEMPLATE = """# 当前持仓镜像。每笔成交后请手动更新这里（或用 etfm fill 回填）。
# 账户真值以券商 App 为准；本文件只用于计算权重差。
#
# 示例（按实际持仓填写，不用的行删掉）：
# positions:
#   - { code: "510300", shares: 16900, cost_price: 3.842 }
#   - { code: "518880", shares: 10900, cost_price: 5.610 }

cash: 200000
positions: []
"""


@dataclass
class Holdings:
    cash: float = 0.0
    positions: dict[str, Position] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> "Holdings":
        p = Path(path)
        if not p.exists():
            p.write_text(TEMPLATE, encoding="utf-8")
            print(f"[info] 未找到 {p}，已生成模板，请按实际持仓修改后重跑。")
            return cls()

        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        positions = {}
        for item in raw.get("positions", []) or []:
            code = str(item["code"])
            positions[code] = Position(
                code=code,
                shares=int(item.get("shares", 0)),
                cost_price=float(item.get("cost_price", 0.0)),
            )
        return cls(cash=float(raw.get("cash", 0.0)), positions=positions)

    def nav(self, prices: dict[str, float]) -> float:
        mv = sum(p.shares * prices.get(c, 0.0) for c, p in self.positions.items())
        return self.cash + mv
