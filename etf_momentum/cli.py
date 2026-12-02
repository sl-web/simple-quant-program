"""命令行入口。

    etfm fetch                     更新行情缓存
    etfm signal [--date] [--no-push]   生成今日信号
    etfm backtest [--start] [--end]    跑回测
    etfm fill --id N --price P ...     回填成交
    etfm status                     查看未回填的信号
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from .backtest.engine import Backtester
from .backtest.metrics import format_metrics
from .config import load_config
from .data.akshare_provider import build_provider
from .data.store import BarStore


def _print_header(title: str) -> None:
    print("\n" + "-" * 62)
    print(f"  {title}")
    print("-" * 62)


def cmd_fetch(args) -> int:
    cfg = load_config(args.config)
    provider = build_provider(cfg.data.source)
    store = BarStore(cfg.data.cache_dir)

    _print_header(f"更新行情缓存 · 数据源 {provider.name}")
    for asset in cfg.universe:
        try:
            df = store.update(provider, asset.code, cfg.data.start_date, args.end)
            span = f"{df.index.min().date()} ~ {df.index.max().date()}" if not df.empty else "空"
            print(f"  {asset.code} {asset.name:<12} {len(df):>6} 行  {span}")
        except Exception as exc:
            print(f"  {asset.code} {asset.name:<12} 失败：{exc}")
    return 0


def cmd_signal(args) -> int:
    from .live.pipeline import daily_signal

    cfg = load_config(args.config)
    result = daily_signal(cfg, as_of=args.date, push=not args.no_push)

    _print_header(f"目标持仓 · {result['date']}")
    for t in result["targets"]:
        if t.weight > 0:
            print(f"  {t.code}  {cfg.name_of.get(t.code, ''):<12} {t.weight:>7.2%}   {t.reason}")
    print(f"\n  账户市值 ¥{result['nav']:,.0f} · 预估总佣金 ¥{result['total_fee']:.2f}")

    if args.no_push:
        print("\n" + result["message"])
    return 0


def cmd_backtest(args) -> int:
    cfg = load_config(args.config)
    store = BarStore(cfg.data.cache_dir)

    bars = store.load_many(cfg.codes)
    close = store.close_matrix(cfg.codes)
    if close.empty:
        print("本地没有行情缓存，先执行：etfm fetch")
        return 1

    bench_df = store.load(cfg.backtest.benchmark)
    bench = bench_df["close"] if not bench_df.empty else None

    if args.start:
        cfg = _override(cfg, start=args.start)
    if args.end:
        cfg = _override(cfg, end=args.end)

    _print_header(f"回测 · {cfg.strategy.name}")
    print(f"  区间 {cfg.backtest.start} ~ {cfg.backtest.end}   初始资金 ¥{cfg.backtest.initial_cash:,.0f}")
    print(f"  佣金 万{cfg.cost.commission_rate*10000:.1f} / 最低 {cfg.cost.commission_min:.0f} 元   "
          f"滑点 {cfg.cost.slippage:.2%}")

    bt = Backtester(cfg, bars, close, bench)
    result = bt.run()

    print("\n  绩效指标")
    print(format_metrics(result.metrics))
    print(f"\n  调仓次数 {len(result.plans)} · 成交笔数 {len(result.fills)} "
          f"· 总佣金 ¥{sum(f.fee for f in result.fills):,.0f}")

    out_dir = cfg.report_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    eq_path = out_dir / "equity.csv"
    pd.DataFrame({"equity": result.equity, "benchmark": result.benchmark}).to_csv(eq_path)
    print(f"\n  净值序列已保存：{eq_path}")

    if result.plans:
        last = result.plans[-1]
        print(f"\n  最近一次调仓 {last.trade_date}")
        for o in last.orders:
            side = "买入" if o.side == "BUY" else "卖出"
            print(f"    {side} {o.name}({o.code}) {o.shares:,} 份 @ {o.ref_price:.3f} "
                  f"≈ ¥{o.est_amount:,.0f} 佣金 ¥{o.est_fee:.2f}")
    return 0


def _override(cfg, start=None, end=None):
    from dataclasses import replace

    bt = replace(
        cfg.backtest,
        start=start or cfg.backtest.start,
        end=end or cfg.backtest.end,
    )
    return replace(cfg, backtest=bt)


def cmd_fill(args) -> int:
    from .live.ledger import Ledger

    cfg = load_config(args.config)
    ledger = Ledger(cfg.ledger.db_path)
    slip = ledger.record_fill(
        signal_id=args.id,
        shares=args.shares,
        fill_price=args.price,
        fee=args.fee,
        filled_at=args.time or pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
    )
    print(f"已记录成交，真实滑点 {slip:+.4%}")
    print("提醒：同步更新 holdings.yaml 里的持仓与现金。")
    return 0


def cmd_status(args) -> int:
    from .live.ledger import Ledger

    cfg = load_config(args.config)
    ledger = Ledger(cfg.ledger.db_path)

    _print_header("未回填的信号")
    rows = ledger.unfilled()
    if not rows:
        print("  全部已回填。")
    for r in rows:
        print(f"  #{r['id']:<4} {r['trade_date']}  {r['action']:<5} "
              f"{r['name']}({r['code']})  目标 {r['target_weight']:.1%}")

    avg = ledger.avg_slippage()
    if avg is not None:
        print(f"\n  历史平均滑点 {avg:+.4%}")
    return 0


def cmd_dashboard(args) -> int:
    from .report import generate_dashboard

    cfg = load_config(args.config)
    _print_header("生成策略看板")
    path = generate_dashboard(cfg, args.output)
    print(f"  已生成：{path}")
    print("  双击用浏览器打开即可（单文件、无需服务器、不依赖 JavaScript）。")
    return 0


def cmd_api(args) -> int:
    from .api.app import serve

    _print_header("启动 Web 服务")
    print(f"  看板    http://{args.host}:{args.port}/")
    print(f"  API 文档 http://{args.host}:{args.port}/docs")
    print("  开发模式下前端单独跑：cd frontend && npm run dev")
    serve(args.config, args.host, args.port)
    return 0


def cmd_exec(args) -> int:
    from .execution.engine import ExecutionEngine

    cfg = load_config(args.config)
    engine = ExecutionEngine(cfg)
    action = args.exec_cmd

    try:
        if action == "state":
            state = engine.state()
            _print_header("执行层状态")
            print(
                f"  模式 {state['mode']} / 通道 {state['broker']} / "
                f"连接 {'正常' if state['connected'] else '不可用'}"
            )
            print(f"  Kill switch {'已启用：' + state['kill_reason'] if state['kill'] else '未启用'}")
            print(
                f"  单笔上限 ¥{state['max_order_amount']:,.0f} · "
                f"单日上限 ¥{state['max_daily_amount']:,.0f} · "
                f"大额阈值 ¥{state['large_order_threshold']:,.0f}"
            )
            print(f"  交易时段 {' / '.join(state['sessions'])}")
            return 0

        if action == "preview":
            preview = engine.preview(getattr(args, "date", None))
            _print_header(f"执行预览 · {preview['trade_date']}")
            for order in preview["orders"]:
                print(
                    f"  {order['side_label']} {order['name']}({order['code']}) "
                    f"{order['shares']:,} 份 @ {order['limit_price']:.3f} "
                    f"≈ ¥{order['est_amount']:,.0f}"
                )
            print()
            for check in preview["checks"]:
                flag = "OK" if check["ok"] else "!!"
                print(f"  [{flag}] {check['label']}：{check['detail']}")
            for item in preview["rejected"]:
                print(f"  拒绝 {item['code']}：{item['reason']}")
            print(
                f"\n  可提交 {preview['totals']['count']} 笔 · "
                f"合计 ¥{preview['totals']['amount']:,.2f} · "
                f"预估费用 ¥{preview['totals']['fee']:,.2f}"
            )
            if preview["can_submit"]:
                print(f"  确认令牌：{preview['confirm_token']}（10 分钟内有效）")
                if preview["requires_confirm"]:
                    print("  含大额订单，confirm 时必须带 --amount")
            else:
                print("  当前不可提交，请先处理上面的阻断项")
            return 0

        if action == "confirm":
            result = engine.confirm(args.token, args.amount)
            _print_header("提交结果")
            for order in result["submitted"]:
                print(
                    f"  {order['status_label']} {order['name']}({order['code']}) "
                    f"{order['shares']:,} 份 · 成交 {order['filled_shares']:,}"
                )
            for item in result["rejected"]:
                print(f"  拒绝 {item['code']}：{item['reason']}")
            return 0

        if action == "orders":
            result = engine.orders(getattr(args, "date", None), getattr(args, "status", None))
            _print_header("委托列表")
            for order in result["items"]:
                print(
                    f"  #{order['id']:<3} {order['trade_date']} {order['status_label']:<6} "
                    f"{order['side_label']} {order['name']}({order['code']}) "
                    f"{order['shares']:,} 份 · 成交 {order['filled_shares']:,}"
                )
            if not result["items"]:
                print("  暂无委托")
            return 0

        if action == "sync":
            result = engine.sync(getattr(args, "id", None))
            for order in result["items"]:
                print(f"  #{order['id']} → {order['status_label']}（成交 {order['filled_shares']:,}）")
            return 0

        if action == "cancel":
            order = engine.cancel(args.id)
            print(f"  已撤 #{order['id']} {order['name']}（{order['status_label']}）")
            return 0

        if action == "kill":
            state = engine.kill_switch(args.on, args.reason)
            print(f"  Kill switch {'已启用' if state['kill'] else '已解除'}")
            return 0

        if action == "reconcile":
            result = engine.reconcile()
            _print_header("对账（本地镜像 vs 券商）")
            if not result["diffs"]:
                print(f"  一致：{result['checked_codes']} 个标的，现金 ¥{result['local_cash']:,.2f}")
            for diff in result["diffs"]:
                print(f"  差异 {diff}")
            return 0
    except (ValueError, RuntimeError) as exc:
        print(f"  [error] {exc}")
        return 1

    print(f"未知执行命令：{action}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="etfm", description="ETF 动量轮动策略看板（默认只出信号，确认后执行）"
    )
    parser.add_argument("--config", default="config.yaml", help="配置文件路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="更新行情缓存")
    p.add_argument("--end", default=None, help="截止日期 YYYY-MM-DD")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("signal", help="生成今日信号")
    p.add_argument("--date", default=None, help="指定交易日 YYYY-MM-DD，默认最近一个交易日")
    p.add_argument("--no-push", action="store_true", help="只打印，不推送")
    p.set_defaults(func=cmd_signal)

    p = sub.add_parser("backtest", help="运行回测")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("fill", help="回填成交价")
    p.add_argument("--id", type=int, required=True, help="signal 表 id")
    p.add_argument("--price", type=float, required=True, help="实际成交价")
    p.add_argument("--shares", type=int, required=True, help="成交份数")
    p.add_argument("--fee", type=float, default=0.0, help="实际手续费")
    p.add_argument("--time", default="", help="成交时间")
    p.set_defaults(func=cmd_fill)

    p = sub.add_parser("status", help="查看未回填信号")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("dashboard", help="生成静态策略看板 HTML")
    p.add_argument(
        "--output",
        default=None,
        help="输出路径，默认 reports/dashboard.html",
    )
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("api", help="启动 Web API（并托管已构建的前端）")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_api)

    p = sub.add_parser("exec", help="自动下单执行层（默认纸面）")
    exec_sub = p.add_subparsers(dest="exec_cmd", required=True)

    sp = exec_sub.add_parser("state", help="查看执行层状态")
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("preview", help="生成执行预览与风控结果")
    sp.add_argument("--date", default=None, help="指定交易日 YYYY-MM-DD")
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("confirm", help="确认并提交订单")
    sp.add_argument("--token", required=True, help="preview 返回的确认令牌")
    sp.add_argument("--amount", type=float, default=None, help="大额订单的确认金额")
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("orders", help="查看委托列表")
    sp.add_argument("--date", default=None)
    sp.add_argument("--status", default=None)
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("sync", help="同步委托状态")
    sp.add_argument("--id", type=int, default=None)
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("cancel", help="撤单")
    sp.add_argument("--id", type=int, required=True)
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("kill", help="启用/解除 Kill switch")
    group = sp.add_mutually_exclusive_group(required=True)
    group.add_argument("--on", dest="on", action="store_true")
    group.add_argument("--off", dest="on", action="store_false")
    sp.add_argument("--reason", default="手动停止")
    sp.set_defaults(func=cmd_exec)

    sp = exec_sub.add_parser("reconcile", help="对账：本地镜像 vs 券商")
    sp.set_defaults(func=cmd_exec)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
