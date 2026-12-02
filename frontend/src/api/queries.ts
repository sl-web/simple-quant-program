import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put, qs } from "./client";
import type {
  BacktestPayload,
  BacktestQuery,
  ExecConfirmResult,
  ExecOrder,
  ExecOrders,
  ExecState,
  ExecutionPreview,
  FillResult,
  FetchResult,
  Health,
  LedgerSignals,
  Overview,
  PositionsPayload,
  ReconcileResult,
  SignalPayload,
  UnfilledPayload,
} from "./types";

export const keys = {
  overview: ["overview"] as const,
  signal: (date?: string) => ["signal", date ?? "latest"] as const,
  positions: ["positions"] as const,
  backtest: (params: BacktestQuery) => ["backtest", params] as const,
  unfilled: ["unfilled"] as const,
  ledger: ["ledger"] as const,
  health: ["health"] as const,
};

export function useHealth() {
  return useQuery({
    queryKey: keys.health,
    queryFn: () => get<Health>("/api/health"),
  });
}

export function useOverview() {
  return useQuery({
    queryKey: keys.overview,
    queryFn: () => get<Overview>("/api/overview"),
  });
}

export function useSignal(date?: string) {
  return useQuery({
    queryKey: keys.signal(date),
    queryFn: () => get<SignalPayload>(`/api/signal${qs({ date })}`),
  });
}

export function usePositions() {
  return useQuery({
    queryKey: keys.positions,
    queryFn: () => get<PositionsPayload>("/api/positions"),
  });
}

export function useUnfilled() {
  return useQuery({
    queryKey: keys.unfilled,
    queryFn: () => get<UnfilledPayload>("/api/ledger/unfilled"),
  });
}

export function useLedger() {
  return useQuery({
    queryKey: keys.ledger,
    queryFn: () => get<LedgerSignals>("/api/ledger/signals?limit=30"),
  });
}

export function useBacktest(params: BacktestQuery) {
  return useQuery({
    queryKey: keys.backtest(params),
    queryFn: () => get<BacktestPayload>(`/api/backtest${qs(params as Record<string, string | number>)}`),
    staleTime: 60_000,
  });
}

export function useGenerateSignal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<SignalPayload>("/api/signal/generate"),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["signal"] });
      void qc.invalidateQueries({ queryKey: keys.overview });
      void qc.invalidateQueries({ queryKey: keys.unfilled });
      void qc.invalidateQueries({ queryKey: keys.ledger });
    },
  });
}

export function useSavePositions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { cash: number; positions: { code: string; shares: number; cost_price: number }[] }) =>
      put<PositionsPayload>("/api/positions", body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.positions });
      void qc.invalidateQueries({ queryKey: keys.overview });
      void qc.invalidateQueries({ queryKey: ["signal"] });
    },
  });
}

export function useRecordFill() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      signal_id: number;
      shares: number;
      price: number;
      fee: number;
      filled_at?: string;
    }) => post<FillResult>("/api/ledger/fills", body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.unfilled });
      void qc.invalidateQueries({ queryKey: keys.ledger });
      void qc.invalidateQueries({ queryKey: keys.overview });
    },
  });
}

export function useFetchData() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<FetchResult>("/api/data/fetch"),
    onSuccess: () => {
      void qc.invalidateQueries();
    },
  });
}

// ---------------------------------------------------------------- 执行层

export const execKeys = {
  state: ["exec", "state"] as const,
  orders: (date?: string, status?: string) =>
    ["exec", "orders", date ?? "all", status ?? "all"] as const,
};

const ACTIVE_STATUS = new Set(["SUBMITTED", "PARTIAL", "UNKNOWN"]);

export function useExecState() {
  return useQuery({
    queryKey: execKeys.state,
    queryFn: () => get<ExecState>("/api/execution/state"),
    refetchInterval: 15_000,
  });
}

export function useExecOrders(date?: string, status?: string) {
  return useQuery({
    queryKey: execKeys.orders(date, status),
    queryFn: () => get<ExecOrders>(`/api/execution/orders${qs({ trade_date: date, status })}`),
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => ACTIVE_STATUS.has(item.status)) ? 3000 : false,
  });
}

function useExecutionInvalidate() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["exec"] });
    void qc.invalidateQueries({ queryKey: keys.overview });
    void qc.invalidateQueries({ queryKey: keys.positions });
    void qc.invalidateQueries({ queryKey: keys.unfilled });
    void qc.invalidateQueries({ queryKey: keys.ledger });
    void qc.invalidateQueries({ queryKey: ["signal"] });
  };
}

export function useExecPreview() {
  return useMutation({
    mutationFn: (date?: string) => post<ExecutionPreview>("/api/execution/preview", { date }),
  });
}

export function useExecConfirm() {
  const invalidate = useExecutionInvalidate();
  return useMutation({
    mutationFn: (body: { confirm_token: string; ack_amount?: number }) =>
      post<ExecConfirmResult>("/api/execution/confirm", body),
    onSuccess: invalidate,
  });
}

export function useExecKill() {
  const invalidate = useExecutionInvalidate();
  return useMutation({
    mutationFn: (body: { on: boolean; reason?: string }) =>
      post<ExecState>("/api/execution/kill", body),
    onSuccess: invalidate,
  });
}

export function useExecSync() {
  const invalidate = useExecutionInvalidate();
  return useMutation({
    mutationFn: (orderId: number) =>
      post<{ items: ExecOrder[] }>(`/api/execution/orders/${orderId}/sync`),
    onSuccess: invalidate,
  });
}

export function useExecCancel() {
  const invalidate = useExecutionInvalidate();
  return useMutation({
    mutationFn: (orderId: number) =>
      post<ExecOrder>(`/api/execution/orders/${orderId}/cancel`),
    onSuccess: invalidate,
  });
}

export function useExecReconcile() {
  return useMutation({
    mutationFn: () => post<ReconcileResult>("/api/execution/reconcile"),
  });
}
