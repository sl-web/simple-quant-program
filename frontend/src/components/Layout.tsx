import { NavLink, Outlet } from "react-router-dom";
import { useFetchData, useHealth, useOverview } from "../api/queries";
import { useToast } from "./Toast";

const NAV = [
  { to: "/", icon: "◫", label: "总览" },
  { to: "/signals", icon: "◎", label: "今日信号" },
  { to: "/positions", icon: "▤", label: "持仓" },
  { to: "/backtest", icon: "◔", label: "回测报告" },
  { to: "/execution", icon: "▷", label: "执行" },
];

export function Layout() {
  const toast = useToast();
  const { data: health } = useHealth();
  const { data: overview } = useOverview();
  const fetchData = useFetchData();

  const isDemo = overview?.is_demo ?? health?.source === "mock";
  const stale = health?.stale ?? overview?.stale ?? false;
  const status = overview?.status;

  const onRefresh = () => {
    fetchData.mutate(undefined, {
      onSuccess: (result) => {
        const failed = result.items.filter((item) => !item.ok);
        if (failed.length) {
          toast("error", `${failed.length} 只标的更新失败：${failed[0].code} ${failed[0].error ?? ""}`);
        } else {
          const total = result.items.reduce((sum, item) => sum + item.rows, 0);
          toast("success", `行情已更新（${result.source}），共 ${total.toLocaleString()} 行`);
        }
      },
      onError: (error) => toast("error", error instanceof Error ? error.message : "更新失败"),
    });
  };

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">ETF</div>
          <div className="brand-text">
            <b>动量轮动</b>
            <span>策略看板</span>
          </div>
        </div>
        <nav className="nav">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.to === "/"}>
              <i>{item.icon}</i>
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="side-foot">
          <dl>
            <dt>数据源</dt>
            <dd>{health?.source ?? "—"}</dd>
            <dt>更新时间</dt>
            <dd>{health?.data_asof ?? "—"}</dd>
            <dt>策略状态</dt>
            <dd>{status?.label ?? "—"}</dd>
          </dl>
          <p className="side-note">只出信号，不下单</p>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <h1>ETF 动量轮动</h1>
            <p className="sub">
              策略看板
              {health?.data_asof ? ` · 数据截至 ${health.data_asof}` : ""}
              {overview ? ` · 生成于 ${overview.generated_at.replace("T", " ").slice(0, 16)}` : ""}
            </p>
          </div>
          <div className="top-actions">
            <div className="badges">
              {isDemo && <span className="badge badge-demo">演示数据</span>}
              {stale && <span className="badge badge-warn">数据未更新</span>}
              {status && (
                <span className={`badge ${status.state === "waiting" ? "badge-wait" : "badge-done"}`}>
                  {status.label}
                  {status.pending > 0 ? ` · ${status.pending}` : ""}
                </span>
              )}
            </div>
            <button className="btn btn-sm" onClick={onRefresh} disabled={fetchData.isPending}>
              {fetchData.isPending ? "更新中…" : "更新行情"}
            </button>
          </div>
        </header>

        <Outlet />

        <footer className="footer">
          <span>数据与指标由本地 API 实时计算，口径与 CLI、静态看板同源。</span>
          <span>{isDemo ? "当前为演示数据（mock），不构成投资建议。" : "数据来自 akshare，请自行复核。"}</span>
        </footer>
      </main>
    </div>
  );
}
