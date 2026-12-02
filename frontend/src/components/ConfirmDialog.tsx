import { useEffect, useState } from "react";
import type { ExecutionPreview } from "../api/types";
import { money, pct } from "../lib/format";
import { Tag } from "./ui";

interface Props {
  preview: ExecutionPreview | null;
  open: boolean;
  pending: boolean;
  onClose: () => void;
  onConfirm: (ackAmount?: number) => void;
}

const MODE_LABEL: Record<string, { text: string; cls: string }> = {
  paper: { text: "纸面撮合 · 不触达券商", cls: "mode-paper" },
  sim: { text: "券商仿真 · 不成交真实资金", cls: "mode-sim" },
  live: { text: "实盘 · 会真实下单", cls: "mode-live" },
};

export function ConfirmDialog({ preview, open, pending, onClose, onConfirm }: Props) {
  const [ack, setAck] = useState("");

  useEffect(() => {
    if (open) setAck("");
  }, [open, preview?.confirm_token]);

  if (!open || !preview) return null;

  const mode = MODE_LABEL[preview.mode] ?? MODE_LABEL.paper;
  const amount = preview.totals.amount;
  const ackValue = Number(ack);
  const ackOk = !preview.requires_confirm || Math.abs(ackValue - amount) <= 1;

  return (
    <div className="modal-overlay" role="dialog" aria-modal="true">
      <div className="modal">
        <div className={`mode-banner ${mode.cls}`}>{mode.text}</div>

        <div className="modal-head">
          <h3>确认执行 · {preview.trade_date}</h3>
          <span className="muted">预览 {preview.preview_id} · 10 分钟内有效</span>
        </div>

        <div className="modal-body">
          <div className="table-wrap">
            <table className="table compact">
              <thead>
                <tr>
                  <th>方向</th>
                  <th>标的</th>
                  <th className="num">份数</th>
                  <th className="num">限价</th>
                  <th className="num">金额</th>
                  <th className="num">费用</th>
                </tr>
              </thead>
              <tbody>
                {preview.orders.map((order, index) => (
                  <tr key={`${order.code}-${order.side}-${order.split_index}-${index}`}>
                    <td>
                      <Tag action={order.side} />
                    </td>
                    <td>
                      {order.name} <span className="muted">{order.code}</span>
                      {order.split_index > 0 && <span className="muted"> · 拆单</span>}
                    </td>
                    <td className="num mono">{order.shares.toLocaleString()}</td>
                    <td className="num mono">{order.limit_price.toFixed(3)}</td>
                    <td className="num mono">{money(order.est_amount)}</td>
                    <td className="num mono">{money(order.est_fee, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="guard-list">
            {preview.checks.map((check) => (
              <div key={check.key} className={`guard-item ${check.ok ? "ok" : check.blocking ? "bad" : "warn"}`}>
                <span className="guard-flag">{check.ok ? "✓" : check.blocking ? "✕" : "!"}</span>
                <span className="guard-label">{check.label}</span>
                <span className="guard-detail">{check.detail}</span>
              </div>
            ))}
          </div>

          {preview.rejected.length > 0 && (
            <div className="reject-list">
              <b>以下 {preview.rejected.length} 笔不会提交：</b>
              {preview.rejected.map((item, index) => (
                <div key={`${item.code}-${index}`}>
                  {item.code} {item.side === "BUY" ? "买入" : "卖出"} — {item.reason}
                </div>
              ))}
            </div>
          )}

          <div className="modal-totals">
            <div>
              <span>本批金额</span>
              <b>{money(preview.totals.amount, 2)}</b>
            </div>
            <div>
              <span>预估费用</span>
              <b>{money(preview.totals.fee, 2)}</b>
            </div>
            <div>
              <span>执行前现金</span>
              <b>{money(preview.totals.cash_before, 2)}</b>
            </div>
            <div>
              <span>执行后现金</span>
              <b className={preview.totals.cash_after < 0 ? "down" : ""}>
                {money(preview.totals.cash_after, 2)}
              </b>
            </div>
          </div>

          {preview.requires_confirm && (
            <div className="ack-row">
              <label>
                本批含大额订单（≥ {money(preview.status.large_order_threshold)}），
                请手动输入合计金额以确认：
              </label>
              <input
                className="input"
                inputMode="decimal"
                placeholder={`输入 ${amount.toFixed(2)}`}
                value={ack}
                onChange={(event) => setAck(event.target.value)}
              />
              <span className="hint">用于防止误点；后端会再次核对。</span>
            </div>
          )}

          {!preview.can_submit && (
            <div className="error-panel" style={{ marginTop: 12 }}>
              当前不可提交：
              {preview.blocking.map((item) => item.detail).join("；") || "没有可执行订单"}
            </div>
          )}
        </div>

        <div className="modal-foot">
          <span className="hint">
            共 {preview.totals.count} 笔 · {pct(preview.totals.amount / Math.max(preview.totals.cash_before, 1), 1)} 仓位
          </span>
          <div className="top-actions">
            <button className="btn" onClick={onClose} disabled={pending}>
              取消
            </button>
            <button
              className="btn btn-primary"
              disabled={pending || !preview.can_submit || !ackOk}
              onClick={() => onConfirm(preview.requires_confirm ? Number(ack) : undefined)}
            >
              {pending ? "提交中…" : "确认提交"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
