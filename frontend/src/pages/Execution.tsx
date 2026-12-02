import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  useExecCancel,
  useExecConfirm,
  useExecKill,
  useExecOrders,
  useExecPreview,
  useExecReconcile,
  useExecState,
  useExecSync,
} from "../api/queries";
import type { ExecOrder, ExecutionPreview, ReconcileResult } from "../api/types";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Card, Chip, Empty, ErrorPanel, Loading, Tag } from "../components/ui";
import { useToast } from "../components/Toast";
import { money, pct } from "../lib/format";

const TERMINAL = new Set(["FILLED", "CANCELLED", "REJECTED", "EXPIRED"]);
const ACTIVE = new Set(["SUBMITTED", "PARTIAL", "UNKNOWN"]);

const MODE_BANNER: Record<string, string> = {
  paper: "纸面撮合模式 · 不会触达任何券商，成交只记在本地账本",
  sim: "券商仿真模式 · 接口真实，但不成交真实资金",
  live: "实盘模式 · 会真实下单，请确认风控参数",
};

function statusClass(status: string): string {
  return `status-chip st-${status.toLowerCase()}`;
}

export function ExecutionPage() {
  const toast = useToast();
  const [params] = useSearchParams();
  const autoRan = useRef(false);

  const { data: state, isLoading: stateLoading, error: stateError, refetch: refetchState } = useExecState();
  const { data: orders, isLoading: ordersLoading, refetch: refetchOrders } = useExecOrders();
  const previewMutation = useExecPreview();
  const confirmMutation = useExecConfirm();
  const killMutation = useExecKill();
  const syncMutation = useExecSync();
  const cancelMutation = useExecCancel();
  const reconcileMutation = useExecReconcile();

  const [preview, setPreview] = useState<ExecutionPreview | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [reconcile, setReconcile] = useState<ReconcileResult | null>(null);

  const runPreview = () => {
    previewMutation.mutate(undefined, {
      onSuccess: (data) => {
        setPreview(data);
        setDialogOpen(true);
        if (!data.can_submit) {
          toast("info", data.orders.length === 0 ? "当前没有需要执行的调仓" : "存在阻断项，已无法提交");
        }
      },
      onError: (error) =>
        toast("error", error instanceof Error ? error.message : "预览失败"),
    });
  };

  useEffect(() => {
    if (params.get("auto") !== "1" || autoRan.current) return;
    autoRan.current = true;
    runPreview();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);

  const onConfirm = (ack?: number) => {
    if (!preview) return;
    confirmMutation.mutate(
      { confirm_token: preview.confirm_token, ack_amount: ack },
      {
        onSuccess: (result) => {
          const filled = result.submitted.filter((item) => item.status === "FILLED").length;
          toast(
            "success",
            `已提交 ${result.submitted.length} 笔，成交 ${filled} 笔` +
              (result.rejected.length ? `，${result.rejected.length} 笔被拒` : ""),
          );
          setDialogOpen(false);
          setPreview(null);
          void refetchOrders();
          void refetchState();
        },
        onError: (error) =>
          toast("error", error instanceof Error ? error.message : "提交失败"),
      },
    );
  };

  const toggleKill = () => {
    const on = !state?.kill;
    killMutation.mutate(
      { on, reason: on ? "Web 手动停止" : "" },
      {
        onSuccess: () => toast(on ? "error" : "success", on ? "已停止所有下单" : "已解除停止"),
        onError: (error) => toast("error", error instanceof Error ? error.message : "操作失败"),
      },
    );
  };

  const onSync = (order: ExecOrder) => {
    syncMutation.mutate(order.id, {
      onSuccess: (result) => {
        const latest = result.items[0];
        if (latest) toast("success", `#${latest.id} 已更新为「${latest.status_label}」`);
      },
      onError: (error) => toast("error", error instanceof Error ? error.message : "同步失败"),
    });
  };

  const onCancel = (order: ExecOrder) => {
    cancelMutation.mutate(order.id, {
      onSuccess: () => toast("success", `#${order.id} 已撤单`),
      onError: (error) => toast("error", error instanceof Error ? error.message : "撤单失败"),
    });
  };

  const onReconcile = () => {
    reconcileMutation.mutate(undefined, {
      onSuccess: (result) => {
        setReconcile(result);
        toast(
          result.diffs.length === 0 ? "success" : "info",
          result.diffs.length === 0
            ? `对账一致（${result.checked_codes} 个标的）`
            : `发现 ${result.diffs.length} 处差异`,
        );
      },
      onError: (error) => toast("error", error instanceof Error ? error.message : "对账失败"),
    });
  };

  if (stateLoading && !state) return <Loading text="正在读取执行层状态…" />;
  if (stateError) return <ErrorPanel error={stateError} onRetry={() => void refetchState()} />;

  const items = orders?.items ?? [];
  const activeCount = items.filter((item) => ACTIVE.has(item.status)).length;

  return (
    <>
      <div className="section-head">
        <div>
          <h2>执行</h2>
          <p className="sub">预览 → 人工确认 → 提交 · 所有提交都经过硬风控</p>
        </div>
        <div className="top-actions">
          <button className="btn btn-sm" onClick={onReconcile} disabled={reconcileMutation.isPending}>
            {reconcileMutation.isPending ? "对账中…" : "对账"}
          </button>
          <button
            className={`btn btn-sm ${state?.kill ? "" : "btn-danger"}`}
            onClick={toggleKill}
            disabled={killMutation.isPending}
          >
            {state?.kill ? "解除停止" : "紧急停止"}
          </button>
          <button
            className="btn btn-sm btn-primary"
            onClick={runPreview}
            disabled={previewMutation.isPending || state?.kill}
          >
            {previewMutation.isPending ? "生成中…" : "生成执行预览"}
          </button>
        </div>
      </div>

      {state && (
        <div className={`mode-banner ${state.mode === "live" ? "mode-live" : state.mode === "sim" ? "mode-sim" : "mode-paper"}`}>
          {MODE_BANNER[state.mode] ?? MODE_BANNER.paper}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi">
          <div className="kpi-label">执行模式</div>
          <div className="kpi-value" style={{ fontSize: 20 }}>
            {state?.mode ?? "—"} / {state?.broker ?? "—"}
          </div>
          <div className="kpi-note">{state?.connected ? "通道连接正常" : `通道不可用：${state?.error ?? ""}`}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Kill switch</div>
          <div className={`kpi-value ${state?.kill ? "down" : "flat"}`} style={{ fontSize: 20 }}>
            {state?.kill ? "已停止" : "正常"}
          </div>
          <div className="kpi-note">{state?.kill ? state.kill_reason : "所有提交闸门正常"}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">单笔 / 单日上限</div>
          <div className="kpi-value" style={{ fontSize: 18 }}>
            {money(state?.max_order_amount)} / {money(state?.max_daily_amount)}
          </div>
          <div className="kpi-note">超过单笔上限会自动按整手拆单</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">进行中委托</div>
          <div className="kpi-value" style={{ fontSize: 20 }}>
            {activeCount}
          </div>
          <div className="kpi-note">已报 / 部分成交 / 结果未知</div>
        </div>
      </div>

      {state?.kill && (
        <div className="error-panel" style={{ marginBottom: 14 }}>
          Kill switch 已启用：{state.kill_reason}。所有提交会被阻断，解除后才能继续。
        </div>
      )}

      {reconcile && (
        <Card
          title="对账结果"
          extra={
            <span className="muted">
              本地 ¥{reconcile.local_cash.toLocaleString()} vs 券商 ¥{reconcile.remote_cash.toLocaleString()}
            </span>
          }
        >
          {reconcile.diffs.length === 0 ? (
            <Empty>一致：{reconcile.checked_codes} 个标的与现金均无差异。</Empty>
          ) : (
            <div className="table-wrap">
              <table className="table compact">
                <thead>
                  <tr>
                    <th>类型</th>
                    <th>标的</th>
                    <th className="num">本地</th>
                    <th className="num">券商</th>
                    <th className="num">差异</th>
                  </tr>
                </thead>
                <tbody>
                  {reconcile.diffs.map((diff, index) => (
                    <tr key={`${diff.kind}-${diff.code ?? "cash"}-${index}`}>
                      <td>{diff.kind === "cash" ? "现金" : "持仓"}</td>
                      <td className="mono">{diff.code ?? "—"}</td>
                      <td className="num mono">{diff.local.toLocaleString()}</td>
                      <td className="num mono">{diff.remote.toLocaleString()}</td>
                      <td className="num mono">{diff.diff.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <Card
        title="委托列表"
        extra={
          <Chip>
            共 <b>{items.length}</b> 笔
            {activeCount > 0 ? " · 自动刷新中" : ""}
          </Chip>
        }
      >
        {ordersLoading && items.length === 0 ? (
          <Loading text="正在读取委托…" />
        ) : items.length === 0 ? (
          <Empty>
            <b>还没有提交过订单。</b>
            <br />
            点击右上角「生成执行预览」，检查订单与风控结果后确认提交。
          </Empty>
        ) : (
          <div className="table-wrap">
            <table className="table compact">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>日期</th>
                  <th>方向</th>
                  <th>标的</th>
                  <th className="num">委托</th>
                  <th className="num">成交</th>
                  <th>状态</th>
                  <th>拒绝原因</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((order) => (
                  <tr key={order.id}>
                    <td className="mono">#{order.id}</td>
                    <td className="mono">{order.trade_date}</td>
                    <td>
                      <Tag action={order.side} />
                    </td>
                    <td>
                      {order.name} <span className="muted">{order.code}</span>
                    </td>
                    <td className="num mono">{order.shares.toLocaleString()}</td>
                    <td className="num mono">
                      {order.filled_shares.toLocaleString()}
                      {order.shares > 0 && (
                        <span className="muted">
                          {" "}
                          ({pct(order.filled_shares / order.shares, 0)})
                        </span>
                      )}
                    </td>
                    <td>
                      <span className={statusClass(order.status)}>{order.status_label}</span>
                    </td>
                    <td className="note">{order.reject_reason || "—"}</td>
                    <td className="num">
                      {!TERMINAL.has(order.status) && (
                        <div className="top-actions" style={{ gap: 6 }}>
                          <button
                            className="btn btn-sm"
                            onClick={() => onSync(order)}
                            disabled={syncMutation.isPending}
                          >
                            同步
                          </button>
                          <button
                            className="btn btn-sm btn-danger"
                            onClick={() => onCancel(order)}
                            disabled={cancelMutation.isPending}
                          >
                            撤单
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="table-foot">
          <span>状态来自券商回报；超时订单只会标记「结果未知」，绝不会自动重发。</span>
          <span>成交后持仓与 trade 表会自动落账。</span>
        </div>
      </Card>

      <ConfirmDialog
        preview={preview}
        open={dialogOpen}
        pending={confirmMutation.isPending}
        onClose={() => {
          setDialogOpen(false);
          setPreview(null);
        }}
        onConfirm={onConfirm}
      />
    </>
  );
}
