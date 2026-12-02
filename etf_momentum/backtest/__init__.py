"""回测层：用与实盘完全相同的策略/执行代码跑历史。"""

from .engine import Backtester, BacktestResult
from .metrics import summarize

__all__ = ["Backtester", "BacktestResult", "summarize"]
