import { useEffect, useMemo, useState } from "react";
import { useBacktest } from "../api/queries";
import type { BacktestParams, BacktestQuery, Kpis } from "../api/types";
import { DrawdownChart, EquityChart } from "../components/charts";
import { Card, Chip, ErrorPanel, Loading, MetricCard, Tag } from "../components/ui";
import { useToast } from "../components/Toast";
import { money, pct, toneOf } from "../lib/format";

interface FormState {
  momentum_window: string;
  top_n: string;
  max_risk_weight: string;
  commission_rate: string;
  commission_min: string;
  slippage: string;
  start: string;
  end: string;
}

function toForm(params: BacktestParams): FormState {
  return {
    momentum_window: String(params.strategy.momentum_window),
    top_n: String(params.strategy.top_n),
    max_risk_weight: String(params.strategy.max_risk_weight),
    commission_rate: String(params.cost.commission_rate),
    commission_min: String(params.cost.commission_min),
    slippage: String(params.cost.slippage),
    start: params.start,
    end: params.end,
  };
}

function parseForm(form: FormState): BacktestQuery {
  const window = Number(form.momentum_window);
  if (!Number.isInteger(window) || window < 5 || window > 250) {
    throw new Error("动量窗口需为 5–250 的整数");
  }
  const topN = Number(form.top_n);
  if (!Number.isInteger(topN) || topN < 1 || topN > 3) {
    throw new Error("持有数量需为 1–3 的整数（权重数组只定义了 3 档）");
  }
  const risk = Number(form.max_risk_weight);
  if (!Number.isFinite(risk) || risk <= 0 || risk > 1) {
    throw new Error("风险仓位上限需在 (0, 1] 之间");
  }
  const rate = Number(form.commission_rate);
  if (!Number.isFinite(rate) || rate < 0 || rate > 0.01) {
    throw new Error("佣金费率需在 0–1% 之间");
  }
  const minFee = Number(form.commission_min);
  if (!Number.isFinite(minFee) || minFee < 0) {
    throw new Error("最低佣金不能为负");
  }
  const slippage = Number(form.slippage);
  if (!Number.isFinite(slippage) || slippage < 0 || slippage > 0.02) {
    throw new Error("滑点需在 0–2% 之间");
  }
  if (!form.start || !form.end) {
    throw new Error("回测区间不能为空");
  }
  if (form.start >= form.end) {
    throw new Error("开始日期必须早于结束日期");
  }

  return {
    momentum_window: window,
    top_n: topN,
    max_risk_weight: risk,
    commission_rate: rate,
    commission_min: minFee,
    slippage,
    start: form.start,
    end: form.end,
  };
}

type MetricKey = keyof Kpis;

const PERCENT_KEYS: MetricKey[] = [
  "annual_return",
  "max_drawdown",
  "volatility",
  "win_rate",
  "excess_return",
  "total_return",
  "benchmark_annual",
  "risk_weight",
];

function deltaOf(
  key: MetricKey,
  current: Kpis,
  previous: Kpis | null,
): { text: string; tone: "up" | "down" | "flat" } | undefined {
  if (!previous) return undefined;
  const diff = current[key] - previous[key];
  if (!Number.isFinite(diff) || Math.abs(diff) < 1e-9) {
    return { text: "持平", tone: "flat" };
  }
  const text = PERCENT_KEYS.includes(key)
    ? `${diff > 0 ? "▲" : "▼"} ${Math.abs(diff * 100).toFixed(2)}pp`
    : `${diff > 0 ? "▲" : "▼"} ${Math.abs(diff).toFixed(2)}`;
  return { text, tone: toneOf(diff) };
}

export function BacktestPage() {
  const toast = useToast();
  const [query, setQuery] = useState<BacktestQuery>({});
  const [form, setForm] = useState<FormState | null>(null);
  const [touched, setTouched] = useState(false);
  const [previous, setPrevious] = useState<Kpis | null>(null);

  const { data, isFetching, error, refetch } = useBacktest(query);

  useEffect(() => {
    if (!data || touched) return;
    setForm(toForm(data.params));
  }, [data, touched]);

  const update = (key: keyof FormState, value: string) => {
    setTouched(true);
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  const run = () => {
    if (!form) return;
    let parsed: BacktestQuery;
    try {
      parsed = parseForm(form);
    } catch (err) {
      toast("error", err instanceof Error ? err.message : "参数不合法");
      return;
    }
    setPrevious(data?.metrics ?? null);
    setQuery(parsed);
    setTouched(true);
  };

  const reset = () => {
    setQuery({});
    setTouched(false);
    setPrevious(null);
  };

  const metrics = data?.metrics;
  const positives = useMemo(() => data?.equity.dates.length ?? 0, [data]);

  if (isFetching && !data) return <Loading text="正在运行回测（首次约 2 秒）…" />;
  if (error) return <ErrorPanel error={error} onRetry={() => void refetch()} />;
  if (!data || !metrics || !form) return null;

  return (
    <>
      <div className="section-head">
        <div>
          <h2>回测报告</h2>
          <p className="sub">{data.params.start} ~ {data.params.end} · 全样本，未做样本外切分</p>
        </div>
        <div className="top-actions">
          <Chip>
            调仓 <b>{data.counts.rebalances}</b> 次 · 成交 <b>{data.counts.fills}</b> 笔
          </Chip>
          {isFetching && <span className="muted">计算中…</span>}
        </div>
      </div>

      <Card
        title="回测参数"
        extra={<span className="muted">修改后点击「运行回测」，结果与指标同步刷新</span>}
      >
        <div className="form-grid">
          <div className="field">
            <label>动量窗口（交易日）</label>
            <input className="input" value={form.momentum_window} onChange={(e) => update("momentum_window", e.target.value)} />
            <span className="hint">5–250，默认 60</span>
          </div>
          <div className="field">
            <label>持有数量 Top N</label>
            <input className="input" value={form.top_n} onChange={(e) => update("top_n", e.target.value)} />
            <span className="hint">1–3，默认 3</span>
          </div>
          <div className="field">
            <label>风险仓位上限</label>
            <input className="input" value={form.max_risk_weight} onChange={(e) => update("max_risk_weight", e.target.value)} />
            <span className="hint">0–1，默认 0.70</span>
          </div>
          <div className="field">
            <label>滑点</label>
            <input className="input" value={form.slippage} onChange={(e) => update("slippage", e.target.value)} />
            <span className="hint">默认 0.001（0.10%）</span>
          </div>
          <div className="field">
            <label>佣金费率</label>
            <input className="input" value={form.commission_rate} onChange={(e) => update("commission_rate", e.target.value)} />
            <span className="hint">默认 0.00015（万 1.5）</span>
          </div>
          <div className="field">
            <label>最低佣金（元/笔）</label>
            <input className="input" value={form.commission_min} onChange={(e) => update("commission_min", e.target.value)} />
            <span className="hint">默认 5.00</span>
          </div>
          <div className="field">
            <label>开始日期</label>
            <input className="input" type="date" value={form.start} onChange={(e) => update("start", e.target.value)} />
          </div>
          <div className="field">
            <label>结束日期</label>
            <input className="input" type="date" value={form.end} onChange={(e) => update("end", e.target.value)} />
          </div>
        </div>
        <div className="form-actions">
          <span className="hint">初始资金 {money(data.params.initial_cash)} · 基准 {data.params.benchmark}</span>
          <button className="btn" onClick={reset} disabled={isFetching}>
            恢复默认
          </button>
          <button className="btn btn-primary" onClick={run} disabled={isFetching}>
            {isFetching ? "运行中…" : "运行回测"}
          </button>
        </div>
      </Card>

      <Card
        title="关键指标"
        extra={
          <span className="muted">
            {previous ? "括号内为相对上一次运行的变化" : "口径唯一实现在 backtest/metrics.py"}
          </span>
        }
      >
        <div className="metric-grid">
          <MetricCard
            label="年化收益"
            value={pct(metrics.annual_return, 2, true)}
            note="含全部成本"
            tone={toneOf(metrics.annual_return)}
            delta={deltaOf("annual_return", metrics, previous)}
          />
          <MetricCard
            label="最大回撤"
            value={pct(metrics.max_drawdown)}
            note="峰谷最大跌幅"
            tone={toneOf(metrics.max_drawdown)}
            delta={deltaOf("max_drawdown", metrics, previous)}
          />
          <MetricCard
            label="夏普比率"
            value={metrics.sharpe.toFixed(2)}
            note="无风险利率 2%"
            tone={toneOf(metrics.sharpe)}
            delta={deltaOf("sharpe", metrics, previous)}
          />
          <MetricCard
            label="卡玛比率"
            value={metrics.calmar.toFixed(2)}
            note="年化收益 / 最大回撤"
            tone={toneOf(metrics.calmar)}
            delta={deltaOf("calmar", metrics, previous)}
          />
          <MetricCard
            label="年化波动率"
            value={pct(metrics.volatility)}
            note="日收益标准差 × √252"
            delta={deltaOf("volatility", metrics, previous)}
          />
          <MetricCard
            label="周胜率"
            value={pct(metrics.win_rate, 1)}
            note="周收益 > 0 的占比"
            delta={deltaOf("win_rate", metrics, previous)}
          />
          <MetricCard
            label="超额收益"
            value={pct(metrics.excess_return, 2, true)}
            note={`相对沪深300（${pct(metrics.benchmark_annual, 2, true)}）`}
            tone={toneOf(metrics.excess_return)}
            delta={deltaOf("excess_return", metrics, previous)}
          />
          <MetricCard
            label="年换手率"
            value={`${metrics.annual_turnover.toFixed(2)}x`}
            note="买卖金额 / 平均资产 / 年"
            delta={deltaOf("annual_turnover", metrics, previous)}
          />
        </div>
      </Card>

      <div className="split">
        <Card
          title="净值对比"
          className="chart-card"
          extra={
            <div className="legend-inline">
              <i className="line-key strat" />
              策略
              <i className="line-key bench" />
              沪深300
            </div>
          }
        >
          <EquityChart dates={data.equity.dates} strategy={data.equity.strategy} benchmark={data.equity.benchmark} />
        </Card>
        <Card
          title="回撤曲线"
          className="chart-card"
          extra={<span className="muted">最大 {pct(metrics.max_drawdown)}</span>}
        >
          <DrawdownChart dates={data.drawdown.dates} values={data.drawdown.values} />
        </Card>
      </div>

      <Card
        title="最近调仓明细"
        extra={<span className="muted">最近 {data.plans.length} 次 · 累计佣金 {money(data.counts.total_fee)}</span>}
      >
        <div className="table-wrap">
          <table className="table compact">
            <thead>
              <tr>
                <th>日期</th>
                <th>动作</th>
                <th>标的</th>
                <th className="num">份数</th>
                <th className="num">成交价</th>
                <th className="num">金额</th>
                <th className="num">佣金</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {data.plans
                .slice()
                .reverse()
                .flatMap((plan) =>
                  plan.orders.map((order) => (
                    <tr key={`${plan.date}-${order.code}-${order.side}`}>
                      <td className="mono">{plan.date}</td>
                      <td>
                        <Tag action={order.side} />
                      </td>
                      <td>
                        {order.name} <span className="muted">{order.code}</span>
                      </td>
                      <td className="num mono">{order.shares.toLocaleString()}</td>
                      <td className="num mono">{order.ref_price?.toFixed(3) ?? "—"}</td>
                      <td className="num mono">{money(order.est_amount)}</td>
                      <td className="num mono">{money(order.est_fee, 2)}</td>
                      <td className="note">{order.note}</td>
                    </tr>
                  )),
                )}
            </tbody>
          </table>
        </div>
        <div className="note-row" style={{ marginTop: 10 }}>
          <span>样本外提示：当前区间为全样本回测，参数未做样本内外切分；上线前建议按 2021–2024 定参、2025–2026 仅验证。</span>
          <span>回测 {positives} 个交易日</span>
        </div>
      </Card>
    </>
  );
}
