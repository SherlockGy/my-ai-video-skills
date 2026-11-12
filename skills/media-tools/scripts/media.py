# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pillow>=10.4,<13",
#     "numpy>=1.26,<3",
# ]
# ///
"""图片、视频、音频确定性处理工具的入口。

用法：uv run {skill目录}/scripts/media.py <对象> <命令> [参数]
视频和音频命令另需 ffmpeg、ffprobe 在 PATH 中。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让 mediakit 包可以从任意工作目录导入
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mediakit.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
