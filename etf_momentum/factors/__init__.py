"""因子层：纯函数，不依赖配置与 IO，方便单测与复用。"""

from .momentum import momentum_matrix, momentum_row, rank_desc

__all__ = ["momentum_matrix", "momentum_row", "rank_desc"]
