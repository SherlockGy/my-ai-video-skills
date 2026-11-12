"""帧数与切点的计算，以及用 ffmpeg 抽帧。"""

from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import EnvError, StateError, UsageError

FPS = 24
# H3 的合法帧数是 17 的倍数加 5，训练范围为 124 到 362 帧
LEGAL_LENGTHS = [17 * k + 5 for k in range(7, 22)]
MAX_SECONDS = LEGAL_LENGTHS[-1] / FPS


@dataclass
class ShotRange:
    index: int  # 段内第几个镜头，从 0 起
    start: int  # 起始帧号
    end: int  # 结束帧号，含
    timestamp: str  # 切点时间戳，第一个镜头为空


@dataclass
class LengthResult:
    durations: list[float]
    total_seconds: float
    length: int
    seconds: float
    shots: list[ShotRange]
    padded: bool  # 合计时长不足最短合法帧数，按最短帧数生成

    @property
    def cut_timestamps(self) -> list[str]:
        return [shot.timestamp for shot in self.shots[1:]]


def parse_durations(text: str) -> list[float]:
    try:
        values = [float(part) for part in text.split(",") if part.strip() != ""]
    except ValueError as error:
        raise UsageError(f"各镜时长「{text}」不合规：应为逗号分隔的秒数，例如 4,4,4.25") from error
    if not values:
        raise UsageError("各镜时长不能为空")
    if any(value <= 0 for value in values):
        raise UsageError(f"各镜时长「{text}」不合规：每个镜头的时长必须大于 0")
    return values


def format_timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    minutes, rest = divmod(millis, 60_000)
    return f"{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}"


def format_seconds(value: float) -> str:
    return f"{value:.2f}"


def compute_length(durations: list[float]) -> LengthResult:
    """取不小于「合计秒数 × 24」的最小合法帧数。多出的帧归入最后一个镜头。"""
    total = sum(durations)
    needed = math.ceil(total * FPS - 1e-9)
    if needed > LEGAL_LENGTHS[-1]:
        raise StateError(
            f"各镜时长合计 {total:g} 秒，超过单次生成上限 {MAX_SECONDS:.2f} 秒。请把这一段拆小"
        )
    length = next(value for value in LEGAL_LENGTHS if value >= needed)

    shots: list[ShotRange] = []
    elapsed = 0.0
    for index, duration in enumerate(durations):
        start = round(elapsed * FPS)
        elapsed += duration
        end = round(elapsed * FPS) - 1 if index < len(durations) - 1 else length - 1
        timestamp = format_timestamp(elapsed - duration) if index > 0 else ""
        shots.append(ShotRange(index, start, end, timestamp))
    return LengthResult(durations, total, length, length / FPS, shots, needed < LEGAL_LENGTHS[0])


@dataclass
class FrameRequest:
    frame: int
    name: str  # 输出文件名，不含目录


def plan_frames(
    shot_labels: list[str],
    result: LengthResult,
    step: int,
    peaks: dict[str, list[int]],
    speeches: dict[str, list[int]],
) -> list[FrameRequest]:
    """每个镜头取切入帧、中点帧、切出帧和连续帧，另加指定的峰值帧与说话帧。"""
    if step < 1:
        raise UsageError("--step 必须是不小于 1 的整数")
    unknown = sorted((set(peaks) | set(speeches)) - set(shot_labels))
    if unknown:
        raise UsageError(f"镜号 {'、'.join(unknown)} 不在这一段里，这一段的镜头是 {'、'.join(shot_labels)}")

    requests: dict[str, FrameRequest] = {}

    def add(label: str, kind: str, frame: int, shot: ShotRange) -> None:
        if frame < shot.start or frame > shot.end:
            raise UsageError(
                f"{label} 的{kind}帧号 {frame} 不在该镜头的范围 {shot.start} 到 {shot.end} 内"
            )
        name = f"{label}-{kind}-f{frame:03d}.png"
        requests.setdefault(name, FrameRequest(frame, name))

    for label, shot in zip(shot_labels, result.shots):
        span = shot.end - shot.start
        add(label, "切入", min(shot.start + 3, shot.end), shot)
        add(label, "中点", shot.start + span // 2, shot)
        add(label, "切出", max(shot.end - 3, shot.start), shot)
        for frame in range(shot.start, shot.end + 1, step):
            add(label, "连续", frame, shot)
        for frame in peaks.get(label, []):
            add(label, "峰值", frame, shot)
        for frame in speeches.get(label, []):
            add(label, "说话", frame, shot)
    return sorted(requests.values(), key=lambda item: (item.frame, item.name))


def require_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise EnvError("找不到 ffmpeg。抽帧需要先安装 ffmpeg 并加入 PATH")
    return path


def extract_frames(video: Path, out_dir: Path, requests: list[FrameRequest]) -> dict[str, list[str]]:
    """逐帧导出。已存在的帧不覆盖；导不出来的帧（超出视频长度）单独列出。"""
    ffmpeg = require_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    skipped: list[str] = []
    missing: list[str] = []
    for request in requests:
        target = out_dir / request.name
        if target.exists():
            skipped.append(request.name)
            continue
        command = [
            ffmpeg, "-nostdin", "-loglevel", "error", "-n",
            "-i", str(video),
            "-vf", f"select=eq(n\\,{request.frame})",
            "-frames:v", "1",
            str(target),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if completed.returncode != 0:
            raise StateError(
                f"ffmpeg 导出第 {request.frame} 帧失败：{completed.stderr.strip() or '无错误输出'}。"
                f"已导出 {len(written)} 帧"
            )
        if target.exists():
            written.append(request.name)
        else:
            missing.append(request.name)
    return {"written": written, "skipped": skipped, "missing": missing}


def parse_frame_marks(items: list[str], option: str) -> dict[str, list[int]]:
    """把 S02=130 这样的写法解析为 {镜号: [帧号]}，同一镜号可以给多次。"""
    result: dict[str, list[int]] = {}
    for item in items:
        if "=" not in item:
            raise UsageError(f"{option} 的值「{item}」不合规：应为「镜号=帧号」，例如 S02=130")
        label, frame = item.split("=", 1)
        label = label.strip()
        if not frame.strip().isdigit():
            raise UsageError(f"{option} 的值「{item}」不合规：帧号必须是非负整数")
        result.setdefault(label, []).append(int(frame))
    return result
