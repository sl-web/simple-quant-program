import { useMemo, useState } from "react";
import { useRecordFill, useUnfilled } from "../api/queries";
import { Empty, ErrorPanel, Loading, Tag } from "./ui";
import { useToast } from "./Toast";
import { pct } from "../lib/format";

export function FillPanel() {
  const toast = useToast();
  const { data, isLoading, error, refetch } = useUnfilled();
  const recordFill = useRecordFill();

  const [signalId, setSignalId] = useState<number | "">("");
  const [shares, setShares] = useState("");
  const [price, setPrice] = useState("");
  const [fee, setFee] = useState("");

  const selected = useMemo(
    () => data?.items.find((item) => item.id === signalId) ?? null,
    [data, signalId],
  );

  const estimate = useMemo(() => {
    if (!selected || !selected.close_price || !price) return null;
    const fill = Number(price);
    if (!Number.isFinite(fill) || fill <= 0) return null;
    const sign = selected.action === "BUY" ? 1 : -1;
    return ((fill - selected.close_price) / selected.close_price) * sign;
  }, [selected, price]);

  const submit = () => {
    if (!selected) {
      toast("error", "先选择一条待回填信号");
      return;
    }
    const fillShares = Number(shares);
    const fillPrice = Number(price);
    const fillFee = Number(fee || 0);
    if (!Number.isInteger(fillShares) || fillShares <= 0) {
      toast("error", "成交份数必须为正整数");
      return;
    }
    if (!Number.isFinite(fillPrice) || fillPrice <= 0) {
      toast("error", "成交价必须为正数");
      return;
    }
    if (!Number.isFinite(fillFee) || fillFee < 0) {
      toast("error", "手续费不能为负");
      return;
    }

    recordFill.mutate(
      { signal_id: selected.id, shares: fillShares, price: fillPrice, fee: fillFee },
      {
        onSuccess: (result) => {
          toast("success", `已回填 #${result.signal_id}，真实滑点 ${pct(result.slippage, 4, true)}`);
          setShares("");
          setPrice("");
          setFee("");
          setSignalId("");
        },
        onError: (err) => toast("error", err instanceof Error ? err.message : "回填失败"),
      },
    );
  };

  if (isLoading) return <Loading text="正在读取记账…" />;
  if (error) return <ErrorPanel error={error} onRetry={() => void refetch()} />;

  const items = data?.items ?? [];

  return (
    <div className="card">
      <div className="card-head">
        <h3>成交回填</h3>
        <span className="muted">
          待回填 {items.length} 条
          {data?.avg_slippage != null ? ` · 历史平均滑点 ${pct(data.avg_slippage, 4, true)}` : ""}
        </span>
      </div>

      {items.length === 0 ? (
        <Empty>
          <b>所有买入/卖出信号都已回填。</b>
          <br />
          生成新信号并执行后，回到这里填写实际成交价即可计算真实滑点。
        </Empty>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table compact">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>日期</th>
                  <th>动作</th>
                  <th>标的</th>
                  <th className="num">信号日收盘</th>
                  <th className="num">目标权重</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.slice(0, 12).map((item) => (
                  <tr key={item.id}>
                    <td className="mono">#{item.id}</td>
                    <td className="mono">{item.trade_date}</td>
                    <td>
                      <Tag action={item.action} />
                    </td>
                    <td>
                      {item.name} <span className="muted">{item.code}</span>
                    </td>
                    <td className="num mono">{item.close_price?.toFixed(3) ?? "—"}</td>
                    <td className="num">{pct(item.target_weight, 1)}</td>
                    <td className="num">
                      <button
                        className="btn btn-sm"
                        onClick={() => {
                          setSignalId(item.id);
                          setPrice(item.close_price ? String(item.close_price) : "");
                        }}
                      >
                        回填
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="form-grid" style={{ marginTop: 14 }}>
            <div className="field">
              <label>信号</label>
              <select
                className="select"
                value={signalId}
                onChange={(e) => setSignalId(e.target.value === "" ? "" : Number(e.target.value))}
              >
                <option value="">选择待回填信号</option>
                {items.map((item) => (
                  <option key={item.id} value={item.id}>
                    #{item.id} {item.trade_date} {item.action_label} {item.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>成交份数</label>
              <input
                className="input"
                inputMode="numeric"
                placeholder="如 2500"
                value={shares}
                onChange={(e) => setShares(e.target.value)}
              />
            </div>
            <div className="field">
              <label>成交价</label>
              <input
                className="input"
                inputMode="decimal"
                placeholder="如 9.813"
                value={price}
                onChange={(e) => setPrice(e.target.value)}
              />
            </div>
            <div className="field">
              <label>实际手续费</label>
              <input
                className="input"
                inputMode="decimal"
                placeholder="如 5.00"
                value={fee}
                onChange={(e) => setFee(e.target.value)}
              />
            </div>
          </div>

          <div className="form-actions">
            {selected && (
              <span className="hint">
                方向 {selected.action_label} · 信号日收盘 {selected.close_price?.toFixed(3) ?? "—"}
                {estimate != null && ` · 预估滑点 ${pct(estimate, 4, true)}`}
              </span>
            )}
            <button className="btn btn-primary" onClick={submit} disabled={recordFill.isPending}>
              {recordFill.isPending ? "提交中…" : "提交回填"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
