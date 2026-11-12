"""文件替换与移动。

Windows 上杀毒或索引程序会短暂占用刚写入的文件，替换时报「拒绝访问」。
替换和移动都可以安全重做，所以对这类错误做有限次数的重试，重试次数返回给调用方用于说明。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

MAX_ATTEMPTS = 10
BASE_DELAY = 0.05  # 秒，第 n 次重试等待 n 倍


def replace_with_retry(source: Path, target: Path) -> int:
    """把 source 换到 target，返回重试次数。最后一次仍失败时原样抛出错误。"""
    for attempt in range(MAX_ATTEMPTS):
        try:
            os.replace(source, target)
            return attempt
        except PermissionError:
            if attempt == MAX_ATTEMPTS - 1:
                raise
            time.sleep(BASE_DELAY * (attempt + 1))
    return MAX_ATTEMPTS - 1
