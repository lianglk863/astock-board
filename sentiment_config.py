#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sentiment_config.py - 情绪分档阈值的唯一配置源与纯函数判定。

原 80/65/45 三处硬编码（limitup_engine.py / dashboard_data.py / snapshot_data.py）
收敛到本模块，使阈值可审计、可被回测框架参数扫描，避免口径漂移。

注意：这些阈值是经验性规则参数，不是统计拟合的最优值；
其有效性由 backtest.py 的样本内/参数敏感性结果检验，不构成收益保证。
"""
from dataclasses import dataclass

MOOD_LABELS = {
    "hot": ("亢奋", "hot"),
    "warm": ("偏强", "warm"),
    "neutral": ("中性", "neutral"),
    "cold": ("偏弱", "cold"),
}


@dataclass(frozen=True)
class MoodThresholds:
    hot_seal: float = 80.0
    hot_zt: int = 50
    warm_seal: float = 65.0
    warm_zt: int = 30
    neutral_seal: float = 45.0

    def as_dict(self):
        return {
            "hot_seal": self.hot_seal, "hot_zt": self.hot_zt,
            "warm_seal": self.warm_seal, "warm_zt": self.warm_zt,
            "neutral_seal": self.neutral_seal,
        }


DEFAULT = MoodThresholds()


def mood_level(seal_ratio, zt_n, cfg=DEFAULT):
    """返回 (mood, mood_cls)。seal_ratio 单位 %，zt_n 为涨停家数。"""
    seal = float(seal_ratio or 0)
    n = int(zt_n or 0)
    if seal >= cfg.hot_seal and n >= cfg.hot_zt:
        return MOOD_LABELS["hot"]
    if seal >= cfg.warm_seal and n >= cfg.warm_zt:
        return MOOD_LABELS["warm"]
    if seal >= cfg.neutral_seal:
        return MOOD_LABELS["neutral"]
    return MOOD_LABELS["cold"]
