"""错误类型与退出码。顶层入口按类型映射退出码。"""

from __future__ import annotations


class MediaError(Exception):
    exit_code = 1


class UsageError(MediaError):
    """参数不合法：未知参数、缺少必填、互斥冲突、值域不对。"""

    exit_code = 2


class StateError(MediaError):
    """输入文件不满足条件，或结果核验不通过。"""

    exit_code = 3


class EnvError(MediaError):
    """运行环境缺失，例如找不到 ffmpeg 或可用字体。"""

    exit_code = 4
