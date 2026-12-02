"""静态看板：数据组装 + 单文件 HTML 渲染。

设计约束来自需求文档：
- NFR-01 零外部依赖，单文件双击即可查看
- NFR-02 不依赖 JavaScript，禁用脚本时内容与图表仍完整可读
- FR-14 侧边栏四个导航项（用锚点实现，不引入脚本）
- §7.1 配色 / §7.2 排版 / §7.3 响应式

所有数字都从 config / backtest / ledger 现算，不在模板里写死，
避免"总览页与回测页两处对不上"（FR-01 验收标准）。
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from ..backtest.engine import Backtester, BacktestResult
from ..config import Config
from ..data.store import BarStore
from ..domain import BUY, HOLD, SELL, WATCH, ACTION_LABEL
from ..live.holdings import Holdings
from ..live.ledger import Ledger
from ..live.pipeline import daily_signal
from . import svg

# ---------------------------------------------------------------- 数据模型


@dataclass
class HoldingRow:
    code: str
    name: str
    shares: int
    cost_price: float
    price: float
    market_value: float
    cost_amount: float
    pnl: float
    pnl_pct: float
    weight: float


@dataclass
class DashboardData:
    cfg: Config
    generated_at: datetime
    data_asof: date
    data_stale: bool
    source: str
    bt: BacktestResult
    targets: list
    orders: list
    signals: list
    nav: float
    total_fee: float
    rows: list[HoldingRow]
    cash: float
    total_mv: float
    total_cost: float
    total_pnl: float
    position_ratio: float
    history: list[dict] = field(default_factory=list)
    pending: int = 0
    avg_slippage: float | None = None

    # --- 派生口径 ---
    @property
    def is_demo(self) -> bool:
        return self.source == "mock"

    @property
    def risk_weight(self) -> float:
        defensive = self.cfg.strategy.defensive_code
        return sum(t.weight for t in self.targets if t.code != defensive)

    @property
    def target_total(self) -> float:
        return sum(t.weight for t in self.targets)

    @property
    def status_label(self) -> str:
        return "等待人工执行" if self.pending > 0 else "已执行"

    @property
    def signal_state(self) -> str:
        """信号是否还有待回填的成交。"""
        return "waiting" if self.pending > 0 else "done"

    @property
    def min_commission_count(self) -> int:
        return sum(1 for o in self.orders if "最低佣金" in (o.note or ""))


# ---------------------------------------------------------------- 数据组装


def build_dashboard_data(cfg: Config) -> DashboardData:
    store = BarStore(cfg.data.cache_dir)
    bars = store.load_many(cfg.codes)
    close = store.close_matrix(cfg.codes)
    if close.empty:
        raise RuntimeError("本地没有行情缓存，请先执行 `etfm fetch`。")

    bench_df = store.load(cfg.backtest.benchmark)
    bench = bench_df["close"] if not bench_df.empty else None
    bt = Backtester(cfg, bars, close, bench).run()

    # 今日信号：只算不推、不落库，避免生成一次看板就污染记账表
    sig = daily_signal(cfg, push=False, persist=False)

    asof = close.index[-1]
    prices = {
        c: float(v) for c, v in close.loc[asof].items() if pd.notna(v) and v > 0
    }

    holdings = Holdings.load(cfg.base_dir / "holdings.yaml")
    rows: list[HoldingRow] = []
    total_mv = 0.0
    total_cost = 0.0
    for code, pos in sorted(holdings.positions.items()):
        price = prices.get(code)
        if not price or pos.shares <= 0:
            continue
        mv = pos.shares * price
        cost = pos.shares * pos.cost_price
        pnl = mv - cost
        rows.append(
            HoldingRow(
                code=code,
                name=cfg.name_of.get(code, code),
                shares=pos.shares,
                cost_price=pos.cost_price,
                price=price,
                market_value=mv,
                cost_amount=cost,
                pnl=pnl,
                pnl_pct=(pnl / cost) if cost > 0 else 0.0,
                weight=0.0,
            )
        )
        total_mv += mv
        total_cost += cost

    if total_mv > 0:
        for r in rows:
            r.weight = r.market_value / total_mv
    rows.sort(key=lambda r: r.market_value, reverse=True)

    total_assets = total_mv + holdings.cash
    position_ratio = (total_mv / total_assets) if total_assets > 0 else 0.0

    # 最近调仓：取最后 6 个调仓日，按时间倒序展开
    history: list[dict] = []
    for plan in reversed(bt.plans[-6:]):
        for o in plan.orders:
            history.append(
                {
                    "date": plan.trade_date,
                    "side": o.side,
                    "code": o.code,
                    "name": o.name,
                    "shares": o.shares,
                    "slippage": cfg.cost.slippage,
                }
            )
    history = history[:10]

    ledger = Ledger(cfg.ledger.db_path)
    pending = len(ledger.unfilled())
    avg_slip = ledger.avg_slippage()

    today = date.today()
    stale = (today - asof.date()).days > 5

    return DashboardData(
        cfg=cfg,
        generated_at=datetime.now(),
        data_asof=asof.date(),
        data_stale=stale,
        source=cfg.data.source,
        bt=bt,
        targets=sig["targets"],
        orders=sig["orders"],
        signals=sig["signals"],
        nav=sig["nav"],
        total_fee=sig["total_fee"],
        rows=rows,
        cash=holdings.cash,
        total_mv=total_mv,
        total_cost=total_cost,
        total_pnl=total_mv - total_cost,
        position_ratio=position_ratio,
        history=history,
        pending=pending,
        avg_slippage=avg_slip,
    )


# ---------------------------------------------------------------- 格式化


def _money(value: float, digits: int = 0) -> str:
    return f"¥{value:,.{digits}f}"


def _pct(value: float, digits: int = 2, signed: bool = False) -> str:
    fmt = f"{{:+.{digits}f}}%" if signed else f"{{:.{digits}f}}%"
    return fmt.format(value * 100)


def _tone(value: float) -> str:
    """A 股习惯：涨/正收益红，跌/负收益绿。"""
    if value > 1e-9:
        return "up"
    if value < -1e-9:
        return "down"
    return "flat"


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def _action_badge(action: str) -> str:
    cls = {
        BUY: "badge-buy",
        SELL: "badge-sell",
        HOLD: "badge-hold",
        WATCH: "badge-watch",
    }.get(action, "badge-hold")
    return f'<span class="tag {cls}">{_esc(ACTION_LABEL.get(action, action))}</span>'


# ---------------------------------------------------------------- 页面片段


def _kpi_card(label: str, value: str, note: str, tone: str = "") -> str:
    return (
        f'<div class="kpi"><div class="kpi-label">{_esc(label)}</div>'
        f'<div class="kpi-value {tone}">{value}</div>'
        f'<div class="kpi-note">{_esc(note)}</div></div>'
    )


def _metric_card(label: str, value: str, note: str, tone: str = "") -> str:
    return (
        f'<div class="metric"><div class="metric-label">{_esc(label)}</div>'
        f'<div class="metric-value {tone}">{value}</div>'
        f'<div class="metric-note">{_esc(note)}</div></div>'
    )


def _weight_bar(weight: float, color: str = "accent") -> str:
    width = max(0.0, min(weight, 1.0)) * 100
    return (
        f'<div class="wbar"><span class="wbar-track">'
        f'<i class="wbar-fill {color}" style="width:{width:.1f}%"></i></span>'
        f'<span class="wbar-num">{weight * 100:.1f}%</span></div>'
    )


# ---------------------------------------------------------------- 各模块


def _section_overview(d: DashboardData) -> str:
    m = d.bt.metrics
    target_weight = {t.code: t.weight for t in d.targets}
    target_reason = {t.code: t.reason for t in d.targets}
    kpis = "".join(
        [
            _kpi_card(
                "年化收益",
                _pct(m["annual_return"], 2, signed=True),
                "区间年化，已含佣金与滑点",
                _tone(m["annual_return"]),
            ),
            _kpi_card(
                "最大回撤",
                _pct(m["max_drawdown"]),
                "净值序列最大峰谷跌幅",
                _tone(m["max_drawdown"]),
            ),
            _kpi_card(
                "夏普比率",
                f"{m['sharpe']:.2f}",
                "无风险利率按 2% 计",
                _tone(m["sharpe"]),
            ),
            _kpi_card(
                "目标仓位",
                _pct(d.risk_weight, 1),
                f"风险资产合计；其余 {_pct(1 - d.risk_weight, 1)} 为国债防御仓",
                "",
            ),
        ]
    )

    # 今日调仓摘要（FR-03）：卖出 → 买入 → 持有，最多 4 条
    order_rows = []
    for o in d.orders[:4]:
        order_rows.append(
            f'<li><span class="tag {"badge-buy" if o.side == BUY else "badge-sell"}">'
            f'{_esc(ACTION_LABEL.get(o.side, o.side))}</span>'
            f'<span class="sum-main"><b>{_esc(o.name)}</b>'
            f'<em>{_esc(o.code)}</em>'
            f'<span class="sum-reason">{_esc(target_reason.get(o.code) or o.note or "按目标权重调整")}</span></span>'
            f'<span class="sum-weight">{_pct(target_weight.get(o.code, 0.0), 1)}</span></li>'
        )
    if not d.orders:
        summary = (
            '<div class="empty">今日无调仓动作。'
            '目标权重与当前权重差异均在 1% 阈值内，继续持有即可。</div>'
        )
    else:
        more = (
            f'<div class="more">另有 {len(d.orders) - 4} 笔，见下方调仓清单</div>'
            if len(d.orders) > 4
            else ""
        )
        summary = f'<ul class="summary-list">{"".join(order_rows)}</ul>{more}'

    # 环形图 + 图例（FR-04）：0 权重不出现
    positives = [t for t in d.targets if t.weight > 1e-9]
    positives.sort(key=lambda t: t.weight, reverse=True)
    donut_items = [
        (d.cfg.name_of.get(t.code, t.code), t.weight, svg.color_of(t.code, i))
        for i, t in enumerate(positives)
    ]
    legend = "".join(
        f'<li><i class="dot" style="background:{color}"></i>'
        f'<span class="legend-name">{_esc(name)}</span>'
        f'<span class="legend-num">{weight * 100:.1f}%</span></li>'
        for name, weight, color in donut_items
    )
    donut = (
        f'<div class="donut-wrap">{svg.donut_svg(donut_items)}'
        f'<div class="donut-center"><b>合计</b><span>100%</span></div></div>'
        f'<ul class="legend">{legend}</ul>'
    )

    # 历史调仓（FR-05）
    if d.history:
        hist_rows = "".join(
            f"<tr><td class=\"mono\">{h['date']}</td>"
            f"<td>{_action_badge(h['side'])}</td>"
            f"<td>{_esc(h['name'])} <span class=\"muted\">{h['code']}</span></td>"
            f"<td class=\"num\">{h['slippage'] * 100:.2f}%</td></tr>"
            for h in d.history
        )
        hist = (
            '<table class="table compact"><thead><tr>'
            "<th>日期</th><th>动作</th><th>标的</th>"
            '<th class="num">滑点（回测假设）</th></tr></thead><tbody>'
            + hist_rows
            + "</tbody></table>"
        )
    else:
        hist = '<div class="empty">暂无调仓记录。</div>'

    return f"""
<section id="overview" class="section">
  <div class="section-head">
    <div><h2>总览</h2><p class="sub">调仓后目标 · 数据截至 {d.data_asof}</p></div>
    <span class="chip">累计收益 <b class="{_tone(m['total_return'])}">{_pct(m['total_return'], 2, signed=True)}</b></span>
  </div>
  <div class="kpi-grid">{kpis}</div>
  <div class="split">
    <div class="card chart-card">
      <div class="card-head"><h3>累计净值走势</h3>
        <div class="legend-inline"><i class="line-key strat"></i>策略<i class="line-key bench"></i>沪深300</div>
      </div>
      {svg.equity_chart(d.bt.equity, d.bt.benchmark)}
    </div>
    <div class="card">
      <div class="card-head"><h3>今日调仓摘要</h3><span class="muted">{len(d.orders)} 笔</span></div>
      {summary}
    </div>
  </div>
  <div class="split wide-left">
    <div class="card">
      <div class="card-head"><h3>目标持仓分布</h3><span class="muted">合计 100%</span></div>
      <div class="donut-row">{donut}</div>
    </div>
    <div class="card">
      <div class="card-head"><h3>历史调仓记录</h3><span class="muted">最近 {len(d.history)} 笔</span></div>
      {hist}
    </div>
  </div>
</section>
"""


def _section_signals(d: DashboardData) -> str:
    cfg = d.cfg
    sig_map = {s.code: s for s in d.signals}

    rows = []
    for t in sorted(d.targets, key=lambda x: x.weight, reverse=True):
        s = sig_map.get(t.code)
        prev = s.prev_weight if s else 0.0
        action = s.action if s else (HOLD if t.weight > 0 else WATCH)
        rows.append(
            "<tr>"
            f'<td class="mono">{_esc(t.code)}</td>'
            f'<td class="strong">{_esc(cfg.name_of.get(t.code, t.code))}</td>'
            f"<td>{_weight_bar(prev)}</td>"
            f"<td>{_weight_bar(t.weight)}</td>"
            f"<td>{_action_badge(action)}</td>"
            f'<td class="reason">{_esc(t.reason)}</td>'
            "</tr>"
        )

    if d.orders:
        order_rows = "".join(
            "<tr>"
            f'<td>{_action_badge(o.side)}</td>'
            f'<td class="strong">{_esc(o.name)} <span class="muted mono">{_esc(o.code)}</span></td>'
            f'<td class="num mono">{o.shares:,}</td>'
            f'<td class="num mono">{o.ref_price:.3f}</td>'
            f'<td class="num mono">{_money(o.est_amount)}</td>'
            f'<td class="num mono">{_money(o.est_fee, 2)}</td>'
            f'<td class="note">{_esc(o.note)}</td>'
            "</tr>"
            for o in d.orders
        )
        orders_table = (
            '<table class="table"><thead><tr>'
            "<th>方向</th><th>标的</th>"
            '<th class="num">数量（份）</th><th class="num">参考价</th>'
            '<th class="num">预估金额</th><th class="num">预估佣金</th>'
            "<th>备注</th></tr></thead><tbody>"
            + order_rows
            + "</tbody></table>"
        )
    else:
        orders_table = (
            '<div class="empty">今日无需下单：所有标的权重差异均在 1% 阈值内。</div>'
        )

    status_cls = "status-wait" if d.signal_state == "waiting" else "status-done"
    status_text = (
        f"等待人工执行 · {d.pending} 条信号尚未回填成交"
        if d.signal_state == "waiting"
        else "已执行 · 最近信号均有成交回填"
    )

    min_note = (
        f"其中 {d.min_commission_count} 笔触发最低佣金，小单成本占比偏高，"
        "可考虑合并下单或降低调仓频率。"
        if d.min_commission_count
        else "本次没有触发最低佣金的订单。"
    )

    return f"""
<section id="signals" class="section">
  <div class="section-head">
    <div><h2>今日信号</h2>
      <p class="sub">持有 Top {cfg.strategy.top_n} · {d.data_asof} 收盘后生成</p></div>
    <span class="status-pill {status_cls}">{_esc(status_text)}</span>
  </div>
  <div class="card">
    <div class="card-head"><h3>目标持仓</h3>
      <span class="muted">策略层只输出权重，股数见下方调仓清单</span></div>
    <table class="table">
      <thead><tr><th>代码</th><th>名称</th><th>当前权重</th><th>目标权重</th>
      <th>动作</th><th>信号依据</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
    <div class="table-foot">
      目标权重合计 <b>{_pct(d.target_total, 1)}</b>
      （风险资产 {_pct(d.risk_weight, 1)} + 防御仓 {_pct(1 - d.risk_weight, 1)}）
    </div>
  </div>
  <div class="card">
    <div class="card-head"><h3>调仓清单</h3>
      <span class="muted">按此清单在券商 App 手动下单 · 预估总佣金 {_money(d.total_fee, 2)}</span></div>
    {orders_table}
    <div class="table-foot">{_esc(min_note)}</div>
  </div>
</section>
"""


def _section_positions(d: DashboardData) -> str:
    summary = "".join(
        [
            _kpi_card("总市值", _money(d.total_mv), "Σ 份额 × 最新收盘价", ""),
            _kpi_card("总成本", _money(d.total_cost), "Σ 份额 × 加权成本价", ""),
            _kpi_card(
                "浮动盈亏",
                _money(d.total_pnl),
                f"收益率 {_pct((d.total_pnl / d.total_cost) if d.total_cost else 0, 2, signed=True)}",
                _tone(d.total_pnl),
            ),
            _kpi_card(
                "仓位",
                _pct(d.position_ratio, 1),
                f"总市值 / 账户总资产（含现金 {_money(d.cash)}）",
                "",
            ),
        ]
    )

    if d.rows:
        body = "".join(
            "<tr>"
            f'<td class="mono">{_esc(r.code)}</td>'
            f'<td class="strong">{_esc(r.name)}</td>'
            f'<td class="num mono">{r.shares:,}</td>'
            f'<td class="num mono">{r.cost_price:.3f}</td>'
            f'<td class="num mono">{r.price:.3f}</td>'
            f'<td class="num mono">{_money(r.market_value)}</td>'
            f'<td class="num mono {_tone(r.pnl)}">{_money(r.pnl)}</td>'
            f'<td class="num mono {_tone(r.pnl_pct)}">{_pct(r.pnl_pct, 2, signed=True)}</td>'
            f'<td class="num">{_pct(r.weight, 1)}</td>'
            "</tr>"
            for r in d.rows
        )
        table = (
            '<table class="table"><thead><tr>'
            '<th>代码</th><th>名称</th><th class="num">份额</th><th class="num">成本价</th>'
            '<th class="num">现价</th><th class="num">市值</th><th class="num">浮动盈亏</th>'
            '<th class="num">收益率</th><th class="num">权重</th>'
            "</tr></thead><tbody>" + body + "</tbody></table>"
        )
    else:
        table = (
            '<div class="empty"><b>当前账户无持仓。</b><br>'
            "系统按 <code>holdings.yaml</code> 计算权重差；请按实际持仓填写后重新生成看板。"
            "今日为首次建仓，直接使用「今日信号」页的调仓清单即可。</div>"
        )

    return f"""
<section id="positions" class="section">
  <div class="section-head">
    <div><h2>持仓</h2>
      <p class="sub">调仓前实际快照 · 数据截至 {d.data_asof}（与总览页的"调仓后目标"口径不同）</p></div>
    <span class="chip">现金 <b>{_money(d.cash)}</b></span>
  </div>
  <div class="kpi-grid">{summary}</div>
  <div class="card">
    <div class="card-head"><h3>持仓明细</h3>
      <span class="muted">账户真值以券商 App 为准</span></div>
    {table}
  </div>
</section>
"""


def _section_backtest(d: DashboardData) -> str:
    cfg = d.cfg
    m = d.bt.metrics
    params = "".join(
        [
            _metric_card("初始资金", _money(cfg.backtest.initial_cash), "回测本金", ""),
            _metric_card(
                "佣金",
                f"万 {cfg.cost.commission_rate * 10000:g}",
                f"每笔最低 {cfg.cost.commission_min:g} 元",
                "",
            ),
            _metric_card("滑点", _pct(cfg.cost.slippage, 2), "买向上 / 卖向下", ""),
            _metric_card("调仓频率", "每月", "最后一个交易日收盘后", ""),
        ]
    )

    metrics = "".join(
        [
            _metric_card("年化收益", _pct(m["annual_return"], 2, signed=True), "含全部成本", _tone(m["annual_return"])),
            _metric_card("最大回撤", _pct(m["max_drawdown"]), "峰谷最大跌幅", _tone(m["max_drawdown"])),
            _metric_card("夏普比率", f"{m['sharpe']:.2f}", "无风险利率 2%", _tone(m["sharpe"])),
            _metric_card("卡玛比率", f"{m['calmar']:.2f}", "年化收益 / 最大回撤", _tone(m["calmar"])),
            _metric_card("年化波动率", _pct(m["volatility"]), "日收益标准差 × √252", ""),
            _metric_card("周胜率", _pct(m["win_rate"], 1), "周收益 > 0 的占比", ""),
            _metric_card(
                "超额收益",
                _pct(m["excess_return"], 2, signed=True),
                f"相对沪深300（{_pct(m['benchmark_annual'], 2, signed=True)}）",
                _tone(m["excess_return"]),
            ),
            _metric_card("年换手率", f"{m['annual_turnover']:.2f}x", "买卖金额 / 平均资产 / 年", ""),
        ]
    )

    total_fee = sum(f.fee for f in d.bt.fills)
    return f"""
<section id="backtest" class="section">
  <div class="section-head">
    <div><h2>回测报告</h2>
      <p class="sub">{cfg.backtest.start} ~ {cfg.backtest.end} · 全样本，未做样本外切分</p></div>
    <span class="chip">调仓 <b>{len(d.bt.plans)}</b> 次 · 成交 <b>{len(d.bt.fills)}</b> 笔</span>
  </div>
  <div class="card">
    <div class="card-head"><h3>回测参数</h3>
      <span class="muted">与实际运行参数同源，非展示文案</span></div>
    <div class="metric-grid params">{params}</div>
  </div>
  <div class="card">
    <div class="card-head"><h3>关键指标</h3>
      <span class="muted">口径唯一实现在 backtest/metrics.py</span></div>
    <div class="metric-grid">{metrics}</div>
  </div>
  <div class="split">
    <div class="card chart-card">
      <div class="card-head"><h3>净值对比</h3>
        <div class="legend-inline"><i class="line-key strat"></i>策略<i class="line-key bench"></i>沪深300</div>
      </div>
      {svg.equity_chart(d.bt.equity, d.bt.benchmark)}
    </div>
    <div class="card chart-card">
      <div class="card-head"><h3>回撤曲线</h3>
        <span class="muted">最大 {_pct(m['max_drawdown'])}</span></div>
      {svg.drawdown_chart(d.bt.equity)}
    </div>
  </div>
  <div class="note-row">
    <span>样本外提示：当前区间为全样本回测，参数未做样本内外切分；上线前建议按
    2021–2024 定参、2025–2026 仅验证，不回调参数。</span>
    <span>累计成本：佣金 {_money(total_fee)}（{len(d.bt.fills)} 笔成交）。</span>
  </div>
</section>
"""


# ---------------------------------------------------------------- 主渲染


def render_html(d: DashboardData) -> str:
    demo_badge = (
        '<span class="badge badge-demo" title="使用内置合成行情，不代表真实策略表现">演示数据</span>'
        if d.is_demo
        else ""
    )
    stale_badge = (
        f'<span class="badge badge-warn">数据未更新 · 最新 {d.data_asof}</span>'
        if d.data_stale
        else ""
    )
    status_cls = "badge-wait" if d.signal_state == "waiting" else "badge-done"

    body = "".join(
        [
            _section_overview(d),
            _section_signals(d),
            _section_positions(d),
            _section_backtest(d),
        ]
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(d.cfg.strategy.name)} · 策略看板</title>
<style>{CSS}</style>
</head>
<body>
<div class="app">
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-mark">ETF</div>
      <div class="brand-text"><b>动量轮动</b><span>策略看板</span></div>
    </div>
    <nav class="nav">
      <a href="#overview"><i>◫</i>总览</a>
      <a href="#signals"><i>◎</i>今日信号</a>
      <a href="#positions"><i>▤</i>持仓</a>
      <a href="#backtest"><i>◔</i>回测报告</a>
    </nav>
    <div class="side-foot">
      <dl>
        <dt>数据源</dt><dd>{_esc(d.source)}</dd>
        <dt>更新时间</dt><dd>{d.data_asof}</dd>
        <dt>策略状态</dt><dd>{_esc(d.status_label)}</dd>
      </dl>
      <p class="side-note">只出信号，不下单</p>
    </div>
  </aside>
  <main class="main">
    <header class="topbar">
      <div>
        <h1>{_esc(d.cfg.strategy.name)}</h1>
        <p class="sub">生成于 {d.generated_at:%Y-%m-%d %H:%M} · 数据截至 {d.data_asof}</p>
      </div>
      <div class="badges">
        {demo_badge}{stale_badge}
        <span class="badge {status_cls}">{_esc(d.status_label)}</span>
      </div>
    </header>
    {body}
    <footer class="footer">
      <span>本看板由 <code>etfm dashboard</code> 生成，单文件、无外部依赖、无需 JavaScript。</span>
      <span>{"当前为演示数据（mock），仅用于验证链路，不构成任何投资建议。" if d.is_demo else "数据来自 akshare，投资决策请自行复核。"}</span>
    </footer>
  </main>
</div>
</body>
</html>
"""


CSS = """
:root{
  --bg:#F6F7F8; --card:#FFFFFF; --border:#E6E7E4;
  --text:#1B1D1F; --text2:#5F6469; --muted:#969BA1;
  --up:#C0392B; --down:#1A8A4E; --accent:#1E4E79; --sidebar:#191E24;
  --radius:10px;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0; background:var(--bg); color:var(--text);
  font-family:"PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif;
  font-size:13px; line-height:1.6;
  -webkit-font-smoothing:antialiased;
}
.app{display:grid; grid-template-columns:216px minmax(0,1fr); min-height:100vh}
.mono,.num{font-variant-numeric:tabular-nums}
code{font-family:ui-monospace,Consolas,monospace; font-size:12px; background:#F1F2F0;
  padding:1px 5px; border-radius:4px}

/* 侧边栏 */
.sidebar{
  background:var(--sidebar); color:#C9CDD3; display:flex; flex-direction:column;
  padding:22px 14px; position:sticky; top:0; height:100vh;
}
.brand{display:flex; align-items:center; gap:10px; padding:0 6px 22px}
.brand-mark{
  width:34px; height:34px; border-radius:8px; background:var(--accent);
  color:#fff; font-weight:700; font-size:12px; letter-spacing:.5px;
  display:flex; align-items:center; justify-content:center;
}
.brand-text{display:flex; flex-direction:column; line-height:1.25}
.brand-text b{color:#fff; font-size:14px}
.brand-text span{font-size:11px; color:#8B929B}
.nav{display:flex; flex-direction:column; gap:2px; margin-top:6px}
.nav a{
  display:flex; align-items:center; gap:10px; color:#B7BDC6; text-decoration:none;
  padding:9px 10px; border-radius:8px; font-size:13px;
}
.nav a i{font-style:normal; width:16px; text-align:center; color:#7E8792; font-size:12px}
.nav a:hover{background:rgba(255,255,255,.06); color:#fff}
.side-foot{margin-top:auto; padding:14px 8px 0; border-top:1px solid rgba(255,255,255,.08)}
.side-foot dl{margin:0; display:grid; grid-template-columns:auto 1fr; gap:4px 10px; font-size:11px}
.side-foot dt{color:#7E8792}
.side-foot dd{margin:0; color:#D7DBE0; text-align:right; font-variant-numeric:tabular-nums}
.side-note{margin:12px 0 0; font-size:11px; color:#6F7782; letter-spacing:.3px}

/* 主区 */
.main{padding:22px 26px 40px; max-width:1360px; width:100%}
.topbar{display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:18px}
.topbar h1{margin:0; font-size:20px; font-weight:600; letter-spacing:.2px}
.sub{margin:3px 0 0; color:var(--text2); font-size:12px}
.badges{display:flex; gap:8px; align-items:center; flex-wrap:wrap; justify-content:flex-end}
.badge{font-size:11px; padding:3px 9px; border-radius:999px; border:1px solid var(--border);
  color:var(--text2); background:#fff; white-space:nowrap}
.badge-demo{background:#FFF7E8; border-color:#F0DFC0; color:#8A6220}
.badge-warn{background:#FDECEA; border-color:#F3C8C2; color:var(--up)}
.badge-wait{background:#EEF4FA; border-color:#D3E1EF; color:var(--accent)}
.badge-done{background:#EEF7F1; border-color:#CFE6D8; color:var(--down)}

/* 区块 */
.section{margin-bottom:26px; scroll-margin-top:16px}
.section-head{display:flex; justify-content:space-between; align-items:flex-end; gap:12px; margin:0 2px 12px}
.section-head h2{margin:0; font-size:15px; font-weight:600}
.chip{font-size:11px; color:var(--text2); background:#fff; border:1px solid var(--border);
  padding:4px 10px; border-radius:999px; white-space:nowrap}
.chip b{font-weight:600; margin-left:2px}
.status-pill{font-size:11px; padding:4px 10px; border-radius:999px; white-space:nowrap}
.status-wait{background:#EEF4FA; color:var(--accent)}
.status-done{background:#EEF7F1; color:var(--down)}

/* 卡片 */
.card{background:var(--card); border:1px solid var(--border); border-radius:var(--radius);
  padding:16px 18px; margin-bottom:14px}
.card-head{display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px}
.card-head h3{margin:0; font-size:13px; font-weight:600}
.muted{color:var(--muted); font-size:11px}
.split{display:grid; grid-template-columns:1.55fr 1fr; gap:14px}
.split.wide-left{grid-template-columns:1fr 1.55fr}
.split .card{margin-bottom:0}
@media (max-width:1180px){.split,.split.wide-left{grid-template-columns:1fr}}

/* KPI */
.kpi-grid{display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-bottom:14px}
.kpi{background:#fff; border:1px solid var(--border); border-radius:var(--radius); padding:14px 16px}
.kpi-label{font-size:12px; color:var(--text2)}
.kpi-value{font-size:25px; font-weight:600; margin:4px 0 2px; font-variant-numeric:tabular-nums; letter-spacing:-.2px}
.kpi-note{font-size:11px; color:var(--muted); line-height:1.45}
.up{color:var(--up)}
.down{color:var(--down)}
.flat{color:var(--text)}

/* 指标网格 */
.metric-grid{display:grid; grid-template-columns:repeat(4,1fr); gap:1px; background:var(--border);
  border:1px solid var(--border); border-radius:8px; overflow:hidden}
.metric{background:#fff; padding:12px 14px}
.metric-label{font-size:11px; color:var(--text2)}
.metric-value{font-size:19px; font-weight:600; margin:2px 0; font-variant-numeric:tabular-nums}
.metric-note{font-size:10.5px; color:var(--muted)}
.metric-grid.params .metric-value{font-size:16px}

/* 图表 */
.chart-card{padding-bottom:8px}
.chart{width:100%; height:auto; display:block}
.legend-inline{display:flex; align-items:center; gap:6px; font-size:11px; color:var(--text2)}
.line-key{display:inline-block; width:18px; height:0; border-top:2px solid var(--accent); margin-left:8px}
.line-key.bench{border-top:2px dashed #B4B9BF}
.line-key.strat{margin-left:0}

/* 调仓摘要 */
.summary-list{list-style:none; margin:0; padding:0}
.summary-list li{display:flex; align-items:flex-start; gap:10px; padding:10px 0; border-bottom:1px dashed #EFF0EE}
.summary-list li:last-child{border-bottom:0}
.sum-main{display:flex; flex-direction:column; flex:1; min-width:0}
.sum-main b{font-weight:600; font-size:13px}
.sum-main em{font-style:normal; color:var(--muted); font-size:11px; font-variant-numeric:tabular-nums}
.sum-reason{color:var(--text2); font-size:11px; margin-top:1px}
.sum-weight{font-size:13px; font-variant-numeric:tabular-nums; color:var(--text2)}
.more{margin-top:8px; font-size:11px; color:var(--muted)}

/* 徽标 */
.tag{display:inline-block; min-width:22px; text-align:center; font-size:11px;
  padding:1px 6px; border-radius:5px; line-height:1.6; white-space:nowrap}
.badge-buy{background:#FDECEA; color:var(--up)}
.badge-sell{background:#EAF5EE; color:var(--down)}
.badge-hold{background:#F1F2F0; color:var(--text2)}
.badge-watch{background:#F7F7F5; color:var(--muted); border:1px solid #EDEEEC}

/* 表格 */
.table{width:100%; border-collapse:collapse; font-size:12px}
.table th{font-weight:500; color:var(--muted); text-align:left; padding:7px 8px;
  border-bottom:1px solid var(--border); white-space:nowrap; font-size:11px}
.table td{padding:8px; border-bottom:1px solid #F3F4F2; vertical-align:middle}
.table tbody tr:last-child td{border-bottom:0}
.table.compact td{padding:6px 6px}
.table .num{text-align:right}
.table .strong{font-weight:500}
.table .reason{color:var(--text2); font-size:11px; max-width:320px}
.table .note{color:var(--text2); font-size:11px}
.table-foot{margin-top:10px; padding-top:10px; border-top:1px solid #F3F4F2;
  color:var(--text2); font-size:11px}
.table-foot b{color:var(--text); font-weight:600}

/* 权重条 */
.wbar{display:flex; align-items:center; gap:8px; min-width:120px}
.wbar-track{flex:1; height:6px; background:#F1F2F0; border-radius:3px; overflow:hidden; display:block}
.wbar-fill{display:block; height:100%; background:var(--accent); border-radius:3px}
.wbar-num{width:44px; text-align:right; font-size:11px; color:var(--text2); font-variant-numeric:tabular-nums}

/* 环形图 */
.donut-row{display:flex; align-items:center; gap:22px; padding:4px 2px}
.donut-wrap{position:relative; width:148px; height:148px; flex:0 0 148px}
.donut{width:148px; height:148px; display:block}
.donut-center{position:absolute; inset:0; display:flex; flex-direction:column;
  align-items:center; justify-content:center; line-height:1.2}
.donut-center b{font-size:11px; color:var(--muted); font-weight:400}
.donut-center span{font-size:18px; font-weight:600}
.legend{list-style:none; margin:0; padding:0; flex:1; min-width:0}
.legend li{display:flex; align-items:center; gap:8px; padding:5px 0; font-size:12px}
.dot{width:9px; height:9px; border-radius:3px; flex:0 0 9px}
.legend-name{flex:1; color:var(--text2); overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.legend-num{font-variant-numeric:tabular-nums; color:var(--text)}

/* 空状态与页脚 */
.empty{color:var(--muted); font-size:12px; padding:22px 8px; text-align:center; line-height:1.9}
.empty code{background:#F1F2F0}
.note-row{display:flex; justify-content:space-between; gap:16px; color:var(--muted);
  font-size:11px; padding:0 4px; flex-wrap:wrap}
.footer{display:flex; justify-content:space-between; gap:16px; margin-top:26px; padding-top:14px;
  border-top:1px solid var(--border); color:var(--muted); font-size:11px; flex-wrap:wrap}

/* 响应式（文档 §7.3） */
@media (max-width:1180px){
  .kpi-grid{grid-template-columns:repeat(2,1fr)}
  .metric-grid{grid-template-columns:repeat(2,1fr)}
}
@media (max-width:820px){
  .app{grid-template-columns:1fr}
  .sidebar{position:static; height:auto; flex-direction:column; padding:14px}
  .nav{flex-direction:row; overflow-x:auto; gap:4px}
  .nav a{padding:7px 12px; white-space:nowrap}
  .side-foot{margin-top:10px; border-top:0; padding:6px 2px 0}
  .side-foot dl{grid-template-columns:auto 1fr; gap:2px 10px}
  .side-foot dd{text-align:left}
  .main{padding:16px 14px 28px}
  .kpi-grid{grid-template-columns:1fr}
  .metric-grid{grid-template-columns:1fr 1fr}
  .donut-row{flex-direction:column; align-items:flex-start; gap:12px}
  .legend{width:100%}
  .table{font-size:11.5px}
  .table .reason{display:none}
}
"""
