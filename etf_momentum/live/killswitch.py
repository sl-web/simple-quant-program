"""Kill switch：一键停止所有下单提交。

双写设计：文件是第一判据（`touch runtime/KILL` 即可停，哪怕数据库锁死），
数据库 `runtime_flag` 做镜像，方便 Web 端查询与审计。

    from .killswitch import KillSwitch
    ks = KillSwitch(cfg.execution.kill_file, cfg.ledger.db_path)
    ks.engage("手动停止")
    ks.is_engaged()   # True
    ks.release()
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runtime_flag (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    reason     TEXT,
    updated_at TEXT
);
"""


class KillSwitch:
    def __init__(self, kill_file: str | Path, db_path: str | Path) -> None:
        self.kill_file = Path(kill_file)
        self.db_path = Path(db_path)

    def _conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.db_path)

    def _set_db(self, value: str, reason: str) -> None:
        with closing(self._conn()) as conn, conn:
            conn.executescript(SCHEMA)
            conn.execute(
                """INSERT INTO runtime_flag (key, value, reason, updated_at)
                   VALUES ('kill', ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                     value = excluded.value,
                     reason = excluded.reason,
                     updated_at = excluded.updated_at""",
                (value, reason, datetime.now().isoformat(timespec="seconds")),
            )

    def is_engaged(self) -> bool:
        if self.kill_file.exists():
            return True
        with closing(self._conn()) as conn:
            conn.executescript(SCHEMA)
            row = conn.execute(
                "SELECT value FROM runtime_flag WHERE key = 'kill'"
            ).fetchone()
            return bool(row and row[0] == "1")

    def reason(self) -> str:
        if self.kill_file.exists():
            try:
                text = self.kill_file.read_text(encoding="utf-8").strip()
            except OSError:  # pragma: no cover
                text = ""
            return text or "KILL 文件存在"
        with closing(self._conn()) as conn:
            conn.executescript(SCHEMA)
            row = conn.execute(
                "SELECT reason FROM runtime_flag WHERE key = 'kill'"
            ).fetchone()
            return (row[0] or "") if row else ""

    def engage(self, reason: str = "手动停止") -> None:
        self.kill_file.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().isoformat(timespec="seconds")
        self.kill_file.write_text(f"{stamp} {reason}\n", encoding="utf-8")
        self._set_db("1", reason)

    def release(self) -> None:
        if self.kill_file.exists():
            self.kill_file.unlink()
        self._set_db("0", "")
