"""执行层：把目标权重换算成可手动照单执行的下单清单。

回测与实盘共用本模块，保证"回测里扣的费"和"实盘里付的费"是同一套算法。
"""

from .sizing import build_orders, weights_from_positions

__all__ = ["build_orders", "weights_from_positions"]
