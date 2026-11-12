"""错误类型与退出码。顶层入口按类型映射退出码，中间层只负责补充上下文后继续上抛。"""

from __future__ import annotations


class SceneKitError(Exception):
    """所有可预期错误的基类。"""

    exit_code = 1


class UsageError(SceneKitError):
    """命令行参数不合法：未知参数、缺少必填、互斥冲突、值域不对。"""

    exit_code = 2


class StateError(SceneKitError):
    """场景目录或台账的状态不满足执行条件，或校验不通过。"""

    exit_code = 3


class EnvError(SceneKitError):
    """运行环境缺失，例如找不到 ffmpeg。"""

    exit_code = 4
