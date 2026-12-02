"""FastAPI 应用：业务 API + 前端静态托管（同端口，无需额外部署）。

启动：
    etfm api --port 8000
或：
    uvicorn etf_momentum.api.app:app --port 8000
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..config import load_config
from . import service

DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"

app = FastAPI(
    title="ETF 动量轮动策略看板 API",
    description="只出信号、不下单。所有指标与 CLI 同源。",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_config():
    return load_config(os.environ.get("ETFM_CONFIG", "config.yaml"))


@app.exception_handler(ValueError)
async def handle_value_error(_, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(RuntimeError)
async def handle_runtime_error(_, exc: RuntimeError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


# ------------------------------------------------------------------ 请求模型


class PositionItem(BaseModel):
    code: str
    shares: int = 0
    cost_price: float = 0.0


class PositionsBody(BaseModel):
    cash: float = 0.0
    positions: list[PositionItem] = Field(default_factory=list)


class FillBody(BaseModel):
    signal_id: int
    shares: int
    price: float
    fee: float = 0.0
    filled_at: str = ""


class ExecutionPreviewBody(BaseModel):
    date: str | None = None


class ExecutionConfirmBody(BaseModel):
    confirm_token: str
    ack_amount: float | None = None


class ExecutionKillBody(BaseModel):
    on: bool
    reason: str = ""


# ------------------------------------------------------------------ 执行层
# 进程内单例：确认令牌与纸面账户状态需要跨请求保留。
_ENGINES: dict[str, "ExecutionEngine"] = {}


def get_engine():
    from ..execution.engine import ExecutionEngine

    cfg = get_config()
    key = str(cfg.base_dir)
    engine = _ENGINES.get(key)
    if engine is None:
        engine = ExecutionEngine(cfg)
        _ENGINES[key] = engine
    return engine


@app.get("/api/execution/state")
def api_execution_state():
    return get_engine().state()


@app.post("/api/execution/preview")
def api_execution_preview(body: ExecutionPreviewBody | None = None):
    return get_engine().preview(body.date if body else None)


@app.post("/api/execution/confirm")
def api_execution_confirm(body: ExecutionConfirmBody):
    return get_engine().confirm(body.confirm_token, body.ack_amount)


@app.get("/api/execution/orders")
def api_execution_orders(
    trade_date: str | None = None, status: str | None = None, limit: int = 100
):
    return get_engine().orders(trade_date, status, limit)


@app.post("/api/execution/orders/{order_id}/sync")
def api_execution_sync(order_id: int):
    return get_engine().sync(order_id)


@app.post("/api/execution/orders/{order_id}/cancel")
def api_execution_cancel(order_id: int):
    return get_engine().cancel(order_id)


@app.post("/api/execution/kill")
def api_execution_kill(body: ExecutionKillBody):
    return get_engine().kill_switch(body.on, body.reason)


@app.post("/api/execution/reconcile")
def api_execution_reconcile():
    return get_engine().reconcile()


# ------------------------------------------------------------------ API


@app.get("/api/health")
def api_health():
    return service.health(get_config())


@app.get("/api/config")
def api_config():
    return service.config_payload(get_config())


@app.get("/api/overview")
def api_overview(refresh: bool = False):
    return service.overview(get_config(), force=refresh)


@app.get("/api/signal")
def api_signal(date: str | None = None):
    return service.signal_payload(get_config(), as_of=date, persist=False)


@app.post("/api/signal/generate")
def api_generate_signal(date: str | None = None):
    """生成并落库（对应 CLI 的 etfm signal），供后续回填成交。"""
    return service.signal_payload(get_config(), as_of=date, persist=True)


@app.get("/api/positions")
def api_positions():
    return service.positions_payload(get_config())


@app.put("/api/positions")
def api_save_positions(body: PositionsBody):
    return service.save_positions(
        get_config(),
        cash=body.cash,
        positions=[p.model_dump() for p in body.positions],
    )


@app.get("/api/backtest")
def api_backtest(
    momentum_window: int | None = None,
    top_n: int | None = None,
    max_risk_weight: float | None = None,
    commission_rate: float | None = None,
    commission_min: float | None = None,
    slippage: float | None = None,
    start: str | None = None,
    end: str | None = None,
):
    return service.run_backtest(
        get_config(),
        momentum_window=momentum_window,
        top_n=top_n,
        max_risk_weight=max_risk_weight,
        commission_rate=commission_rate,
        commission_min=commission_min,
        slippage=slippage,
        start=start,
        end=end,
    )


@app.get("/api/ledger/signals")
def api_ledger_signals(trade_date: str | None = None, limit: int = 50):
    return service.ledger_signals(get_config(), trade_date, limit)


@app.get("/api/ledger/unfilled")
def api_unfilled():
    return service.unfilled(get_config())


@app.post("/api/ledger/fills")
def api_record_fill(body: FillBody):
    return service.record_fill(
        get_config(),
        signal_id=body.signal_id,
        shares=body.shares,
        price=body.price,
        fee=body.fee,
        filled_at=body.filled_at,
    )


@app.post("/api/data/fetch")
def api_fetch(end: str | None = None):
    return service.fetch_data(get_config(), end)


# ------------------------------------------------------------------ 静态托管
# 必须放在所有 /api 路由之后：catch-all 会吞掉后面注册的路径。
if DIST_DIR.exists():
    assets = DIST_DIR / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        index = DIST_DIR / "index.html"
        if not index.exists():
            raise HTTPException(status_code=404, detail="前端尚未构建：npm run build")
        return FileResponse(index)


def serve(config_path: str = "config.yaml", host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    os.environ["ETFM_CONFIG"] = config_path
    uvicorn.run(app, host=host, port=port, log_level="info")
