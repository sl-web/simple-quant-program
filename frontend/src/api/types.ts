export type Side = "BUY" | "SELL" | "HOLD" | "WATCH";
export type SignalState = "waiting" | "done";

export interface StrategyParams {
  name: string;
  momentum_window: number;
  top_n: number;
  weights: number[];
  max_risk_weight: number;
  min_momentum: number;
  weight_threshold: number;
  defensive_code: string;
  rebalance_rule: string;
}

export interface CostParams {
  commission_rate: number;
  commission_min: number;
  stamp_duty: number;
  slippage: number;
}

export interface Kpis {
  annual_return: number;
  max_drawdown: number;
  sharpe: number;
  calmar: number;
  volatility: number;
  win_rate: number;
  excess_return: number;
  annual_turnover: number;
  total_return: number;
  benchmark_annual: number;
  risk_weight: number;
}

export interface EquitySeries {
  dates: string[];
  strategy: number[];
  benchmark: number[];
}

export interface Order {
  code: string;
  name: string;
  side: Side;
  side_label: string;
  shares: number;
  ref_price: number | null;
  est_amount: number | null;
  est_fee: number | null;
  note: string;
  reason?: string;
}

export interface Target {
  code: string;
  name: string;
  target_weight: number;
  prev_weight: number;
  action: Side;
  action_label: string;
  reason: string;
}

export interface HistoryItem {
  date: string;
  side: Side;
  side_label: string;
  code: string;
  name: string;
  shares: number;
  slippage: number;
}

export interface Status {
  label: string;
  state: SignalState;
  pending: number;
}

export interface Overview {
  generated_at: string;
  data_asof: string;
  source: string;
  is_demo: boolean;
  stale: boolean;
  strategy: StrategyParams;
  cost: CostParams;
  kpis: Kpis;
  equity: EquitySeries;
  orders: Order[];
  targets: Target[];
  history: HistoryItem[];
  status: Status;
  positions: { cash: number; total_mv: number; position_ratio: number };
  counts: { rebalances: number; fills: number; total_fee: number };
}

export interface SignalPayload {
  date: string;
  nav: number;
  total_fee: number;
  top_n: number;
  defensive_code: string;
  targets: Target[];
  orders: Order[];
  signal_ids: number[];
  target_total: number;
  risk_weight: number;
  min_commission_count: number;
  status: Status;
}

export interface PositionRow {
  code: string;
  name: string;
  shares: number;
  cost_price: number;
  price: number | null;
  market_value: number;
  cost_amount: number;
  pnl: number;
  pnl_pct: number;
  weight: number;
}

export interface PositionsPayload {
  data_asof: string;
  cash: number;
  summary: {
    total_mv: number;
    total_cost: number;
    total_pnl: number;
    pnl_pct: number;
    position_ratio: number;
    total_assets: number;
  };
  rows: PositionRow[];
  available_codes: { code: string; name: string }[];
}

export interface BacktestParams {
  initial_cash: number;
  start: string;
  end: string;
  benchmark: string;
  strategy: StrategyParams;
  cost: CostParams;
}

export interface BacktestCounts {
  rebalances: number;
  fills: number;
  total_fee: number;
}

export interface Plan {
  date: string;
  orders: Order[];
}

export interface BacktestPayload {
  params: BacktestParams;
  metrics: Kpis;
  equity: EquitySeries;
  drawdown: { dates: string[]; values: number[] };
  counts: BacktestCounts;
  plans: Plan[];
}

export interface UnfilledItem {
  id: number;
  trade_date: string;
  code: string;
  name: string;
  action: Side;
  action_label: string;
  target_weight: number;
  close_price: number | null;
  prev_weight: number;
}

export interface UnfilledPayload {
  items: UnfilledItem[];
  avg_slippage: number | null;
}

export interface LedgerSignal {
  id: number;
  trade_date: string;
  code: string;
  name: string;
  target_weight: number;
  prev_weight: number;
  action: Side;
  action_label: string;
  reason: string;
  close_price: number | null;
  created_at: string;
}

export interface LedgerSignals {
  items: LedgerSignal[];
  avg_slippage: number | null;
}

export interface Health {
  ok: boolean;
  source: string;
  data_asof: string | null;
  stale: boolean;
  codes: number;
  rows: number;
}

export interface FetchResult {
  source: string;
  items: {
    code: string;
    name: string;
    rows: number;
    start?: string | null;
    end?: string | null;
    ok: boolean;
    error?: string;
  }[];
}

export interface FillResult {
  slippage: number | null;
  signal_id: number;
}

export interface BacktestQuery {
  momentum_window?: number;
  top_n?: number;
  max_risk_weight?: number;
  commission_rate?: number;
  commission_min?: number;
  slippage?: number;
  start?: string;
  end?: string;
}

// ---------------------------------------------------------------- 执行层

export type ExecStatus =
  | "PENDING_CONFIRM"
  | "SUBMITTED"
  | "PARTIAL"
  | "FILLED"
  | "CANCELLED"
  | "REJECTED"
  | "UNKNOWN"
  | "EXPIRED";

export interface GuardCheck {
  key: string;
  label: string;
  ok: boolean;
  blocking: boolean;
  detail: string;
}

export interface ExecOrderDraft {
  code: string;
  name: string;
  side: Side;
  side_label: string;
  shares: number;
  limit_price: number;
  est_amount: number;
  est_fee: number;
  signal_id: number;
  reason: string;
  note: string;
  split_index: number;
}

export interface ExecutionTotals {
  amount: number;
  fee: number;
  buy_amount: number;
  sell_amount: number;
  cash_before: number;
  cash_after: number;
  count: number;
}

export interface ExecState {
  mode: "paper" | "sim" | "live";
  broker: string;
  is_live: boolean;
  allow_live: boolean;
  connected: boolean;
  error: string;
  kill: boolean;
  kill_reason: string;
  max_order_amount: number;
  max_daily_amount: number;
  large_order_threshold: number;
  sessions: string[];
}

export interface ExecutionPreview {
  preview_id: string;
  confirm_token: string;
  expires_at: string;
  trade_date: string;
  batch_id: number;
  mode: string;
  broker: string;
  is_live: boolean;
  account: { cash: number; positions: Record<string, number> };
  orders: ExecOrderDraft[];
  checks: GuardCheck[];
  rejected: { code: string; side: string; reason: string }[];
  totals: ExecutionTotals;
  requires_confirm: boolean;
  can_submit: boolean;
  blocking: { key: string; detail: string }[];
  status: ExecState;
}

export interface ExecOrder {
  id: number;
  intent_id: string;
  batch_id: number;
  signal_id: number;
  trade_date: string;
  code: string;
  name: string;
  side: Side;
  side_label: string;
  shares: number;
  order_type: string | null;
  limit_price: number | null;
  est_amount: number;
  status: ExecStatus;
  status_label: string;
  broker: string;
  broker_order_id: string | null;
  filled_shares: number;
  avg_price: number | null;
  fee: number | null;
  reject_code: string | null;
  reject_reason: string | null;
  created_at: string | null;
  submitted_at: string | null;
  last_sync_at: string | null;
}

export interface ExecOrders {
  items: ExecOrder[];
}

export interface ExecConfirmResult {
  batch_id: number;
  trade_date: string;
  submitted: ExecOrder[];
  rejected: { code: string; side: string; reason: string }[];
  totals: ExecutionTotals;
  requires_confirm: boolean;
}

export interface ReconcileResult {
  diffs: { kind: string; code?: string; local: number; remote: number; diff: number }[];
  applied: boolean;
  checked_codes: number;
  local_cash: number;
  remote_cash: number;
}
