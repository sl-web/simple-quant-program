"""动量因子，文档 §4.2。

定义：过去 window 个交易日的累计收益率。
  mom[t] = close[t] / close[t-window] - 1

只用收盘价，且必须传前复权价 —— 否则除权日会产生虚假跌幅，
让"跌得多的标的"被误判为动量最弱。
"""

from __future__ import annotations

import pandas as pd


def momentum_matrix(close: pd.DataFrame, window: int) -> pd.DataFrame:
    """对收盘价宽表逐列计算动量，返回同形状的矩阵。"""
    if window <= 0:
        raise ValueError("window 必须为正")
    if close.empty:
        return close.copy()
    return close / close.shift(window) - 1


def momentum_row(close: pd.DataFrame, as_of: pd.Timestamp, window: int) -> pd.Series:
    """取某一日的动量截面。as_of 当天没有数据时自动回退到最近一个交易日。"""
    if close.empty:
        return pd.Series(dtype="float64")

    eligible = close.index[close.index <= as_of]
    if len(eligible) == 0:
        return pd.Series(dtype="float64")

    idx = close.index.get_loc(eligible[-1])
    if idx < window:
        return pd.Series(dtype="float64")

    now = close.iloc[idx]
    past = close.iloc[idx - window]
    return (now / past - 1).dropna()


def rank_desc(values: pd.Series) -> pd.Series:
    """降序排名，1 为最强。缺失值不参与排名。"""
    return values.rank(ascending=False, method="min")
