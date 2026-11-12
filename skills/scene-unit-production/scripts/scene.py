# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""场景单元工作流配套脚本的入口。

用法：uv run {skill目录}/scripts/scene.py <命令> [参数]
只依赖 Python 标准库。抽帧另需 ffmpeg 在 PATH 中。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让 scenekit 包可以从任意工作目录导入
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scenekit.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
