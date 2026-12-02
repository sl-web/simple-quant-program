"""记账：信号留档 + 成交回填 + 真实滑点回算，文档 §4.5 / §6.3。

存在的意义是"可追溯"：事后能回答"那天系统让我买什么、我实际成交在什么价、
偏离多少"。没有这张表，回测和实盘之间就没有校准依据。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from ..domain import BUY, Fill, Signal

SCHEMA = """
CREATE TABLE IF NOT EXISTS signal (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date    TEXT    NOT NULL,
    code          TEXT    NOT NULL,
    name          TEXT,
    target_weight REAL    NOT NULL,
    prev_weight   REAL    NOT NULL,
    action        TEXT    NOT NULL,
    reason        TEXT,
    close_price   REAL,
    created_at    TEXT    DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS trade (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id   INTEGER NOT NULL REFERENCES signal(id),
    shares      INTEGER NOT NULL,
    fill_price  REAL    NOT NULL,
    fee         REAL    NOT NULL,
    filled_at   TEXT,
    slippage    REAL
);

CREATE INDEX IF NOT EXISTS idx_signal_date ON signal(trade_date);

-- 一次信号生成的批次。snapshot_hash 由目标权重 + 当前权重算出，
-- 同一天同快照重复生成会复用同一批，避免重复下单。
CREATE TABLE IF NOT EXISTS signal_batch (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date    TEXT    NOT NULL,
    snapshot_hash TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'DRAFT',
    created_at    TEXT    DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(trade_date, snapshot_hash)
);

-- 执行层订单。intent_id 是幂等键：同一意图重复提交只会有一行、只下一单。
CREATE TABLE IF NOT EXISTS execution_order (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id         TEXT    NOT NULL UNIQUE,
    batch_id          INTEGER NOT NULL REFERENCES signal_batch(id),
    signal_id         INTEGER NOT NULL REFERENCES signal(id),
    trade_date        TEXT    NOT NULL,
    code              TEXT    NOT NULL,
    side              TEXT    NOT NULL,
    shares            INTEGER NOT NULL,
    order_type        TEXT,
    limit_price       REAL,
    status            TEXT    NOT NULL,
    broker            TEXT    NOT NULL,
    broker_order_id   TEXT,
    filled_shares     INTEGER DEFAULT 0,
    settled_shares    INTEGER DEFAULT 0,
    avg_price         REAL,
    fee               REAL,
    reject_code       TEXT,
    reject_reason     TEXT,
    version           INTEGER DEFAULT 0,
    created_at        TEXT,
    submitted_at      TEXT,
    last_sync_at      TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_broker_oid
    ON execution_order(broker, broker_order_id)
    WHERE broker_order_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_exec_date_status
    ON execution_order(trade_date, status);
"""


class Ledger:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._conn()) as conn:
            conn.executescript(SCHEMA)
            self._ensure_columns(conn)

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection) -> None:
        """给老库补列。SQLite 没有 ADD COLUMN IF NOT EXISTS，只能先查。"""
        signal_cols = {row["name"] for row in conn.execute("PRAGMA table_info(signal)")}
        if "batch_id" not in signal_cols:
            conn.execute("ALTER TABLE signal ADD COLUMN batch_id INTEGER")

        trade_cols = {row["name"] for row in conn.execute("PRAGMA table_info(trade)")}
        for name, decl in (
            ("execution_order_id", "INTEGER"),
            ("code", "TEXT"),
            ("side", "TEXT"),
        ):
            if name not in trade_cols:
                conn.execute(f"ALTER TABLE trade ADD COLUMN {name} {decl}")

        exec_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(execution_order)")
        }
        if exec_cols and "settled_shares" not in exec_cols:
            conn.execute(
                "ALTER TABLE execution_order ADD COLUMN settled_shares INTEGER DEFAULT 0"
            )
        conn.commit()

    def save_signals(
        self,
        trade_date: date,
        signals: list[Signal],
        names: dict[str, str] | None = None,
        closes: dict[str, float] | None = None,
    ) -> list[int]:
        """写入当日信号，返回对应的 id 列表（用于后续回填成交）。"""
        names = names or {}
        closes = closes or {}
        ids: list[int] = []
        with closing(self._conn()) as conn, conn:
            for s in signals:
                cur = conn.execute(
                    """INSERT INTO signal
                       (trade_date, code, name, target_weight, prev_weight, action, reason, close_price)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        s.trade_date.isoformat(),
                        s.code,
                        names.get(s.code, ""),
                        s.target_weight,
                        s.prev_weight,
                        s.action,
                        s.reason,
                        closes.get(s.code),
                    ),
                )
                ids.append(int(cur.lastrowid))
        return ids

    def record_fill(
        self, signal_id: int, shares: int, fill_price: float, fee: float, filled_at: str = ""
    ) -> float:
        """回填成交并计算真实滑点。

        滑点 = (成交价 − 信号日收盘价) / 信号日收盘价 × 方向系数
        买入方向系数 +1（买贵了是负滑点），卖出 −1（卖便宜了是负滑点）。
        """
        with closing(self._conn()) as conn, conn:
            row = conn.execute(
                "SELECT close_price, action FROM signal WHERE id = ?", (signal_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"signal_id {signal_id} 不存在")

            close = row["close_price"]
            if not close:
                slip = 0.0
            else:
                sign = 1.0 if row["action"] == BUY else -1.0
                slip = (fill_price - close) / close * sign

            conn.execute(
                """INSERT INTO trade (signal_id, shares, fill_price, fee, filled_at, slippage)
                   VALUES (?,?,?,?,?,?)""",
                (signal_id, shares, fill_price, fee, filled_at, slip),
            )
        return slip

    def list_signals(self, trade_date: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        sql = "SELECT * FROM signal"
        params: list = []
        if trade_date:
            sql += " WHERE trade_date = ?"
            params.append(trade_date)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with closing(self._conn()) as conn:
            return conn.execute(sql, params).fetchall()

    def unfilled(self) -> list[sqlite3.Row]:
        """有信号但没有成交记录的条目 —— 用来提醒"你有没有真的下单"。"""
        with closing(self._conn()) as conn:
            return conn.execute(
                """SELECT s.* FROM signal s
                   LEFT JOIN trade t ON t.signal_id = s.id
                   WHERE t.id IS NULL AND s.action IN ('BUY','SELL')
                   ORDER BY s.trade_date DESC"""
            ).fetchall()

    def avg_slippage(self) -> float | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT AVG(slippage) AS s FROM trade").fetchone()
            return row["s"] if row and row["s"] is not None else None

    # ------------------------------------------------------------ 执行层

    _UPDATABLE = {
        "status",
        "broker_order_id",
        "filled_shares",
        "settled_shares",
        "avg_price",
        "fee",
        "reject_code",
        "reject_reason",
        "submitted_at",
        "last_sync_at",
    }

    def create_batch(
        self, trade_date: date, snapshot_hash: str, status: str = "DRAFT"
    ) -> int:
        """按 (trade_date, snapshot_hash) 幂等创建批次，返回 batch id。"""
        with closing(self._conn()) as conn, conn:
            conn.execute(
                """INSERT OR IGNORE INTO signal_batch (trade_date, snapshot_hash, status)
                   VALUES (?,?,?)""",
                (trade_date.isoformat(), snapshot_hash, status),
            )
            row = conn.execute(
                "SELECT id FROM signal_batch WHERE trade_date = ? AND snapshot_hash = ?",
                (trade_date.isoformat(), snapshot_hash),
            ).fetchone()
            if row is None:  # pragma: no cover - 逻辑上不可达
                raise RuntimeError("创建 signal_batch 失败")
            return int(row["id"])

    def find_batch(
        self, trade_date: date, snapshot_hash: str
    ) -> sqlite3.Row | None:
        with closing(self._conn()) as conn:
            return conn.execute(
                "SELECT * FROM signal_batch WHERE trade_date = ? AND snapshot_hash = ?",
                (trade_date.isoformat(), snapshot_hash),
            ).fetchone()

    def attach_signals(self, batch_id: int, signal_ids: list[int]) -> None:
        if not signal_ids:
            return
        with closing(self._conn()) as conn, conn:
            conn.executemany(
                "UPDATE signal SET batch_id = ? WHERE id = ?",
                [(batch_id, sid) for sid in signal_ids],
            )

    def set_batch_status(self, batch_id: int, status: str) -> None:
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "UPDATE signal_batch SET status = ? WHERE id = ?", (status, batch_id)
            )

    def signals_of_batch(self, batch_id: int) -> list[sqlite3.Row]:
        with closing(self._conn()) as conn:
            return conn.execute(
                "SELECT * FROM signal WHERE batch_id = ? ORDER BY id", (batch_id,)
            ).fetchall()

    def has_trade_for_order(self, execution_order_id: int) -> bool:
        with closing(self._conn()) as conn:
            row = conn.execute(
                "SELECT 1 FROM trade WHERE execution_order_id = ? LIMIT 1",
                (execution_order_id,),
            ).fetchone()
            return row is not None

    def insert_execution_order(
        self,
        *,
        intent_id: str,
        batch_id: int,
        signal_id: int,
        trade_date: date,
        code: str,
        side: str,
        shares: int,
        order_type: str,
        limit_price: float,
        status: str,
        broker: str,
    ) -> int:
        """先落库再发单。intent_id 冲突时返回既有行，绝不重复下单。"""
        now = datetime.now().isoformat(timespec="seconds")
        with closing(self._conn()) as conn, conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO execution_order
                   (intent_id, batch_id, signal_id, trade_date, code, side, shares,
                    order_type, limit_price, status, broker, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    intent_id,
                    batch_id,
                    signal_id,
                    trade_date.isoformat(),
                    code,
                    side,
                    shares,
                    order_type,
                    limit_price,
                    status,
                    broker,
                    now,
                ),
            )
            if cur.rowcount == 0:
                row = conn.execute(
                    "SELECT id FROM execution_order WHERE intent_id = ?", (intent_id,)
                ).fetchone()
                if row is None:  # pragma: no cover
                    raise RuntimeError(f"intent_id {intent_id} 冲突但查不到记录")
                return int(row["id"])
            return int(cur.lastrowid)

    def update_execution_order(
        self,
        order_id: int,
        *,
        expect_version: int | None = None,
        **fields,
    ) -> bool:
        """更新订单，version 乐观锁；返回是否更新成功。"""
        unknown = set(fields) - self._UPDATABLE
        if unknown:
            raise ValueError(f"不可更新的字段：{sorted(unknown)}")
        if not fields:
            return False

        sets = ", ".join(f"{key} = ?" for key in fields)
        params: list = list(fields.values())
        sql = f"UPDATE execution_order SET {sets}, version = version + 1 WHERE id = ?"
        params.append(order_id)
        if expect_version is not None:
            sql += " AND version = ?"
            params.append(expect_version)

        with closing(self._conn()) as conn, conn:
            cur = conn.execute(sql, params)
            return cur.rowcount > 0

    def get_execution_order(self, order_id: int) -> sqlite3.Row | None:
        with closing(self._conn()) as conn:
            return conn.execute(
                "SELECT * FROM execution_order WHERE id = ?", (order_id,)
            ).fetchone()

    def list_execution_orders(
        self,
        trade_date: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM execution_order"
        clauses: list[str] = []
        params: list = []
        if trade_date:
            clauses.append("trade_date = ?")
            params.append(trade_date)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with closing(self._conn()) as conn:
            return conn.execute(sql, params).fetchall()

    def find_execution_by_intent(self, intent_id: str) -> sqlite3.Row | None:
        with closing(self._conn()) as conn:
            return conn.execute(
                "SELECT * FROM execution_order WHERE intent_id = ?", (intent_id,)
            ).fetchone()

    def daily_executed_amount(self, trade_date: str) -> float:
        """当日已占用额度（不含被拒/撤销/过期的单）。"""
        with closing(self._conn()) as conn:
            row = conn.execute(
                """SELECT COALESCE(SUM(shares * limit_price), 0) AS amount
                   FROM execution_order
                   WHERE trade_date = ?
                     AND status NOT IN ('REJECTED','CANCELLED','EXPIRED')""",
                (trade_date,),
            ).fetchone()
            return float(row["amount"] or 0.0)

    def record_trade_for_order(
        self,
        *,
        execution_order_id: int,
        signal_id: int,
        code: str,
        side: str,
        shares: int,
        price: float,
        fee: float,
        filled_at: str = "",
    ) -> float:
        """执行层成交落账：写 trade（含新列）并回算真实滑点。"""
        with closing(self._conn()) as conn, conn:
            sig = conn.execute(
                "SELECT close_price FROM signal WHERE id = ?", (signal_id,)
            ).fetchone()
            close = sig["close_price"] if sig else None
            sign = 1.0 if side == BUY else -1.0
            slip = 0.0 if not close else (price - close) / close * sign

            conn.execute(
                """INSERT INTO trade
                   (signal_id, shares, fill_price, fee, filled_at, slippage,
                    execution_order_id, code, side)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    signal_id,
                    shares,
                    price,
                    fee,
                    filled_at or datetime.now().isoformat(timespec="seconds"),
                    slip,
                    execution_order_id,
                    code,
                    side,
                ),
            )
            return slip
