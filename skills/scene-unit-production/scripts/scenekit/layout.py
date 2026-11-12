"""场景目录的结构：各文件和子目录的位置。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import templates as T
from .errors import StateError

_TITLE = re.compile(r"^# 进度台账：(\S+)\s+(.+?)\s*$")


class Clock:
    """当前时间的来源。测试时替换为固定时间，保证输出可比对。"""

    fixed: datetime | None = None

    @classmethod
    def now(cls) -> datetime:
        return cls.fixed or datetime.now()

    @classmethod
    def date(cls) -> str:
        return cls.now().strftime("%Y-%m-%d")

    @classmethod
    def datetime(cls) -> str:
        return cls.now().strftime("%Y-%m-%d %H:%M")


class Scene:
    def __init__(self, root: Path):
        self.root = Path(root)
        if not self.root.is_dir():
            raise StateError(f"场景目录不存在：{self.root}")
        self.ledger = self.root / "进度台账.md"
        if not self.ledger.is_file():
            raise StateError(
                f"{self.root} 下没有进度台账.md，这不是一个已初始化的场景目录。新场景请先运行 init"
            )

        self.assets = self.root / "资产"
        self.asset_ledger = self.assets / "资产台账.md"
        self.prompts = self.root / "提示词"
        self.prompt_index = self.prompts / "提示词索引.md"
        self.asset_prompts = self.prompts / "资产"
        self.video_prompts = self.prompts / "视频"
        self.retained = self.prompts / "参考文件"
        self.frames = self.root / "抽帧"

    def asset_dir(self, name: str) -> Path:
        if name not in T.ASSET_DIRS:
            raise StateError(f"未知的资产目录：{name}")
        return self.assets / name

    def video_dir(self, name: str) -> Path:
        if name not in T.VIDEO_DIRS:
            raise StateError(f"未知的视频目录：{name}")
        return self.root / name

    def content_doc(self, kind: str) -> Path:
        # 画风卡属于资产，放在 资产/ 下；其余内容文件在场景目录根下
        if kind == "画风卡":
            return self.assets / "画风卡.md"
        return self.root / f"{kind}.md"

    def asset_prompt(self, asset: str) -> Path:
        return self.asset_prompts / f"{asset}.md"

    def video_prompt(self, segment: str) -> Path:
        return self.video_prompts / f"{segment}.md"

    def identity(self) -> tuple[str, str]:
        """从进度台账的标题读出场景编号和名称。"""
        first_line = self.ledger.read_text(encoding="utf-8").split("\n", 1)[0]
        match = _TITLE.match(first_line.strip())
        if not match:
            raise StateError("进度台账.md 的第一行不是「# 进度台账：编号 名称」，无法识别场景")
        return match.group(1), match.group(2)

    def require_assets(self) -> None:
        if not self.asset_ledger.is_file():
            raise StateError("还没有资产台账。请先运行 asset init")

    def require_prompts(self) -> None:
        if not self.prompt_index.is_file():
            raise StateError("找不到 提示词/提示词索引.md，场景目录不完整")


def find_files(directory: Path, stem: str) -> list[Path]:
    """在目录里找主文件名恰好等于 stem 的文件，不限扩展名。"""
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if path.is_file() and path.stem == stem)
