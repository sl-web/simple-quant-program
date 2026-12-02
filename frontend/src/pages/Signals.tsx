import { useNavigate } from "react-router-dom";
import { useSignal, useGenerateSignal } from "../api/queries";
import type { Order } from "../api/types";
import { FillPanel } from "../components/FillPanel";
import { Card, Chip, Empty, ErrorPanel, Loading, Tag, WeightBar } from "../components/ui";
import { useToast } from "../components/Toast";
import { money, pct } from "../lib/format";

function ordersToText(date: string, orders: Order[], totalFee: number): string {
  if (orders.length === 0) return `${date} 无调仓动作。`;
  const lines = [`${date} 调仓清单（共 ${orders.length} 笔）`, ""];
  orders.forEach((order, index) => {
    lines.push(
      `${index + 1}. ${order.side_label} ${order.name}(${order.code}) ` +
        `${order.shares.toLocaleString()} 份 @ ${order.ref_price?.toFixed(3) ?? "—"} ` +
        `≈ ${money(order.est_amount)}，佣金 ${money(order.est_fee, 2)}` +
        (order.note ? `（${order.note}）` : ""),
    );
  });
  lines.push("", `预估总佣金 ${money(totalFee, 2)}`);
  return lines.join("\n");
}

export function SignalsPage() {
  const toast = useToast();
  const navigate = useNavigate();
  const { data, isLoading, error, refetch } = useSignal();
  const generate = useGenerateSignal();

  if (isLoading) return <Loading text="正在生成今日信号…" />;
  if (error) return <ErrorPanel error={error} onRetry={() => void refetch()} />;
  if (!data) return null;

  const copy = async () => {
    const text = ordersToText(data.date, data.orders, data.total_fee);
    try {
      await navigator.clipboard.writeText(text);
      toast("success", "调仓清单已复制，可直接粘贴到券商 App 或备忘");
    } catch {
      toast("error", "浏览器拒绝了剪贴板访问，请手动选择文本复制");
    }
  };

  const onGenerate = () => {
    generate.mutate(undefined, {
      onSuccess: (result) => {
        toast("success", `已生成并落库 ${result.signal_ids.length} 条信号，可在下方回填成交`);
      },
      onError: (err) => toast("error", err instanceof Error ? err.message : "生成失败"),
    });
  };

  const sortedTargets = [...data.targets].sort((a, b) => b.target_weight - a.target_weight);

  return (
    <>
      <div className="section-head">
        <div>
          <h2>今日信号</h2>
          <p className="sub">持有 Top {data.top_n} · {data.date} 收盘后生成</p>
        </div>
        <div className="top-actions">
          <Chip>
            账户市值 <b>{money(data.nav)}</b>
          </Chip>
          <button className="btn btn-sm" onClick={() => void refetch()}>
            重新计算
          </button>
          <button className="btn btn-sm" onClick={onGenerate} disabled={generate.isPending}>
            {generate.isPending ? "生成中…" : "生成并落库"}
          </button>
          <button
            className="btn btn-sm btn-primary"
            onClick={() => navigate("/execution?auto=1")}
            disabled={data.orders.length === 0}
          >
            预览并执行
          </button>
        </div>
      </div>

      <Card
        title="目标持仓"
        extra={<span className="muted">策略层只输出权重，股数见下方清单</span>}
      >
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>代码</th>
                <th>名称</th>
                <th>当前权重</th>
                <th>目标权重</th>
                <th>动作</th>
                <th>信号依据</th>
              </tr>
            </thead>
            <tbody>
              {sortedTargets.map((target) => (
                <tr key={target.code}>
                  <td className="mono">{target.code}</td>
                  <td className="strong">{target.name}</td>
                  <td>
                    <WeightBar value={target.prev_weight} muted />
                  </td>
                  <td>
                    <WeightBar value={target.target_weight} />
                  </td>
                  <td>
                    <Tag action={target.action} />
                  </td>
                  <td className="reason">{target.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          <span>
            目标权重合计 <b>{pct(data.target_total, 1)}</b>（风险资产 {pct(data.risk_weight, 1)} + 防御仓{" "}
            {pct(1 - data.risk_weight, 1)}）
          </span>
          <span className={`badge ${data.status.state === "waiting" ? "badge-wait" : "badge-done"}`}>
            {data.status.label}
            {data.status.pending > 0 ? ` · ${data.status.pending} 条待回填` : ""}
          </span>
        </div>
      </Card>

      <Card
        title="调仓清单"
        extra={
          <div className="top-actions">
            <span className="muted">预估总佣金 {money(data.total_fee, 2)}</span>
            <button className="btn btn-sm" onClick={copy} disabled={data.orders.length === 0}>
              复制清单
            </button>
          </div>
        }
      >
        {data.orders.length === 0 ? (
          <Empty>今日无需下单：所有标的权重差异均在 1% 阈值内。</Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>方向</th>
                  <th>标的</th>
                  <th className="num">数量（份）</th>
                  <th className="num">参考价</th>
                  <th className="num">预估金额</th>
                  <th className="num">预估佣金</th>
                  <th>备注</th>
                </tr>
              </thead>
              <tbody>
                {data.orders.map((order) => (
                  <tr key={`${order.code}-${order.side}`}>
                    <td>
                      <Tag action={order.side} />
                    </td>
                    <td className="strong">
                      {order.name} <span className="muted mono">{order.code}</span>
                    </td>
                    <td className="num mono">{order.shares.toLocaleString()}</td>
                    <td className="num mono">{order.ref_price?.toFixed(3) ?? "—"}</td>
                    <td className="num mono">{money(order.est_amount)}</td>
                    <td className="num mono">{money(order.est_fee, 2)}</td>
                    <td className="note">{order.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="table-foot">
          <span>
            {data.min_commission_count > 0
              ? `其中 ${data.min_commission_count} 笔触发最低佣金，小单成本占比偏高，可考虑合并下单或降低调仓频率。`
              : "本次没有触发最低佣金的订单。"}
          </span>
          <span>同一标的当日不会既买又卖；交易单位按 100 份取整。</span>
        </div>
      </Card>

      <FillPanel />
    </>
  );
}
