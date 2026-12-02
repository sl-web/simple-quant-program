"""策略层：把因子截面转成目标权重。

本层只输出权重（domain.Target），绝不输出股数或金额 ——
那是执行层的职责（文档 §5.2 FR-06）。
"""

from .rotation import build_targets, risky_codes

__all__ = ["build_targets", "risky_codes"]
