import type { ReactNode } from "react";
import type { Side } from "../api/types";
import type { Tone } from "../lib/format";

export function Card({
  title,
  extra,
  children,
  className = "",
}: {
  title?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`card ${className}`}>
      {(title || extra) && (
        <div className="card-head">
          <h3>{title}</h3>
          {extra}
        </div>
      )}
      {children}
    </div>
  );
}

export function KpiCard({
  label,
  value,
  note,
  tone = "flat",
}: {
  label: string;
  value: ReactNode;
  note: string;
  tone?: Tone;
}) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className={`kpi-value ${tone}`}>{value}</div>
      <div className="kpi-note">{note}</div>
    </div>
  );
}

export function MetricCard({
  label,
  value,
  note,
  tone = "flat",
  delta,
}: {
  label: string;
  value: ReactNode;
  note: string;
  tone?: Tone;
  delta?: { text: string; tone: Tone };
}) {
  return (
    <div className="metric">
      <div className="metric-label">{label}</div>
      <div className={`metric-value ${tone}`}>
        {value}
        {delta && <span className={`delta ${delta.tone}`}>{delta.text}</span>}
      </div>
      <div className="metric-note">{note}</div>
    </div>
  );
}

const ACTION_CLASS: Record<Side, string> = {
  BUY: "badge-buy",
  SELL: "badge-sell",
  HOLD: "badge-hold",
  WATCH: "badge-watch",
};

const ACTION_TEXT: Record<Side, string> = {
  BUY: "买入",
  SELL: "卖出",
  HOLD: "持有",
  WATCH: "观望",
};

export function Tag({ action }: { action: Side }) {
  return <span className={`tag ${ACTION_CLASS[action] ?? "badge-hold"}`}>{ACTION_TEXT[action] ?? action}</span>;
}

export function WeightBar({ value, muted = false }: { value: number; muted?: boolean }) {
  const width = Math.max(0, Math.min(value, 1)) * 100;
  return (
    <div className="wbar">
      <span className="wbar-track">
        <i className={`wbar-fill ${muted ? "muted" : ""}`} style={{ width: `${width}%` }} />
      </span>
      <span className="wbar-num">{(value * 100).toFixed(1)}%</span>
    </div>
  );
}

export function Chip({ children }: { children: ReactNode }) {
  return <span className="chip">{children}</span>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Loading({ text = "加载中…" }: { text?: string }) {
  return (
    <div className="loading-block">
      <span className="spinner" />
      <span>{text}</span>
    </div>
  );
}

export function ErrorPanel({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="error-panel">
      <span>{message}</span>
      {onRetry && (
        <button className="btn btn-sm" onClick={onRetry}>
          重试
        </button>
      )}
    </div>
  );
}
