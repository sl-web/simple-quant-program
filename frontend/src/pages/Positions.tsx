import { useEffect, useMemo, useState } from "react";
import { usePositions, useSavePositions } from "../api/queries";
import { Card, Chip, Empty, ErrorPanel, KpiCard, Loading } from "../components/ui";
import { useToast } from "../components/Toast";
import { money, pct, toneOf } from "../lib/format";

interface EditRow {
  code: string;
  shares: string;
  cost_price: string;
}

export function PositionsPage() {
  const toast = useToast();
  const { data, isLoading, error, refetch } = usePositions();
  const save = useSavePositions();

  const [editing, setEditing] = useState(false);
  const [cash, setCash] = useState("0");
  const [rows, setRows] = useState<EditRow[]>([]);

  useEffect(() => {
    if (!data || editing) return;
    setCash(String(data.cash));
    setRows(
      data.rows.map((row) => ({
        code: row.code,
        shares: String(row.shares),
        cost_price: String(row.cost_price),
      })),
    );
  }, [data, editing]);

  const available = data?.available_codes ?? [];
  const usedCodes = useMemo(() => new Set(rows.map((r) => r.code)), [rows]);
  const addable = available.filter((item) => !usedCodes.has(item.code));

  const startEdit = () => {
    if (!data) return;
    setCash(String(data.cash));
    setRows(
      data.rows.map((row) => ({
        code: row.code,
        shares: String(row.shares),
        cost_price: String(row.cost_price),
      })),
    );
    setEditing(true);
  };

  const addRow = () => {
    if (addable.length === 0) {
      toast("info", "标的池里的标的都已添加");
      return;
    }
    setRows((prev) => [...prev, { code: addable[0].code, shares: "", cost_price: "" }]);
  };

  const removeRow = (index: number) => {
    setRows((prev) => prev.filter((_, i) => i !== index));
  };

  const onSave = () => {
    const cashValue = Number(cash);
    if (!Number.isFinite(cashValue) || cashValue < 0) {
      toast("error", "现金必须为非负数");
      return;
    }
    const positions = [];
    for (const row of rows) {
      const shares = Number(row.shares);
      const cost = Number(row.cost_price);
      if (!Number.isInteger(shares) || shares <= 0) {
        toast("error", `${row.code} 的份额必须为正整数`);
        return;
      }
      if (!Number.isFinite(cost) || cost <= 0) {
        toast("error", `${row.code} 的成本价必须为正数`);
        return;
      }
      positions.push({ code: row.code, shares, cost_price: cost });
    }

    save.mutate(
      { cash: cashValue, positions },
      {
        onSuccess: () => {
          setEditing(false);
          toast("success", `持仓已保存（${positions.length} 个标的，现金 ${money(cashValue)}）`);
        },
        onError: (err) => toast("error", err instanceof Error ? err.message : "保存失败"),
      },
    );
  };

  if (isLoading) return <Loading text="正在读取持仓…" />;
  if (error) return <ErrorPanel error={error} onRetry={() => void refetch()} />;
  if (!data) return null;

  const summary = data.summary;

  return (
    <>
      <div className="section-head">
        <div>
          <h2>持仓</h2>
          <p className="sub">调仓前实际快照 · 数据截至 {data.data_asof}（与总览页的「调仓后目标」口径不同）</p>
        </div>
        <div className="top-actions">
          <Chip>
            现金 <b>{money(data.cash)}</b>
          </Chip>
          {editing ? (
            <>
              <button className="btn btn-sm" onClick={() => setEditing(false)} disabled={save.isPending}>
                取消
              </button>
              <button className="btn btn-sm btn-primary" onClick={onSave} disabled={save.isPending}>
                {save.isPending ? "保存中…" : "保存持仓"}
              </button>
            </>
          ) : (
            <button className="btn btn-sm" onClick={startEdit}>
              编辑持仓
            </button>
          )}
        </div>
      </div>

      <div className="kpi-grid">
        <KpiCard label="总市值" value={money(summary.total_mv)} note="Σ 份额 × 最新收盘价" />
        <KpiCard label="总成本" value={money(summary.total_cost)} note="Σ 份额 × 加权成本价" />
        <KpiCard
          label="浮动盈亏"
          value={money(summary.total_pnl)}
          note={`收益率 ${pct(summary.pnl_pct, 2, true)}`}
          tone={toneOf(summary.total_pnl)}
        />
        <KpiCard
          label="仓位"
          value={pct(summary.position_ratio, 1)}
          note={`总市值 / 账户总资产（${money(summary.total_assets)}）`}
        />
      </div>

      <Card
        title={editing ? "编辑持仓" : "持仓明细"}
        extra={<span className="muted">账户真值以券商 App 为准</span>}
      >
        {editing ? (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th className="num">份额</th>
                    <th className="num">成本价</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.length === 0 && (
                    <tr>
                      <td colSpan={4}>
                        <div className="empty">还没有持仓，点击下方「添加标的」开始录入。</div>
                      </td>
                    </tr>
                  )}
                  {rows.map((row, index) => (
                    <tr key={row.code}>
                      <td>
                        <select
                          className="select"
                          value={row.code}
                          onChange={(e) =>
                            setRows((prev) =>
                              prev.map((item, i) => (i === index ? { ...item, code: e.target.value } : item)),
                            )
                          }
                        >
                          {available.map((item) => (
                            <option key={item.code} value={item.code} disabled={usedCodes.has(item.code) && item.code !== row.code}>
                              {item.name} {item.code}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="num">
                        <input
                          className="input"
                          style={{ width: 110, textAlign: "right" }}
                          inputMode="numeric"
                          placeholder="份数"
                          value={row.shares}
                          onChange={(e) =>
                            setRows((prev) =>
                              prev.map((item, i) => (i === index ? { ...item, shares: e.target.value } : item)),
                            )
                          }
                        />
                      </td>
                      <td className="num">
                        <input
                          className="input"
                          style={{ width: 110, textAlign: "right" }}
                          inputMode="decimal"
                          placeholder="成本价"
                          value={row.cost_price}
                          onChange={(e) =>
                            setRows((prev) =>
                              prev.map((item, i) => (i === index ? { ...item, cost_price: e.target.value } : item)),
                            )
                          }
                        />
                      </td>
                      <td className="num">
                        <button className="btn btn-sm btn-danger" onClick={() => removeRow(index)}>
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="form-actions">
              <div className="field" style={{ marginRight: "auto", minWidth: 180 }}>
                <label>可用现金</label>
                <input
                  className="input"
                  inputMode="decimal"
                  value={cash}
                  onChange={(e) => setCash(e.target.value)}
                />
              </div>
              <button className="btn btn-sm" onClick={addRow}>
                添加标的
              </button>
            </div>
          </>
        ) : data.rows.length === 0 ? (
          <Empty>
            <b>当前账户无持仓。</b>
            <br />
            系统按 holdings.yaml 计算权重差；点击右上角「编辑持仓」录入实际持仓后重新生成信号。
            <br />
            首次建仓可直接使用「今日信号」页的调仓清单。
          </Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>代码</th>
                  <th>名称</th>
                  <th className="num">份额</th>
                  <th className="num">成本价</th>
                  <th className="num">现价</th>
                  <th className="num">市值</th>
                  <th className="num">浮动盈亏</th>
                  <th className="num">收益率</th>
                  <th className="num">权重</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((row) => (
                  <tr key={row.code}>
                    <td className="mono">{row.code}</td>
                    <td className="strong">{row.name}</td>
                    <td className="num mono">{row.shares.toLocaleString()}</td>
                    <td className="num mono">{row.cost_price.toFixed(3)}</td>
                    <td className="num mono">{row.price?.toFixed(3) ?? "—"}</td>
                    <td className="num mono">{money(row.market_value)}</td>
                    <td className={`num mono ${toneOf(row.pnl)}`}>{money(row.pnl)}</td>
                    <td className={`num mono ${toneOf(row.pnl_pct)}`}>{pct(row.pnl_pct, 2, true)}</td>
                    <td className="num">{pct(row.weight, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
