import { useOverview } from "../api/queries";
import { DonutChart, EquityChart } from "../components/charts";
import { Card, Chip, Empty, ErrorPanel, KpiCard, Loading, Tag } from "../components/ui";
import { money, pct, toneOf } from "../lib/format";

export function OverviewPage() {
  const { data, isLoading, error, refetch } = useOverview();

  if (isLoading) return <Loading text="正在计算总览…" />;
  if (error) return <ErrorPanel error={error} onRetry={() => void refetch()} />;
  if (!data) return null;

  const { kpis, equity, orders, targets, history } = data;
  const weightOf = new Map(targets.map((t) => [t.code, t.target_weight]));
  const positives = targets
    .filter((t) => t.target_weight > 1e-9)
    .sort((a, b) => b.target_weight - a.target_weight)
    .map((t) => ({ code: t.code, name: t.name, weight: t.target_weight }));

  return (
    <>
      <div className="section-head">
        <div>
          <h2>总览</h2>
          <p className="sub">调仓后目标 · 数据截至 {data.data_asof}</p>
        </div>
        <Chip>
          累计收益 <b className={toneOf(kpis.total_return)}>{pct(kpis.total_return, 2, true)}</b>
        </Chip>
      </div>

      <div className="kpi-grid">
        <KpiCard
          label="年化收益"
          value={pct(kpis.annual_return, 2, true)}
          note="区间年化，已含佣金与滑点"
          tone={toneOf(kpis.annual_return)}
        />
        <KpiCard
          label="最大回撤"
          value={pct(kpis.max_drawdown)}
          note="净值序列最大峰谷跌幅"
          tone={toneOf(kpis.max_drawdown)}
        />
        <KpiCard label="夏普比率" value={kpis.sharpe.toFixed(2)} note="无风险利率按 2% 计" tone={toneOf(kpis.sharpe)} />
        <KpiCard
          label="目标仓位"
          value={pct(kpis.risk_weight, 1)}
          note={`风险资产合计；其余 ${pct(1 - kpis.risk_weight, 1)} 为国债防御仓`}
        />
      </div>

      <div className="split">
        <Card
          title="累计净值走势"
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
          <EquityChart dates={equity.dates} strategy={equity.strategy} benchmark={equity.benchmark} />
        </Card>

        <Card title="今日调仓摘要" extra={<span className="muted">{orders.length} 笔</span>}>
          {orders.length === 0 ? (
            <Empty>今日无调仓动作。目标权重与当前权重差异均在 1% 阈值内，继续持有即可。</Empty>
          ) : (
            <>
              <ul className="summary-list">
                {orders.slice(0, 4).map((order) => (
                  <li key={`${order.code}-${order.side}`}>
                    <Tag action={order.side} />
                    <span className="sum-main">
                      <b>{order.name}</b>
                      <em>{order.code}</em>
                      <span className="sum-reason">{order.reason || order.note || "按目标权重调整"}</span>
                    </span>
                    <span className="sum-weight">{pct(weightOf.get(order.code) ?? 0, 1)}</span>
                  </li>
                ))}
              </ul>
              {orders.length > 4 && <div className="muted" style={{ marginTop: 8 }}>另有 {orders.length - 4} 笔，见「今日信号」页</div>}
            </>
          )}
        </Card>
      </div>

      <div className="split wide-left" style={{ marginTop: 14 }}>
        <Card title="目标持仓分布" extra={<span className="muted">合计 100%</span>}>
          <DonutChart items={positives} />
        </Card>

        <Card title="历史调仓记录" extra={<span className="muted">最近 {history.length} 笔</span>}>
          {history.length === 0 ? (
            <Empty>暂无调仓记录。</Empty>
          ) : (
            <div className="table-wrap">
              <table className="table compact">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>动作</th>
                    <th>标的</th>
                    <th className="num">份数</th>
                    <th className="num">滑点（回测假设）</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((item, index) => (
                    <tr key={`${item.date}-${item.code}-${index}`}>
                      <td className="mono">{item.date}</td>
                      <td>
                        <Tag action={item.side} />
                      </td>
                      <td>
                        {item.name} <span className="muted">{item.code}</span>
                      </td>
                      <td className="num mono">{item.shares.toLocaleString()}</td>
                      <td className="num">{pct(item.slippage, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <div className="note-row" style={{ marginTop: 14 }}>
        <span>回测调仓 {data.counts.rebalances} 次 · 成交 {data.counts.fills} 笔 · 累计佣金 {money(data.counts.total_fee)}</span>
        <span>持仓市值 {money(data.positions.total_mv)} · 现金 {money(data.positions.cash)} · 仓位 {pct(data.positions.position_ratio, 1)}</span>
      </div>
    </>
  );
}
