"""重连指数退避与抖动计算（纯 Python，无 Home Assistant 依赖）。"""

from __future__ import annotations

import math
import random

BACKOFF_MULTIPLIER = 1.5
MAX_BACKOFF_SECONDS = 120
JITTER_FACTOR = 0.1
MIN_DELAY_SECONDS = 1.0


def calculate_reconnect_delay(
    attempt: int,
    base_delay: float,
    add_jitter: bool = True,
) -> float:
    """计算指数退避重连延迟（秒）：封顶钳制、可选随机抖动、1.0 秒下限。"""
    max_backoff = float(MAX_BACKOFF_SECONDS)
    if attempt <= 1 or base_delay <= 0 or BACKOFF_MULTIPLIER <= 1:
        delay = min(float(base_delay), max_backoff)
    elif base_delay >= max_backoff:
        delay = max_backoff
    else:
        max_exp = (math.log(max_backoff) - math.log(base_delay)) / math.log(
            BACKOFF_MULTIPLIER
        )
        if attempt - 1 >= max_exp:
            delay = max_backoff
        else:
            delay = min(
                base_delay * (BACKOFF_MULTIPLIER ** (attempt - 1)),
                max_backoff,
            )

    if add_jitter:
        jitter_range = delay * JITTER_FACTOR
        delay += random.uniform(-jitter_range, jitter_range)

    return max(MIN_DELAY_SECONDS, delay)
