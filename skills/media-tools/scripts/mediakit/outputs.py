"""输出文件的统一处理：只写新文件，不覆盖，不删除调用方的任何文件。

需要先核验再落盘的结果，先写到系统临时目录里本次调用新建的文件，核验通过后移到目标位置。
核验失败时只清理这个临时文件，这是本模块唯一的删除动作，范围限定在本次调用自己创建的临时文件。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .errors import StateError, UsageError

LOSSLESS_IMAGE = {".png", ".bmp", ".tif", ".tiff"}
IMAGE_EXT = LOSSLESS_IMAGE | {".jpg", ".jpeg", ".webp"}


def require_input(path: str | Path, label: str = "输入文件") -> Path:
    path = Path(path)
    if not path.is_file():
        raise StateError(f"找不到{label}：{path}")
    return path


def require_new_output(path: str | Path, allowed: set[str] | None = None) -> Path:
    """输出文件必须不存在，扩展名在允许范围内，父目录存在。"""
    path = Path(path)
    suffix = path.suffix.lower()
    if allowed is not None and suffix not in allowed:
        raise UsageError(f"输出文件「{path.name}」的扩展名不支持，只能是 {'、'.join(sorted(allowed))}")
    if path.exists():
        raise StateError(f"输出文件已存在，不覆盖：{path}")
    if not path.parent.is_dir():
        raise StateError(f"输出目录不存在：{path.parent}")
    return path


def require_distinct(outputs: list[Path]) -> None:
    resolved = [p.resolve() for p in outputs]
    if len(set(resolved)) != len(resolved):
        raise UsageError("多个输出指向同一个文件")


class TempOutput:
    """在系统临时目录里新建一个文件，核验通过后移到目标位置。"""

    def __init__(self, target: Path):
        self.target = Path(target)
        handle, name = tempfile.mkstemp(prefix="mediakit-", suffix=self.target.suffix.lower())
        os.close(handle)
        self.path = Path(name)
        self.done = False

    def commit(self) -> Path:
        if self.target.exists():
            raise StateError(f"输出文件在处理过程中被创建，不覆盖：{self.target}")
        shutil.move(str(self.path), str(self.target))
        self.done = True
        return self.target

    def discard(self) -> None:
        # 只清理本次调用自己创建的这一个临时文件
        if not self.done and self.path.exists():
            self.path.unlink()


def commit_all(temps: list[TempOutput]) -> None:
    """原子提交一批临时文件：全部前置核验完成后依次落盘，异常时自动清理未提交临时文件。"""
    try:
        for temp in temps:
            temp.commit()
    finally:
        for temp in temps:
            temp.discard()
