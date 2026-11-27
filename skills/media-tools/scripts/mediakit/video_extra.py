"""视频扩展工具：审片轻量切片、精准抽帧与切点跳变对照、全片综合体检（码率暴涨/长GOP/播放兼容/真死帧/音轨健康）、无损封装。

所有功能均为确定性算法，只依赖 ffmpeg、ffprobe、Pillow 与 numpy。
所有写出均通过 outputs.py 严格执行“只写新文件 + 临时文件核验后落盘”。
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import av, images
from .errors import EnvError, StateError, UsageError
from .outputs import IMAGE_EXT, LOSSLESS_IMAGE, TempOutput, commit_all, require_distinct, require_input, require_new_output

_PREFIX_BAD = re.compile(r"[\\/:*?\"<>|\s]")
_SHOWINFO_PTS = re.compile(r"pts_time:([-0-9.]+)")


# ---------- 共用辅助 ----------


def _parse_frac(raw: str | None) -> float:
    if not raw or raw == "0/0":
        return 0.0
    try:
        val = Fraction(raw)
        return float(val) if val.denominator else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def _exact_stream_duration(path: Path, stream_spec: str) -> float | None:
    """读取单条流的真实时长；容器流头缺失 duration（如 MKV）时回退扫描该流末包时间戳。"""
    info = av.probe(path, count_frames=False)
    kind = "video" if stream_spec.startswith("v") else "audio"
    stream = av._video_stream(info) if kind == "video" else av._audio_stream(info)
    if stream is None:
        return None
    if stream.get("duration") is not None:
        try:
            return round(float(stream["duration"]), 3)
        except (TypeError, ValueError):
            pass
    # MKV 等容器不在流头存 duration，用包头精确读取首尾包时间差（无需解码像素/采样）
    args = [
        av._tool("ffprobe"), "-v", "error", "-select_streams", stream_spec,
        "-show_entries", "packet=pts_time,dts_time,duration_time",
        "-print_format", "json", str(path),
    ]
    stdout, _ = av._run(args, f"读取 {path.name}({stream_spec}) 流时长")
    try:
        packets = json.loads(stdout).get("packets", [])
    except json.JSONDecodeError:
        return None
    if not packets:
        return None
    first_t = None
    last_end = 0.0
    for pkt in packets:
        raw_t = pkt.get("pts_time")
        if raw_t is None or raw_t == "N/A":
            raw_t = pkt.get("dts_time")
        if raw_t is None or raw_t == "N/A":
            continue
        t_val = float(raw_t)
        d_raw = pkt.get("duration_time")
        d_val = float(d_raw) if (d_raw is not None and d_raw != "N/A") else 0.0
        if first_t is None:
            first_t = t_val
        last_end = max(last_end, t_val + d_val)
    if first_t is None:
        return None
    return round(max(0.0, last_end - min(0.0, first_t)), 3)


def _check_mp4_faststart(path: Path) -> bool | None:
    """检查 MP4/MOV 容器是否已 faststart（moov 位于 mdat 之前）。非 MP4/MOV 返回 None。"""
    if path.suffix.lower() not in {".mp4", ".mov", ".m4v"}:
        return None
    moov_pos = None
    mdat_pos = None
    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            pos = 0
            while pos + 8 <= file_size:
                fh.seek(pos)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size, box_type = struct.unpack(">I4s", header)
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                elif size == 0:
                    size = file_size - pos
                if size < 8:
                    break
                if box_type == b"moov" and moov_pos is None:
                    moov_pos = pos
                elif box_type == b"mdat" and mdat_pos is None:
                    mdat_pos = pos
                if moov_pos is not None and mdat_pos is not None:
                    break
                pos += size
    except OSError:
        return None
    if moov_pos is None or mdat_pos is None:
        return None
    return moov_pos < mdat_pos


def _fast_video_meta(path: Path) -> dict:
    """不逐帧解码的快速视频元信息，含编码兼容性关键字段。"""
    info = av.probe(path, count_frames=False)
    video = av._video_stream(info)
    if video is None:
        raise StateError(f"{path.name} 里没有视频流")
    r_fps_raw = video.get("r_frame_rate", "0/1")
    avg_fps_raw = video.get("avg_frame_rate", "0/1")
    r_fps = _parse_frac(r_fps_raw)
    avg_fps = _parse_frac(avg_fps_raw)
    audio = av._audio_stream(info)
    fmt_dur = float(info.get("format", {}).get("duration", 0) or 0)
    vid_dur = float(video.get("duration") or fmt_dur)
    aud_dur = None
    if audio is not None and audio.get("duration") is not None:
        aud_dur = float(audio["duration"])
    nb_frames = int(video["nb_frames"]) if str(video.get("nb_frames", "")).isdigit() else None
    is_vfr = (r_fps > 0 and avg_fps > 0 and abs(r_fps - avg_fps) / max(r_fps, avg_fps) > 0.02)
    return {
        "宽": int(video["width"]),
        "高": int(video["height"]),
        "帧率": r_fps,
        "平均帧率": round(avg_fps, 3),
        "帧率分数": str(Fraction(r_fps_raw)) if r_fps else "0",
        "疑似VFR": is_vfr,
        "像素格式": video.get("pix_fmt"),
        "时长": round(fmt_dur, 3),
        "视频流时长": round(vid_dur, 3),
        "帧数估算": nb_frames if nb_frames is not None else (int(round(vid_dur * (avg_fps or r_fps))) if (avg_fps or r_fps) else 0),
        "视频编码": video.get("codec_name"),
        "faststart": _check_mp4_faststart(path),
        "音轨": None if audio is None else {
            "编码": audio.get("codec_name"),
            "采样率": int(audio.get("sample_rate", 0)),
            "声道": int(audio.get("channels", 0)),
            "时长": None if aud_dur is None else round(aud_dur, 3),
        },
    }


def _find_drawtext_font() -> str | None:
    """查找可供 ffmpeg drawtext 使用的等宽或清晰字体文件。"""
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def _escape_ffmpeg_path(path_str: str) -> str:
    """转义供 ffmpeg drawtext fontfile 使用的跨平台路径（尤其是 Windows 盘符冒号）。"""
    return path_str.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _parse_spans(text: str) -> list[tuple[float, float]]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise UsageError("--spans 不能为空，格式为「起点秒:时长秒」，多个用逗号分隔，例如 62:22,134:11")
    spans: list[tuple[float, float]] = []
    for item in parts:
        pieces = item.split(":")
        if len(pieces) != 2:
            raise UsageError(f"--spans 项「{item}」不合规：应为「起点秒:时长秒」，例如 62:22")
        try:
            s, d = float(pieces[0]), float(pieces[1])
        except ValueError as err:
            raise UsageError(f"--spans 项「{item}」里的数值无效") from err
        if s < 0 or d <= 0:
            raise UsageError(f"--spans 项「{item}」不合规：起点不能小于 0，时长必须大于 0")
        spans.append((s, d))
    return spans


def _parse_floats(text: str, label: str) -> list[float]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise UsageError(f"{label} 不能为空，请给出逗号分隔的秒数")
    vals: list[float] = []
    for p in parts:
        try:
            v = float(p)
        except ValueError as err:
            raise UsageError(f"{label} 中的「{p}」不是有效数字") from err
        if v < 0:
            raise UsageError(f"{label} 中的时间不能小于 0")
        vals.append(v)
    return vals


def _parse_frame_list(text: str, label: str) -> list[int]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise UsageError(f"{label} 不能为空，请给出逗号分隔的帧号")
    vals: list[int] = []
    for p in parts:
        if not re.fullmatch(r"\d+", p):
            raise UsageError(f"{label} 中的「{p}」不是非负整数帧号")
        vals.append(int(p))
    return vals


def _parse_roi(text: str) -> tuple[float, float, float, float]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise UsageError(f"--roi「{text}」不合规：应为 4 个相对比例数值 x,y,w,h，例如 0,0.08,1,0.76")
    try:
        x, y, w, h = (float(p) for p in parts)
    except ValueError as err:
        raise UsageError(f"--roi「{text}」里包含非数字") from err
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 1.0001 or y + h > 1.0001:
        raise UsageError(f"--roi「{text}」超出 0..1 归一化范围")
    return x, y, w, h


def _fmt_tc(sec: float) -> str:
    m, s = divmod(max(0.0, sec), 60.0)
    return f"{int(m):02d}:{s:05.2f}"


def collect_runs(mask: np.ndarray, step_sec: float, min_sec: float, max_end: float | None = None) -> list[dict]:
    """公共区间归并工具：将布尔序列中连续 True 且时长 >= min_sec 的区间汇总。"""
    spans: list[dict] = []
    start_i = None
    for i, flag in enumerate(mask):
        if flag and start_i is None:
            start_i = i
        elif not flag and start_i is not None:
            dur = (i - start_i) * step_sec
            if dur >= min_sec:
                end_s = i * step_sec if max_end is None else min(max_end, i * step_sec)
                spans.append({"起秒": round(start_i * step_sec, 2), "止秒": round(end_s, 2), "时长秒": round(dur, 2)})
            start_i = None
    if start_i is not None:
        dur = (len(mask) - start_i) * step_sec
        if dur >= min_sec:
            end_s = len(mask) * step_sec if max_end is None else min(max_end, len(mask) * step_sec)
            spans.append({"起秒": round(start_i * step_sec, 2), "止秒": round(end_s, 2), "时长秒": round(dur, 2)})
    return spans


# ---------- 1. 审片轻量切片 review-clip ----------


def review_clip(
    input_path: str,
    output: str | None,
    start: float | None,
    duration: float | None,
    spans_text: str | None,
    out_dir: str | None,
    prefix: str | None,
    height: int,
    fps: int,
    crf: int,
    burn_tc: bool,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """快速切出轻量带音轨审片视频，供多模态直接观看核验节奏、动效与声音。"""
    if height < 120 or height > 2160:
        raise UsageError("--height 必须在 120 到 2160 之间")
    if fps < 1 or fps > 120:
        raise UsageError("--fps 必须在 1 到 120 之间")
    if crf < 12 or crf > 35:
        raise UsageError("--crf 必须在 12 到 35 之间")

    single_mode = any(v is not None for v in (output, start, duration))
    batch_mode = any(v is not None for v in (spans_text, out_dir, prefix))
    if single_mode and batch_mode:
        raise UsageError("单段模式（--output/--start/--duration）与批量模式（--spans/--out-dir/--prefix）不能混用")
    if not single_mode and not batch_mode:
        raise UsageError("请指定单段参数（--output、--start、--duration）或批量参数（--spans、--out-dir、--prefix）")

    source = require_input(input_path, "视频")
    meta = _fast_video_meta(source)
    src_dur = meta["时长"]
    src_fps = meta["帧率"] or 30.0
    target_h = max(2, (min(height, meta["高"]) // 2) * 2)
    target_fps = min(float(fps), src_fps)

    jobs: list[tuple[float, float, Path]] = []
    if single_mode:
        if output is None or start is None or duration is None:
            raise UsageError("单段模式必须同时给出 --output、--start 和 --duration")
        if start < 0 or duration <= 0:
            raise UsageError("--start 不能小于 0，--duration 必须大于 0")
        jobs.append((start, duration, require_new_output(output, av.VIDEO_EXT)))
    else:
        if not spans_text or not out_dir or not prefix:
            raise UsageError("批量模式必须同时给出 --spans、--out-dir 和 --prefix")
        if _PREFIX_BAD.search(prefix):
            raise UsageError("--prefix 不能为空，也不能含空格或路径符号")
        directory = Path(out_dir)
        if not directory.is_dir():
            raise StateError(f"输出目录不存在：{directory}")
        for idx, (s, d) in enumerate(_parse_spans(spans_text), start=1):
            jobs.append((s, d, require_new_output(directory / f"{prefix}-{idx:02d}.mp4", av.VIDEO_EXT)))
        require_distinct([j[2] for j in jobs])

    for s, d, _ in jobs:
        if s >= src_dur:
            raise StateError(f"起点 {s:.2f} 秒超出视频总时长 {src_dur:.3f} 秒")
        if s + d > src_dur + 0.08:
            raise StateError(f"区间 {s:.2f}..{s + d:.2f} 秒超出视频总时长 {src_dur:.3f} 秒")

    font_path = _find_drawtext_font() if burn_tc else None
    if burn_tc and not font_path:
        raise EnvError("找不到可用于烧录时码的系统字体")

    results = []
    if not dry_run:
        temps: list[TempOutput] = []
        try:
            for s, d, target in jobs:
                temp = TempOutput(target)
                temps.append(temp)
                vf_parts = [f"scale=-2:{target_h}"]
                if target_fps < src_fps - 0.01:
                    vf_parts.append(f"fps={target_fps:.3f}".rstrip("0").rstrip("."))
                if burn_tc and font_path:
                    ff_font = _escape_ffmpeg_path(font_path)
                    # 用 pts 偏移显示原视频绝对时码（HH:MM:SS.mmm），与播放器进度条直接对应
                    tc_txt = f"t=%{{pts\\:hms\\:{s:.3f}}}"
                    vf_parts.append(
                        f"drawtext=fontfile='{ff_font}':text='{tc_txt}':"
                        f"x=16:y=14:fontsize={max(18, target_h // 28)}:fontcolor=white:"
                        f"box=1:boxcolor=black@0.68:boxborderw=8"
                    )
                cmd = [
                    av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
                    "-ss", f"{s:.6f}", "-i", str(source), "-t", f"{d:.6f}",
                    "-vf", ",".join(vf_parts),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                ]
                if meta["音轨"] is not None:
                    cmd += ["-c:a", "aac", "-b:a", "128k"]
                else:
                    cmd += ["-an"]
                if target.suffix.lower() in {".mp4", ".mov"}:
                    cmd += ["-movflags", "+faststart"]
                av._run(cmd + [str(temp.path)], f"生成审片切片 {target.name}")

                written = _fast_video_meta(temp.path)
                if abs(written["时长"] - d) > 0.35:
                    raise StateError(f"核验不通过：{target.name} 实际时长 {written['时长']} 秒，预期 {d:.2f} 秒")
                results.append({
                    "起点秒": round(s, 3),
                    "时长秒": round(d, 3),
                    "实际时长秒": written["时长"],
                    "分辨率": f"{written['宽']}x{written['高']}",
                    "文件": target,
                })
            commit_all(temps)
        except Exception:
            for temp in temps:
                temp.discard()
            raise
    else:
        for s, d, target in jobs:
            results.append({"起点秒": round(s, 3), "时长秒": round(d, 3), "目标高": target_h, "文件": target})

    data = {
        "来源": meta,
        "烧录时码": burn_tc,
        "切片数": len(jobs),
        "切片": results,
        "输出": jobs[0][2] if single_mode else [j[2] for j in jobs],
    }
    lines = [
        f"生成 {len(jobs)} 段轻量审片切片（高 {target_h}px，帧率上限 {int(round(target_fps))}fps，CRF {crf}"
        + ("，已烧录原片绝对时码 HH:MM:SS.mmm" if burn_tc else "") + "）"
    ]
    for item in results:
        lines.append(f"  {Path(item['文件']).name}：原片 {item['起点秒']:.2f}s 起，长 {item['时长秒']:.2f}s")
    return data, lines


# ---------- 2. 精准抽帧与切点前后对照 frames ----------


def _grab_single_frame_at(path: Path, sec: float, width: int, height: int) -> Image.Image:
    """使用前置快速定位按秒抽取单帧 RGB 图像。"""
    args = [
        av._tool("ffmpeg"), "-nostdin", "-loglevel", "error",
        "-ss", f"{sec:.6f}", "-i", str(path), "-an",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    completed = subprocess.run(args, capture_output=True)
    if completed.returncode != 0:
        raise StateError(f"按秒抽帧失败（{sec:.3f}s）：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    expected = width * height * 3
    if len(completed.stdout) < expected:
        raise StateError(f"在 {sec:.3f}s 处未能解出完整画面，可能超出视频结尾")
    return Image.frombytes("RGB", (width, height), completed.stdout[:expected])


def _grab_cut_pair_verified(path: Path, cut_sec: float, fps: float, width: int, height: int) -> tuple[Image.Image, Image.Image, float, float]:
    """通过单次解码 + copyts/showinfo 实测每帧真实 PTS，严格定位跨过 cut_sec 的相邻两帧（兼容 VFR 与非零 start_time）。"""
    seek_t = max(0.0, cut_sec - 4.0 / max(fps, 1.0))
    args = [
        av._tool("ffmpeg"), "-nostdin", "-loglevel", "info",
        "-ss", f"{seek_t:.6f}", "-copyts", "-i", str(path), "-an",
        "-vf", "showinfo", "-frames:v", "10",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    completed = subprocess.run(args, capture_output=True)
    if completed.returncode != 0:
        raise StateError(f"切点抽帧失败（{cut_sec:.3f}s）：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    frame_bytes = width * height * 3
    n_avail = len(completed.stdout) // frame_bytes
    if n_avail < 2:
        raise StateError(f"在切点 {cut_sec:.3f}s 附近未能同时取出前后两帧，请确认未越界")

    err_txt = completed.stderr.decode("utf-8", "replace")
    pts_list = [float(m) for m in _SHOWINFO_PTS.findall(err_txt)][:n_avail]
    if len(pts_list) < 2:
        pts_list = [seek_t + i / max(fps, 1.0) for i in range(n_avail)]

    # 严格挑选跨越 cut_sec 的真实相邻帧对：pts[k] < cut_sec <= pts[k+1]
    pick = None
    for k in range(len(pts_list) - 1):
        if pts_list[k] < cut_sec - 1e-4 and pts_list[k + 1] >= cut_sec - 1e-4:
            pick = k
            break
    if pick is None:
        # 若切点紧邻最边缘，选 pts 距离 cut_sec 最近的相邻对（优先作为后帧）
        best_after = min(range(1, len(pts_list)), key=lambda i: abs(pts_list[i] - cut_sec))
        pick = best_after - 1

    im_prev = Image.frombytes("RGB", (width, height), completed.stdout[pick * frame_bytes : (pick + 1) * frame_bytes])
    im_curr = Image.frombytes("RGB", (width, height), completed.stdout[(pick + 1) * frame_bytes : (pick + 2) * frame_bytes])
    return im_prev, im_curr, pts_list[pick], pts_list[pick + 1]


def _make_labeled_strip(imgs: list[Image.Image], labels: list[str], tile_h: int) -> Image.Image:
    gap = 14
    font = images._find_font(None, max(16, tile_h // 22), need_cjk=True)
    label_h = max(24, tile_h // 22 + 12)
    scaled = []
    for im in imgs:
        w = max(1, round(im.width * tile_h / im.height))
        scaled.append(im.convert("RGB").resize((w, tile_h), Image.Resampling.LANCZOS))
    total_w = sum(im.width for im in scaled) + gap * (len(scaled) + 1)
    total_h = tile_h + label_h + gap * 2
    canvas = Image.new("RGB", (total_w, total_h), (30, 34, 42))
    draw = ImageDraw.Draw(canvas)
    x = gap
    for im, lb in zip(scaled, labels):
        draw.text((x, gap // 2 + 2), lb, fill=(245, 248, 252), font=font)
        canvas.paste(im, (x, gap + label_h))
        x += im.width + gap
    return canvas


def frames(
    input_path: str,
    at_text: str | None,
    frames_text: str | None,
    cut_at: float | None,
    cut_frame: int | None,
    output: str | None,
    out_dir: str | None,
    prefix: str | None,
    height: int,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """按秒或帧号精准抽帧，或对指定切点抽取真实相邻两帧并输出跳变集中区与热图。"""
    if height < 120 or height > 2160:
        raise UsageError("--height 必须在 120 到 2160 之间")
    modes = [
        name for name, v in (("--at", at_text), ("--frames", frames_text), ("--cut-at", cut_at), ("--cut-frame", cut_frame))
        if v is not None
    ]
    if len(modes) != 1:
        raise UsageError("抽帧方式必须四选一：--at、--frames、--cut-at、--cut-frame")
    if (out_dir is None) != (prefix is None):
        raise UsageError("--out-dir 和 --prefix 必须成对给出")
    if prefix is not None and _PREFIX_BAD.search(prefix):
        raise UsageError("--prefix 不能为空，也不能含空格或路径符号")

    source = require_input(input_path, "视频")
    out_sheet = require_new_output(output, IMAGE_EXT) if output else None
    directory = None
    if out_dir:
        directory = Path(out_dir)
        if not directory.is_dir():
            raise StateError(f"输出目录不存在：{directory}")

    is_cut_mode = cut_at is not None or cut_frame is not None
    if not is_cut_mode and out_sheet is None and directory is None:
        raise UsageError("抽帧模式必须指定 --output（单图或并排图）或 --out-dir 加 --prefix（逐张保存）")

    # 切点前后帧对照模式
    if is_cut_mode:
        if cut_at is not None:
            if cut_at <= 0:
                raise UsageError("--cut-at 必须大于 0（需要同时存在切点前 1 帧和后 1 帧）")
            meta = _fast_video_meta(source)
            fps = meta["平均帧率"] or meta["帧率"] or 30.0
            if cut_at >= meta["时长"] - 0.5 / fps:
                raise StateError(f"--cut-at {cut_at:.3f}s 过近或超出视频结尾 {meta['时长']:.3f}s")
            f_prev_est = max(0, int(round(cut_at * fps)) - 1)
            f_curr_est = f_prev_est + 1
            w, h = meta["宽"], meta["高"]
        else:
            if cut_frame < 1:
                raise UsageError("--cut-frame 必须不小于 1（需要存在前 1 帧）")
            facts = av.video_facts(source)
            if cut_frame >= facts["帧数"]:
                raise StateError(f"--cut-frame {cut_frame} 超出视频范围，视频共 {facts['帧数']} 帧")
            fps = facts["帧率"] or 30.0
            f_prev_est, f_curr_est = cut_frame - 1, cut_frame
            w, h = facts["宽"], facts["高"]

        dir_targets: list[Path] = []
        if directory and prefix:
            dir_targets = [
                require_new_output(directory / f"{prefix}-before.png", LOSSLESS_IMAGE),
                require_new_output(directory / f"{prefix}-after.png", LOSSLESS_IMAGE),
                require_new_output(directory / f"{prefix}-diff.png", LOSSLESS_IMAGE),
            ]
        data: dict = {
            "模式": "切点前后帧对照",
            "前帧秒": round(f_prev_est / fps, 3),
            "后帧秒": round(f_curr_est / fps, 3),
        }
        if cut_frame is not None:
            data["前帧"] = f_prev_est
            data["后帧"] = f_curr_est
        if out_sheet and dir_targets:
            data["输出"] = out_sheet
            data["分图输出"] = dir_targets
        elif out_sheet:
            data["输出"] = out_sheet
        elif dir_targets:
            data["输出"] = dir_targets

        if dry_run:
            lines = [f"将对比切点前后两帧（目标约 {f_prev_est / fps:.3f}s → {f_curr_est / fps:.3f}s）"]
            return data, lines

        if cut_at is not None:
            im_prev, im_curr, t_prev, t_curr = _grab_cut_pair_verified(source, cut_at, fps, w, h)
            lb_prev = f"切点前 ({t_prev:.3f}s)"
            lb_curr = f"切点后 ({t_curr:.3f}s)"
            data["前帧秒"] = round(t_prev, 4)
            data["后帧秒"] = round(t_curr, 4)
        else:
            raws = av._grab_frames(source, [f_prev_est, f_curr_est], w, h)
            im_prev = Image.frombytes("RGB", (w, h), raws[0])
            im_curr = Image.frombytes("RGB", (w, h), raws[1])
            t_prev, t_curr = f_prev_est / fps, f_curr_est / fps
            lb_prev = f"切点前 f={f_prev_est} ({t_prev:.3f}s)"
            lb_curr = f"切点后 f={f_curr_est} ({t_curr:.3f}s)"

        arr_a, arr_b = images._array(im_prev), images._array(im_curr)
        metrics = images.compare_arrays(arr_a, arr_b, None, 2)["全图"]
        per_px = np.abs(arr_a[..., :3] - arr_b[..., :3]).max(axis=-1).astype(np.float32)

        # 计算显著变化集中区（diff > 15），帮助 AGENT 立刻判断是“整屏换场”还是“局部组件位置跳变”
        sig_mask = per_px > 15.0
        sig_ratio = float(sig_mask.mean())
        change_box = None
        if sig_mask.any():
            ys, xs = np.where(sig_mask)
            change_box = f"{int(xs.min())},{int(ys.min())},{int(xs.max() - xs.min() + 1)},{int(ys.max() - ys.min() + 1)}"

        peak = float(per_px.max())
        norm = (per_px / peak) if peak > 0 else np.zeros_like(per_px)
        heat = np.zeros((h, w, 3), dtype=np.uint8)
        heat[..., 0] = np.clip(norm * 255.0 * 1.4, 0, 255).astype(np.uint8)
        heat[..., 1] = np.clip((norm - 0.35) * 255.0 * 1.6, 0, 255).astype(np.uint8)
        heat[..., 2] = np.clip((1.0 - norm) * 28.0, 0, 255).astype(np.uint8)
        im_heat = Image.fromarray(heat, "RGB")

        data["逐像素对比"] = metrics
        data["显著变化占比_gt15"] = round(sig_ratio, 4)
        data["变化集中区"] = change_box
        lines = [
            f"切点前后帧对照：{lb_prev} → {lb_curr}（帧间隔 {(t_curr - t_prev) * 1000:.1f}ms）",
            f"像素变化：平均误差 {metrics['平均误差']}，最大误差 {metrics['最大误差']}，"
            f"显著变化占比 {sig_ratio:.2%}（差>15），PSNR {metrics['PSNR']}",
        ]
        if change_box:
            lines.append(f"显著变化集中区（x,y,宽,高）：{change_box}")

        if out_sheet:
            strip = _make_labeled_strip(
                [im_prev, im_curr, im_heat],
                [lb_prev, lb_curr, f"差异热图 (均差 {metrics['平均误差']:.1f})"],
                min(height, h),
            )
            images._write(strip, out_sheet)
        if dir_targets:
            temps = [TempOutput(t) for t in dir_targets]
            try:
                for img_obj, temp in zip((im_prev, im_curr, im_heat), temps):
                    images._save(img_obj, temp.path)
                commit_all(temps)
            except Exception:
                for temp in temps:
                    temp.discard()
                raise
        return data, lines

    # 普通精准抽帧模式（--at 或 --frames）
    extracted_meta: list[tuple[int, float]] = []
    if at_text is not None:
        times = _parse_floats(at_text, "--at")
        meta = _fast_video_meta(source)
        fps = meta["平均帧率"] or meta["帧率"] or 30.0
        w, h = meta["宽"], meta["高"]
        for t_s in times:
            if t_s > meta["时长"] + 0.02:
                raise StateError(f"--at 时间 {t_s:.3f}s 超出视频总时长 {meta['时长']:.3f}s")
            extracted_meta.append((int(round(t_s * fps)), t_s))
    else:
        f_nums = _parse_frame_list(frames_text or "", "--frames")
        facts = av.video_facts(source)
        fps = facts["帧率"] or 30.0
        w, h = facts["宽"], facts["高"]
        for fn in f_nums:
            if fn >= facts["帧数"]:
                raise StateError(f"--frames 中的帧号 {fn} 超出视频范围（共 {facts['帧数']} 帧）")
            extracted_meta.append((fn, fn / fps))

    dir_files: list[Path] = []
    if directory and prefix:
        for idx, (fn, _) in enumerate(extracted_meta, start=1):
            dir_files.append(require_new_output(directory / f"{prefix}-{idx:02d}-f{fn}.png", LOSSLESS_IMAGE))
        require_distinct(dir_files)

    data = {
        "模式": "按秒抽帧" if at_text is not None else "按帧号抽帧",
        "抽帧数": len(extracted_meta),
        "帧清单": [{"帧号": fn, "秒": round(ts, 3)} for fn, ts in extracted_meta],
    }
    if out_sheet and dir_files:
        data["输出"] = out_sheet
        data["分图输出"] = dir_files
    elif out_sheet:
        data["输出"] = out_sheet
    elif dir_files:
        data["输出"] = dir_files
    lines = [f"抽取 {len(extracted_meta)} 帧：" + "、".join(f"f={fn}({ts:.2f}s)" for fn, ts in extracted_meta)]
    if dry_run:
        return data, lines

    if at_text is not None:
        imgs = [_grab_single_frame_at(source, ts, w, h) for _, ts in extracted_meta]
    else:
        wanted = sorted({fn for fn, _ in extracted_meta})
        raw_map = dict(zip(wanted, av._grab_frames(source, wanted, w, h)))
        imgs = [Image.frombytes("RGB", (w, h), raw_map[fn]) for fn, _ in extracted_meta]

    if out_sheet:
        if len(imgs) == 1:
            images._write(imgs[0], out_sheet)
        else:
            strip = _make_labeled_strip(
                imgs,
                [f"#{i + 1} f={fn} ({ts:.2f}s)" for i, (fn, ts) in enumerate(extracted_meta)],
                min(height, h),
            )
            images._write(strip, out_sheet)
    if dir_files:
        temps = [TempOutput(t) for t in dir_files]
        try:
            for img_obj, temp in zip(imgs, temps):
                images._save(img_obj, temp.path)
            commit_all(temps)
        except Exception:
            for temp in temps:
                temp.discard()
            raise
    return data, lines


# ---------- 3. 全片通用体检 audit（滑窗码率暴涨 + 长GOP + 播放兼容 + 真死帧 + 音轨健康） ----------


def _probe_video_bitrate_and_gop(
    path: Path,
    duration: float,
    window_s: float,
    limit_mbps: float,
    spike_ratio: float,
    max_gop_s: float,
) -> tuple[dict, np.ndarray, float]:
    """用 ffprobe 按解码序 DTS 读取压缩包头，以滑动窗口统计码率暴涨与 GOP 间隔，根治跨整秒漏检与尾窗误报。"""
    args = [
        av._tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "packet=dts_time,pts_time,size,flags",
        "-print_format", "json", str(path),
    ]
    stdout, _ = av._run(args, f"扫描 {path.name} 的视频码率包分布")
    try:
        packets = json.loads(stdout).get("packets", [])
    except json.JSONDecodeError as err:
        raise StateError(f"无法解析 {path.name} 的码率包信息") from err
    if not packets:
        raise StateError(f"{path.name} 未读取到任何视频数据包，文件可能已损坏")

    # 细粒度子桶（步长 <= 0.25s），再做精确窗宽滑动求和
    k_sub = max(1, min(4, int(round(window_s / 0.25)))) if window_s >= 0.5 else 1
    sub_step = window_s / k_sub
    eff_dur = max(duration, sub_step)
    n_sub = max(1, int(math.ceil(eff_dur / sub_step)))
    sub_bytes = np.zeros(n_sub, dtype=np.float64)
    key_times: list[float] = []

    for idx, pkt in enumerate(packets):
        # 播放器 VBV 缓冲按解码序 DTS 进流，缺失时回退 PTS
        raw_t = pkt.get("dts_time")
        if raw_t is None or raw_t == "N/A":
            raw_t = pkt.get("pts_time")
        t_val = float(raw_t) if (raw_t is not None and raw_t != "N/A") else (idx * eff_dur / len(packets))
        size_b = int(pkt.get("size") or 0)
        s_idx = min(n_sub - 1, max(0, int(t_val / sub_step)))
        sub_bytes[s_idx] += size_b
        if "K" in str(pkt.get("flags", "")):
            pts_raw = pkt.get("pts_time")
            kt = float(pts_raw) if (pts_raw is not None and pts_raw != "N/A") else t_val
            key_times.append(max(0.0, kt))

    total_bytes = float(sub_bytes.sum())
    avg_mbps = (total_bytes * 8.0) / (max(duration, 1e-6) * 1_000_000.0)

    # 仅在完整窗宽上滑窗（防止尾端残余几帧被人为放大），短片不足一窗时按全长算
    if n_sub >= k_sub:
        cs = np.concatenate([[0.0], np.cumsum(sub_bytes)])
        win_bytes = cs[k_sub:] - cs[:-k_sub]
        slide_mbps = (win_bytes * 8.0) / (window_s * 1_000_000.0)
    else:
        slide_mbps = np.array([avg_mbps], dtype=np.float64)

    p95_mbps = float(np.percentile(slide_mbps, 95))
    peak_idx = int(np.argmax(slide_mbps))
    peak_mbps = float(slide_mbps[peak_idx])
    peak_ratio = round(peak_mbps / avg_mbps, 2) if avg_mbps > 1e-6 else 0.0

    # 绝对阈值 OR（相对均值超倍数且 >= 12 Mbps，避免 1080p60 正常 8Mbps 转场误报）
    rel_floor = max(12.0, avg_mbps * spike_ratio)
    hit_abs = slide_mbps >= limit_mbps
    hit_rel = (avg_mbps > 0) & (slide_mbps >= rel_floor)
    hit_any = hit_abs | hit_rel

    spikes: list[dict] = []
    cur_s = None
    for i, flag in enumerate(hit_any):
        if flag and cur_s is None:
            cur_s = i
        elif not flag and cur_s is not None:
            seg_mbps = slide_mbps[cur_s:i]
            reasons = []
            if bool(hit_abs[cur_s:i].any()):
                reasons.append(f"超过绝对阈值 {limit_mbps:.1f}Mbps")
            if bool(hit_rel[cur_s:i].any()):
                reasons.append(f"超过均值 {spike_ratio:.1f} 倍")
            pk = float(seg_mbps.max())
            spikes.append({
                "起秒": round(cur_s * sub_step, 2),
                "止秒": round(min(duration, (i - 1) * sub_step + window_s), 2),
                "峰值Mbps": round(pk, 2),
                "均值倍数": round(pk / avg_mbps, 2) if avg_mbps > 1e-6 else 0.0,
                "原因": "、".join(reasons),
            })
            cur_s = None
    if cur_s is not None:
        seg_mbps = slide_mbps[cur_s:]
        reasons = []
        if bool(hit_abs[cur_s:].any()):
            reasons.append(f"超过绝对阈值 {limit_mbps:.1f}Mbps")
        if bool(hit_rel[cur_s:].any()):
            reasons.append(f"超过均值 {spike_ratio:.1f} 倍")
        pk = float(seg_mbps.max())
        spikes.append({
            "起秒": round(cur_s * sub_step, 2),
            "止秒": round(duration, 2),
            "峰值Mbps": round(pk, 2),
            "均值倍数": round(pk / avg_mbps, 2) if avg_mbps > 1e-6 else 0.0,
            "原因": "、".join(reasons),
        })

    # 关键帧 GOP 间隔体检
    key_times_sorted = sorted(key_times)
    long_gops: list[dict] = []
    max_gop = 0.0
    if key_times_sorted:
        edges = key_times_sorted + [duration]
        for a, b in zip(edges[:-1], edges[1:]):
            gap = b - a
            if gap > max_gop:
                max_gop = gap
            if gap > max_gop_s:
                long_gops.append({"起秒": round(a, 2), "止秒": round(b, 2), "间隔秒": round(gap, 2)})

    report = {
        "窗口秒": window_s,
        "滑动步长秒": round(sub_step, 3),
        "总视频包数": len(packets),
        "平均码率_Mbps": round(avg_mbps, 2),
        "P95码率_Mbps": round(p95_mbps, 2),
        "峰值码率_Mbps": round(peak_mbps, 2),
        "峰值时刻_秒": round(peak_idx * sub_step, 2),
        "峰值均值比": peak_ratio,
        "码率暴涨区间": spikes,
        "最大关键帧间隔_秒": round(max_gop, 2),
        "长GOP区间": long_gops,
    }
    return report, slide_mbps, sub_step


def audit(
    input_path: str,
    sample_fps: float,
    roi_text: str,
    static_threshold: float,
    static_sec: float,
    bitrate_window: float,
    bitrate_limit: float,
    bitrate_spike_ratio: float,
    max_gop: float,
    sheet: str | None,
    no_audio_check: bool,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """全片综合体检：滑窗码率暴涨、长GOP、播放兼容性（yuv420p/faststart/VFR）、真卡死死帧、黑白闪、音轨响度与对齐。"""
    if not 0.5 <= sample_fps <= 15.0:
        raise UsageError("--sample-fps 必须在 0.5 到 15 之间")
    if not 0.0 <= static_threshold <= 255.0:
        raise UsageError("--static-threshold 必须在 0 到 255 之间")
    if static_sec <= 0:
        raise UsageError("--static-sec 必须大于 0")
    if bitrate_window <= 0 or bitrate_window > 30:
        raise UsageError("--bitrate-window 必须在 0 到 30 秒之间")
    if bitrate_limit <= 0:
        raise UsageError("--bitrate-limit 必须大于 0")
    if bitrate_spike_ratio < 1.2:
        raise UsageError("--bitrate-spike-ratio 不能小于 1.2")
    if max_gop <= 0:
        raise UsageError("--max-gop 必须大于 0")

    rx, ry, rw, rh = _parse_roi(roi_text)
    source = require_input(input_path, "视频")
    sheet_out = require_new_output(sheet, IMAGE_EXT) if sheet else None
    meta = _fast_video_meta(source)

    if dry_run:
        data = {"输入": source, "视频规格": meta, "采样帧率": sample_fps, "关注区ROI": roi_text, "码率告警阈值Mbps": bitrate_limit, "总览图": sheet_out}
        lines = [f"将体检 {source.name}（{meta['宽']}x{meta['高']}，{meta['时长']}s）：滑窗码率阈值 {bitrate_limit}Mbps / {bitrate_spike_ratio}x，真死帧阈值 {static_sec}s"]
        return data, lines

    # 1. 滑窗码率暴涨与 GOP 体检
    bitrate_rep, slide_mbps, sub_step = _probe_video_bitrate_and_gop(
        source, meta["时长"], bitrate_window, bitrate_limit, bitrate_spike_ratio, max_gop
    )

    # 2. 低分辨率抽样：区分“真卡死死帧（零区域变化）”与“低动态平静段（局部微动）”
    sw = 320
    sh = max(2, round(meta["高"] * sw / meta["宽"] / 2) * 2)
    cmd = [
        av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(source), "-an",
        "-vf", f"fps={sample_fps},scale={sw}:{sh}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    completed = subprocess.run(cmd, capture_output=True)
    if completed.returncode != 0:
        raise StateError(f"体检抽样失败：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    frame_bytes = sw * sh * 3
    n_frames = len(completed.stdout) // frame_bytes
    if n_frames == 0:
        raise StateError(f"未能从 {source.name} 读取任何画面帧")
    arr = np.frombuffer(completed.stdout[: n_frames * frame_bytes], dtype=np.uint8).reshape((n_frames, sh, sw, 3))

    x0, x1 = int(round(rx * sw)), max(int(round(rx * sw)) + 1, int(round((rx + rw) * sw)))
    y0, y1 = int(round(ry * sh)), max(int(round(ry * sh)) + 1, int(round((ry + rh) * sh)))
    roi_crop = arr[:, y0:y1, x0:x1, :].astype(np.float32)
    if n_frames > 1:
        abs_diff = np.abs(roi_crop[1:] - roi_crop[:-1])
        mean_diffs = np.mean(abs_diff, axis=(1, 2, 3))
        # 变化像素占比：任意通道差 > 6 的像素比例；< 0.05% 才视为整屏真正卡死
        changed_ratio = np.mean(np.max(abs_diff, axis=-1) > 6.0, axis=(1, 2))
    else:
        mean_diffs = np.zeros(1, dtype=np.float32)
        changed_ratio = np.zeros(1, dtype=np.float32)
    luma = np.mean(arr, axis=(1, 2, 3))

    step = 1.0 / sample_fps
    frozen_spans = collect_runs(changed_ratio < 0.0005, step, static_sec, meta["时长"])
    quiet_spans = collect_runs((mean_diffs < static_threshold) & (changed_ratio >= 0.0005), step, static_sec, meta["时长"])
    black_spans = collect_runs(luma < 10.0, step, step, meta["时长"])
    white_spans = collect_runs(luma > 250.0, step, step, meta["时长"])

    # 3. 播放兼容性体检（区分真正黑屏风险与全范围色差风险）
    compat_issues: list[str] = []
    pf = meta["像素格式"]
    if pf == "yuvj420p":
        compat_issues.append("像素格式为 yuvj420p（全范围旧标识），部分播放器可能出现灰阶/色差偏差，建议加 -color_range tv -pix_fmt yuv420p")
    elif pf and pf != "yuv420p":
        compat_issues.append(f"像素格式为 {pf}（非 yuv420p），部分浏览器/手机播放器会黑屏，建议加 -pix_fmt yuv420p")
    if meta["宽"] % 2 or meta["高"] % 2:
        compat_issues.append(f"分辨率 {meta['宽']}x{meta['高']} 含奇数边，部分解码器不兼容")
    if meta["faststart"] is False:
        compat_issues.append("MP4/MOV 索引头（moov）位于文件末尾，网页播放需下载完才起播，建议封装加 -movflags +faststart")
    if meta["疑似VFR"]:
        compat_issues.append(f"疑似可变帧率 VFR（标称 {meta['帧率']:.2f}fps，实均 {meta['平均帧率']:.2f}fps），剪辑或同步字幕易漂移")

    # 4. 音轨健康体检（响度、真峰值削顶、真实音画时长差）
    audio_health: dict | None = None
    av_drift = None
    if meta["音轨"] is not None:
        v_len = _exact_stream_duration(source, "v:0") or meta["视频流时长"]
        a_len = _exact_stream_duration(source, "a:0")
        if a_len is not None:
            av_drift = round(abs(v_len - a_len), 3)
        if not no_audio_check:
            loud = av._public_loudness(av._loudness(source))
            audio_health = loud

    # 5. 风险告警汇总（只报真实高危风险，不把正常微动平静段混进告警）
    warnings: list[str] = []
    if bitrate_rep["码率暴涨区间"]:
        top_sp = max(bitrate_rep["码率暴涨区间"], key=lambda x: x["峰值Mbps"])
        warnings.append(
            f"检测到 {len(bitrate_rep['码率暴涨区间'])} 处码率暴涨（最高 {top_sp['峰值Mbps']}Mbps @ {top_sp['起秒']}~{top_sp['止秒']}s，"
            f"均值 {bitrate_rep['平均码率_Mbps']}Mbps），建议用 video deliver 限流重编防卡顿"
        )
    if bitrate_rep["长GOP区间"]:
        warnings.append(f"检测到 {len(bitrate_rep['长GOP区间'])} 处超长关键帧间隔（最大 {bitrate_rep['最大关键帧间隔_秒']}s），可能造成拖动卡顿")
    warnings.extend(compat_issues)
    if black_spans:
        warnings.append(f"检测到 {len(black_spans)} 处疑似纯黑画面（首处 {black_spans[0]['起秒']}s）")
    if white_spans:
        warnings.append(f"检测到 {len(white_spans)} 处疑似纯白闪帧（首处 {white_spans[0]['起秒']}s）")
    if frozen_spans:
        warnings.append(f"检测到 {len(frozen_spans)} 处整屏真卡死/无变化死帧（最长 {max(s['时长秒'] for s in frozen_spans):.2f}s，首处 {frozen_spans[0]['起秒']}s）")
    if av_drift is not None and av_drift > 0.25:
        warnings.append(f"音画时长相差 {av_drift:.3f}s，建议用 video mux 检查对齐")
    if audio_health is not None:
        lufs = audio_health["综合响度"]
        tp = audio_health["真峰值"]
        if math.isfinite(lufs):
            if lufs < -45.0:
                warnings.append(f"音轨几乎无声（{lufs:.1f} LUFS），请检查是否漏混音或静音")
            elif lufs < -24.0:
                warnings.append(f"音轨整体偏轻（{lufs:.1f} LUFS），建议用 audio loudnorm 统一至 -16 LUFS")
            elif lufs > -10.0:
                warnings.append(f"音轨整体过响（{lufs:.1f} LUFS），易造成播放炸耳，建议降至 -16 LUFS")
        if math.isfinite(tp) and tp > -0.5:
            warnings.append(f"音轨真峰值偏高（{tp:.2f} dBTP > -0.5），存在播放削顶失真风险")

    # 6. 可选 4x6 全片体检总览图
    if sheet_out:
        cols, rows = 4, 6
        tw = 420
        th = max(2, round(sh * tw / sw / 2) * 2)
        gap, label_h = 10, 26
        canvas = Image.new("RGB", (cols * tw + (cols + 1) * gap, rows * (th + label_h + gap) + gap), (242, 246, 252))
        draw = ImageDraw.Draw(canvas)
        font = images._find_font(None, 15, need_cjk=False)
        picks = np.linspace(0, max(0, n_frames - 1), cols * rows, dtype=int)
        for pos, fi in enumerate(picks):
            r, c = divmod(pos, cols)
            px = gap + c * (tw + gap)
            py = gap + r * (th + label_h + gap)
            tile = Image.fromarray(arr[fi]).resize((tw, th), Image.Resampling.LANCZOS)
            t_sec = fi / sample_fps
            m_val = float(mean_diffs[min(fi, len(mean_diffs) - 1)])
            s_idx = min(len(slide_mbps) - 1, max(0, int(t_sec / sub_step)))
            br = float(slide_mbps[s_idx])
            is_spike = br >= bitrate_limit or (bitrate_rep["平均码率_Mbps"] > 0 and br >= max(12.0, bitrate_rep["平均码率_Mbps"] * bitrate_spike_ratio))
            txt_color = (200, 25, 40) if is_spike else (20, 28, 43)
            draw.text((px + 2, py + 4), f"#{pos + 1:02d} {_fmt_tc(t_sec)} M={m_val:.1f} Y={luma[fi]:.0f} {br:.1f}Mbps", fill=txt_color, font=font)
            canvas.paste(tile, (px, py + label_h))
        images._write(canvas, sheet_out)

    data = {
        "视频规格": meta,
        "播放兼容问题": compat_issues,
        "码率与GOP": bitrate_rep,
        "动态与画面": {
            "采样帧数": n_frames,
            "采样帧率": sample_fps,
            "关注区ROI": roi_text,
            "平均动态值": round(float(np.mean(mean_diffs)), 3),
            "明亮帧占比": round(float(np.mean(luma > 185.0)), 4),
            "最低亮度": round(float(np.min(luma)), 1),
            "最高亮度": round(float(np.max(luma)), 1),
            "真死帧区间": frozen_spans,
            "低动态平静段": quiet_spans,
            "纯黑区间": black_spans,
            "纯白闪区间": white_spans,
        },
        "音轨健康": audio_health,
        "音画时长差_秒": av_drift,
        "风险项数量": len(warnings),
        "风险摘要": warnings,
    }
    if sheet_out:
        data["输出"] = sheet_out

    lines = [
        f"{source.name}：{meta['宽']}x{meta['高']}，{meta['帧率分数']}fps，{meta['时长']}s，"
        f"编码 {meta['视频编码']}/{meta['像素格式']}"
        + ("" if meta["faststart"] is None else ("，faststart ✓" if meta["faststart"] else "，未 faststart ✕")),
        f"码率体检（滑窗 {bitrate_window}s）：均值 {bitrate_rep['平均码率_Mbps']}Mbps，P95 {bitrate_rep['P95码率_Mbps']}Mbps，"
        f"峰值 {bitrate_rep['峰值码率_Mbps']}Mbps（@{bitrate_rep['峰值时刻_秒']}s，{bitrate_rep['峰值均值比']}x），"
        f"最大关键帧间隔 {bitrate_rep['最大关键帧间隔_秒']}s",
        f"动态体检：平均动态 {data['动态与画面']['平均动态值']}，明亮帧 {data['动态与画面']['明亮帧占比']:.1%}，"
        f"真死帧 {len(frozen_spans)} 处（另低动态微动段 {len(quiet_spans)} 处），黑帧 {len(black_spans)} 处，白闪 {len(white_spans)} 处",
    ]
    if audio_health is not None:
        lines.append(
            f"音轨体检：综合响度 {audio_health['综合响度']} LUFS，真峰值 {audio_health['真峰值']} dBTP，"
            f"LRA {audio_health['响度范围LRA']} LU" + (f"，音画差 {av_drift:.3f}s" if av_drift is not None else "")
        )
    if warnings:
        lines.append(f"告警（{len(warnings)} 项）：")
        lines += [f"  - {w}" for w in warnings]
    else:
        lines.append("体检通过：码率平稳、播放兼容、无真死帧黑闪，音轨健康")
    return data, lines


# ---------- 4. 无损音画封装 mux ----------


def mux(
    video_path: str,
    audio_path: str,
    output: str,
    max_drift: float,
    align: str,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """视频轨无损复制、音轨合流，封装前后均读取单条流真实时长（兼容 MKV），严格核验对齐。"""
    if max_drift <= 0:
        raise UsageError("--max-drift 必须大于 0")
    if align not in ("strict", "trim-audio", "pad-audio", "auto"):
        raise UsageError("--align 只能是 strict、trim-audio、pad-audio 或 auto")

    v_src = require_input(video_path, "视频")
    a_src = require_input(audio_path, "音频")
    out = require_new_output(output, av.VIDEO_EXT)
    v_meta = _fast_video_meta(v_src)
    a_meta = av.audio_facts(a_src)

    # 读取各自单条流的真实时长（避免 MKV 缺 duration 或视频容器音画不等长导致误判）
    v_dur = _exact_stream_duration(v_src, "v:0") or v_meta["视频流时长"]
    a_dur = _exact_stream_duration(a_src, "a:0") or a_meta["时长"]
    drift = round(abs(v_dur - a_dur), 3)

    if align == "strict" and drift > max_drift:
        raise StateError(
            f"音画时长相差 {drift:.3f}s（视频 {v_dur:.3f}s，音频 {a_dur:.3f}s），超过容差 {max_drift:.3f}s。"
            f"可改用 --align auto、trim-audio 或 pad-audio"
        )
    if align == "trim-audio" and a_dur < v_dur - max_drift:
        raise StateError(
            f"音频（{a_dur:.3f}s）短于视频（{v_dur:.3f}s）达 {v_dur - a_dur:.3f}s，--align trim-audio 无法拉长音频，"
            f"请改用 --align pad-audio 或 --align auto"
        )
    if align == "pad-audio" and a_dur > v_dur + max_drift:
        raise StateError(
            f"音频（{a_dur:.3f}s）长于视频（{v_dur:.3f}s）达 {a_dur - v_dur:.3f}s，--align pad-audio 仅用于补短音频，"
            f"请改用 --align trim-audio 或 --align auto"
        )

    data = {
        "视频": v_meta,
        "音频": a_meta,
        "视频流真实时长_秒": v_dur,
        "音频流真实时长_秒": a_dur,
        "对齐方式": align,
        "原始时长差_秒": drift,
        "输出": out,
    }
    lines = [f"封装 {v_src.name}（{v_dur:.3f}s）+ {a_src.name}（{a_dur:.3f}s），模式 {align}，原始时长差 {drift:.3f}s"]
    if dry_run:
        return data, lines

    af_chain = []
    if align == "trim-audio":
        af_chain.append(f"atrim=end={v_dur:.6f},asetpts=PTS-STARTPTS")
    elif align in ("pad-audio", "auto"):
        af_chain.append(f"apad,atrim=end={v_dur:.6f},asetpts=PTS-STARTPTS")

    cmd = [
        av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
        "-i", str(v_src), "-i", str(a_src),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
    ]
    if af_chain:
        cmd += ["-af", ",".join(af_chain)]
    cmd += [*av.AUDIO_CODEC]
    if out.suffix.lower() in {".mp4", ".mov"}:
        cmd += ["-movflags", "+faststart"]

    temp = TempOutput(out)
    try:
        av._run(cmd + [str(temp.path)], "封装音画")
        written_v = _exact_stream_duration(temp.path, "v:0")
        written_a = _exact_stream_duration(temp.path, "a:0")
        if written_v is None or written_a is None:
            raise StateError("核验不通过：封装后未能读取视频或音轨真实时长，没有写出结果")
        out_drift = round(abs(written_v - written_a), 3)
        if out_drift > max_drift + 0.12:
            raise StateError(f"核验不通过：封装后音画时长相差 {out_drift:.3f}s（视频 {written_v}s，音频 {written_a}s），没有写出结果")
        temp.commit()
    finally:
        temp.discard()

    data["封装后时长差_秒"] = out_drift
    lines.append(f"核验通过：视频流无损复制，封装后音画时长差 {out_drift:.3f}s")
    return data, lines


# ---------- 5. 两段视频逐帧回归对比 diff ----------


def _read_exact(stream, size: int) -> bytes:
    """循环读取管道直到读满 size 字节或遇 EOF，防止短读导致帧错位。"""
    chunks = bytearray()
    while len(chunks) < size:
        part = stream.read(size - len(chunks))
        if not part:
            break
        chunks.extend(part)
    return bytes(chunks)


def diff(
    a_path: str,
    b_path: str,
    width: int,
    pixel_threshold: int,
    changed_pct: float,
) -> tuple[dict, list[str]]:
    """逐帧 RGB 对比两段视频（按单通道最大差，兼顾等亮度换色），定位变化区间与未变化区基线误差（只读）。"""
    if not 64 <= width <= 1920:
        raise UsageError("--width 必须在 64 到 1920 之间")
    if not 0 <= pixel_threshold <= 255:
        raise UsageError("--pixel-threshold 必须在 0 到 255 之间")
    if not 0.0 <= changed_pct <= 100.0:
        raise UsageError("--changed-pct 必须在 0 到 100 之间")

    src_a = require_input(a_path, "视频 A")
    src_b = require_input(b_path, "视频 B")
    meta_a = _fast_video_meta(src_a)
    meta_b = _fast_video_meta(src_b)

    w = max(64, (width // 2) * 2)
    h = max(2, round(meta_a["高"] * w / meta_a["宽"] / 2) * 2)
    fps = meta_a["帧率"] or meta_a["平均帧率"] or 24.0
    frame_bytes = w * h * 3

    cmd_a = [av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(src_a), "-an", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    cmd_b = [av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(src_b), "-an", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]

    count_a = 0
    count_b = 0
    per_frame: list[tuple[int, float, float]] = []
    # 使用临时文件承接 stderr，避免 ffmpeg 告警输出填满管道缓冲造成与 stdout 互锁死锁
    with tempfile.TemporaryFile() as err_fa, tempfile.TemporaryFile() as err_fb:
        pa = subprocess.Popen(cmd_a, stdout=subprocess.PIPE, stderr=err_fa)
        pb = subprocess.Popen(cmd_b, stdout=subprocess.PIPE, stderr=err_fb)
        try:
            assert pa.stdout is not None and pb.stdout is not None
            while True:
                ba = _read_exact(pa.stdout, frame_bytes)
                bb = _read_exact(pb.stdout, frame_bytes)
                has_a = len(ba) == frame_bytes
                has_b = len(bb) == frame_bytes
                if has_a:
                    count_a += 1
                if has_b:
                    count_b += 1
                if has_a and has_b:
                    aa = np.frombuffer(ba, dtype=np.uint8).reshape((h, w, 3)).astype(np.int16)
                    ab = np.frombuffer(bb, dtype=np.uint8).reshape((h, w, 3)).astype(np.int16)
                    d = np.abs(aa - ab)
                    # 单像素取 RGB 三通道最大差，与 image diff 判定口径一致，避免等亮度换色漏检
                    per_px = d.max(axis=-1)
                    per_frame.append((len(per_frame), float(d.mean()), float((per_px > pixel_threshold).mean() * 100.0)))
                elif not has_a and not has_b:
                    break
            rc_a, rc_b = pa.wait(), pb.wait()
            err_fa.seek(0)
            err_a = err_fa.read().decode("utf-8", "replace").strip()
            err_fb.seek(0)
            err_b = err_fb.read().decode("utf-8", "replace").strip()
            if rc_a != 0:
                raise StateError(f"解码视频 A 失败：{err_a[-300:]}")
            if rc_b != 0:
                raise StateError(f"解码视频 B 失败：{err_b[-300:]}")
        finally:
            for proc in (pa, pb):
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()

    if not per_frame:
        raise StateError("未能从输入视频读取到可对比的帧")

    changed = [row for row in per_frame if row[2] > changed_pct]
    unchanged = [row for row in per_frame if row[2] <= changed_pct]

    runs: list[dict] = []

    def _append_run(start_i: int, end_i: int) -> None:
        seg = per_frame[start_i : end_i + 1]
        peak_row = max(seg, key=lambda x: x[2])
        runs.append({
            "起帧": start_i,
            "止帧": end_i,
            "起秒": round(start_i / fps, 3),
            "止秒": round((end_i + 1) / fps, 3),
            "帧数": end_i - start_i + 1,
            "最大变化像素占比_%": round(peak_row[2], 3),
            "最大变化时刻_秒": round(peak_row[0] / fps, 3),
            "平均通道差": round(float(np.mean([x[1] for x in seg])), 3),
        })

    if changed:
        s_idx = prev_idx = changed[0][0]
        for row in changed[1:]:
            if row[0] == prev_idx + 1:
                prev_idx = row[0]
            else:
                _append_run(s_idx, prev_idx)
                s_idx = prev_idx = row[0]
        _append_run(s_idx, prev_idx)

    max_mean_all = max(row[1] for row in per_frame)
    max_pct_all = max(row[2] for row in per_frame)
    identical = (count_a == count_b) and (len(changed) == 0) and (max_mean_all == 0.0)

    notes: list[str] = []
    if (meta_a["宽"], meta_a["高"]) != (meta_b["宽"], meta_b["高"]):
        notes.append(f"原分辨率不同（A {meta_a['宽']}x{meta_a['高']} vs B {meta_b['宽']}x{meta_b['高']}），已统一缩放至 {w}x{h} 对比")
    if meta_a["帧率分数"] != meta_b["帧率分数"]:
        notes.append(f"标称帧率不同（A {meta_a['帧率分数']} vs B {meta_b['帧率分数']}），时间换算以 A 的 {fps:.3f}fps 为准")

    data = {
        "视频A": meta_a,
        "视频B": meta_b,
        "对比尺寸": f"{w}x{h}",
        "帧数A": count_a,
        "帧数B": count_b,
        "对比帧数": len(per_frame),
        "帧数差": abs(count_a - count_b),
        "完全一致": identical,
        "变化帧数": len(changed),
        "全片最大平均差": round(max_mean_all, 3),
        "全片最大变化占比_%": round(max_pct_all, 3),
        "未变化帧最大占比_%": round(max(r[2] for r in unchanged), 4) if unchanged else None,
        "未变化帧最大平均差": round(max(r[1] for r in unchanged), 4) if unchanged else None,
        "变化区间": runs,
        "说明": notes,
    }
    lines = [
        f"视频对比 {src_a.name} vs {src_b.name}（{w}x{h}，对比 {len(per_frame)} 帧，A={count_a} 帧 / B={count_b} 帧）："
        + ("逐帧完全一致" if identical else f"检出 {len(changed)} 个变化帧，归并 {len(runs)} 个变化区间"),
    ]
    for r in runs[:12]:
        lines.append(
            f"  变化段 {r['起秒']:.2f}s~{r['止秒']:.2f}s（帧 {r['起帧']}-{r['止帧']}，{r['帧数']} 帧）："
            f"峰值 {r['最大变化像素占比_%']:.2f}% 像素（@{r['最大变化时刻_秒']:.2f}s），均差 {r['平均通道差']:.2f}"
        )
    if len(runs) > 12:
        lines.append(f"  ……其余 {len(runs) - 12} 个区间见 --json")
    if unchanged:
        lines.append(f"未变化帧基线（{len(unchanged)} 帧）：最大占比 {data['未变化帧最大占比_%']:.3f}%，最大均差 {data['未变化帧最大平均差']:.3f}")
    lines.extend(notes)
    return data, lines


# ---------- 6. VBV 限流与标准合规交付编码 deliver ----------

_DELIVER_PRESETS = {
    "web-1080p": {"crf": 18, "maxrate": 12.0, "audio_kbps": 192, "level": "4.2"},
    "master-2k": {"crf": 14, "maxrate": 55.0, "audio_kbps": 320, "level": "5.1"},
    "master-4k": {"crf": 15, "maxrate": 85.0, "audio_kbps": 320, "level": "5.2"},
    "2pass": {"crf": None, "maxrate": None, "audio_kbps": 256, "level": "4.2"},
    "prores": {"crf": None, "maxrate": None, "audio_kbps": None, "level": None},
}


def _h264_min_level(w: int, h: int, fps: float, base_level: str | None) -> str:
    """根据实际分辨率与帧率计算合规的 H.264 最低 level，防止 4K 输入套用 4.2 越界。"""
    mbs = math.ceil(w / 16) * math.ceil(h / 16)
    mbps = mbs * fps
    if mbs <= 8704 and mbps <= 522240:
        needed = "4.2"
    elif mbs <= 36864 and mbps <= 983040:
        needed = "5.1"
    else:
        needed = "5.2"
    order = {"4.2": 0, "5.1": 1, "5.2": 2}
    if base_level in order and order[base_level] > order[needed]:
        return base_level
    return needed


def deliver(
    input_path: str | None,
    seq_dir: str | None,
    pattern: str | None,
    fps: float | None,
    audio_path: str | None,
    output: str,
    preset: str,
    crf: int | None,
    maxrate: float | None,
    bitrate: float | None,
    gop_sec: float,
    speed: str,
    audio_bitrate: int | None,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """VBV 限流、固定 GOP、bt709、yuv420p 与 faststart 合规交付编码（支持视频重编或序列帧直压）。"""
    if preset not in _DELIVER_PRESETS:
        raise UsageError(f"--preset 只能是 {'、'.join(_DELIVER_PRESETS)}")
    if speed not in ("fast", "medium", "slow"):
        raise UsageError("--speed 只能是 fast、medium 或 slow")
    if not 0.5 <= gop_sec <= 5.0:
        raise UsageError("--gop-sec 必须在 0.5 到 5.0 秒之间")
    if crf is not None and not 10 <= crf <= 32:
        raise UsageError("--crf 必须在 10 到 32 之间")
    if maxrate is not None and not 0.5 <= maxrate <= 300.0:
        raise UsageError("--maxrate 必须在 0.5 到 300 Mbps 之间")
    if bitrate is not None and not 0.5 <= bitrate <= 200.0:
        raise UsageError("--bitrate 必须在 0.5 到 200 Mbps 之间")
    if audio_bitrate is not None and not 128 <= audio_bitrate <= 320:
        raise UsageError("--audio-bitrate 必须在 128 到 320 kbps 之间")

    use_video = input_path is not None
    use_seq = any(v is not None for v in (seq_dir, pattern, fps, audio_path))
    if use_video and use_seq:
        raise UsageError("视频输入（--input）与序列帧输入（--seq-dir/--fps/--pattern/--audio）不能混用")
    if not use_video and not use_seq:
        raise UsageError("请指定 --input（视频重编），或指定 --seq-dir 与 --fps（序列帧编码）")
    if use_seq and (not seq_dir or fps is None):
        raise UsageError("序列帧编码模式必须同时给出 --seq-dir 和 --fps")
    if fps is not None and not 1.0 <= fps <= 120.0:
        raise UsageError("--fps 必须在 1 到 120 之间")

    if preset == "2pass" and crf is not None:
        raise UsageError("2pass 预设按目标平均码率编码，请用 --bitrate 而非 --crf")
    if preset != "2pass" and bitrate is not None:
        raise UsageError("--bitrate 仅在 --preset 2pass 时使用")
    if preset == "prores" and (crf is not None or maxrate is not None or audio_bitrate is not None):
        raise UsageError("prores 预设使用无压缩 PCM 音频与帧内编码，不支持 --crf、--maxrate 或 --audio-bitrate")

    out = require_new_output(output, {".mov"} if preset == "prores" else av.VIDEO_EXT)
    spec = _DELIVER_PRESETS[preset]

    src_video: Path | None = None
    src_audio: Path | None = None
    seq_info: dict | None = None
    seq_dur: float | None = None
    if use_video:
        src_video = require_input(input_path, "视频")
        v_meta = _fast_video_meta(src_video)
        w, h = v_meta["宽"], v_meta["高"]
        src_fps = v_meta["帧率"] or v_meta["平均帧率"] or 24.0
        has_audio = v_meta["音轨"] is not None
    else:
        assert seq_dir is not None and fps is not None
        seq_info, _ = images.check_seq(seq_dir, pattern, None, None, None, 64, False, 4.0)
        if not seq_info["完整通过"]:
            raise StateError(
                f"序列帧校验不通过（缺失 {seq_info['缺失帧数']} 帧、损坏 {seq_info['损坏帧数']} 帧、"
                f"尺寸不一致 {seq_info['尺寸不一致帧数']} 帧），已中止编码，请先用 image check-seq 排查"
            )
        if not seq_info["序列模板"]:
            raise StateError("序列帧文件编号位数不统一，无法直接生成 ffmpeg 模板，请先统一补零命名")
        dim_parts = seq_info["分辨率"].split("x")
        w, h = int(dim_parts[0]), int(dim_parts[1])
        src_fps = fps
        seq_dur = seq_info["总文件数"] / float(fps)
        has_audio = audio_path is not None
        if audio_path is not None:
            src_audio = require_input(audio_path, "音频")
            a_facts = av.audio_facts(src_audio)
            aud_dur = _exact_stream_duration(src_audio, "a:0") or a_facts["时长"]
            if abs(seq_dur - aud_dur) > 0.5:
                raise StateError(
                    f"序列帧总时长（{seq_dur:.3f}s，{seq_info['总文件数']} 帧）与音轨时长（{aud_dur:.3f}s）相差 "
                    f"{abs(seq_dur - aud_dur):.3f}s（超过 0.5s），已前置中止，请先核对帧率或用 audio cut 对齐音轨"
                )

    if preset != "prores" and (w % 2 != 0 or h % 2 != 0):
        raise StateError(f"输入分辨率 {w}x{h} 含奇数边，H.264 yuv420p 要求宽高均为偶数")

    gop_frames = max(1, int(round(src_fps * gop_sec)))
    eff_crf = spec["crf"] if crf is None else crf
    eff_bitrate = (8.0 if bitrate is None else bitrate) if preset == "2pass" else None
    if preset == "2pass":
        assert eff_bitrate is not None
        eff_maxrate = round(eff_bitrate * 1.5, 2) if maxrate is None else maxrate
        if eff_maxrate < eff_bitrate:
            raise UsageError(f"2pass 预设中 --maxrate（{eff_maxrate}Mbps）不能小于 --bitrate（{eff_bitrate}Mbps）")
    else:
        eff_maxrate = spec["maxrate"] if maxrate is None else maxrate
    eff_bufsize = round(eff_maxrate * 2.0, 2) if eff_maxrate is not None else None
    eff_akbps = spec["audio_kbps"] if audio_bitrate is None else audio_bitrate

    plan_data = {
        "输入方式": "视频重编" if use_video else "序列帧编码",
        "分辨率": f"{w}x{h}",
        "帧率": round(src_fps, 3),
        "预设": preset,
        "CRF": eff_crf,
        "目标码率_Mbps": eff_bitrate,
        "限流maxrate_Mbps": eff_maxrate,
        "缓冲bufsize_Mbps": eff_bufsize,
        "GOP帧数": gop_frames,
        "编码速度": speed if preset != "prores" else None,
        "含音轨": has_audio,
        "输出": out,
    }
    if seq_info is not None:
        plan_data["序列帧数"] = seq_info["总文件数"]

    desc = (
        f"交付编码 {w}x{h}@{src_fps:.3g}fps，预设 {preset}"
        + (f"（2pass {eff_bitrate}Mbps，maxrate {eff_maxrate}Mbps）" if preset == "2pass"
           else f"（CRF {eff_crf}，maxrate {eff_maxrate}Mbps，GOP {gop_frames} 帧）" if preset != "prores"
           else "（ProRes 422 HQ 10-bit）")
    )
    if dry_run:
        return plan_data, [f"将执行：{desc} → {out.name}"]

    def _input_args(include_audio: bool) -> list[str]:
        if use_video:
            assert src_video is not None
            return ["-i", str(src_video)]
        assert seq_dir is not None and seq_info is not None and fps is not None
        seq_pattern = str(Path(seq_dir) / seq_info["序列模板"])
        args = ["-framerate", f"{fps:g}", "-start_number", str(seq_info["起始编号"]), "-i", seq_pattern]
        if include_audio and src_audio is not None:
            args += ["-i", str(src_audio)]
        return args

    def _map_args(include_audio: bool) -> list[str]:
        if use_video:
            return ["-map", "0:v:0"] + (["-map", "0:a:0"] if (include_audio and has_audio) else ["-an"])
        if include_audio and src_audio is not None:
            # 序列帧直压时按精确画面时长补齐/裁齐音轨，避免 -shortest 因音轨微短几毫秒误裁掉最后一帧画面
            assert seq_dur is not None
            return ["-map", "0:v:0", "-map", "1:a:0", "-af", f"apad,atrim=end={seq_dur:.6f},asetpts=PTS-STARTPTS"]
        return ["-map", "0:v:0", "-an"]

    def _audio_args() -> list[str]:
        if not has_audio:
            return []
        if preset == "prores":
            return ["-c:a", "pcm_s24le", "-ar", "48000"]
        return ["-c:a", "aac", "-b:a", f"{eff_akbps}k", "-ar", "48000", "-ac", "2"]

    color_flags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
    faststart_flags = ["-movflags", "+faststart"] if out.suffix.lower() in {".mp4", ".mov"} else []
    eff_level = _h264_min_level(w, h, src_fps, spec["level"]) if preset != "prores" else None

    temp = TempOutput(out)
    try:
        if preset == "prores":
            cmd = [
                av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
                *_input_args(True), *_map_args(True),
                "-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le",
                *color_flags, *_audio_args(), *faststart_flags, str(temp.path),
            ]
            av._run(cmd, "ProRes 交付编码")
        elif preset == "2pass":
            assert eff_bitrate is not None and eff_maxrate is not None and eff_bufsize is not None and eff_level is not None
            v_common = [
                "-c:v", "libx264", "-preset", speed, "-profile:v", "high", "-level:v", eff_level,
                "-b:v", f"{eff_bitrate:g}M", "-maxrate", f"{eff_maxrate:g}M", "-bufsize", f"{eff_bufsize:g}M",
                "-g", str(gop_frames), "-keyint_min", str(gop_frames), "-sc_threshold", "0",
                "-pix_fmt", "yuv420p", *color_flags,
            ]
            with tempfile.TemporaryDirectory(prefix="mediakit-2pass-") as passdir:
                passlog = str(Path(passdir) / "x264_2pass")
                cmd1 = [
                    av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
                    *_input_args(False), *_map_args(False),
                    *v_common, "-pass", "1", "-passlogfile", passlog, "-f", "mp4", os.devnull,
                ]
                av._run(cmd1, "两遍交付编码（Pass 1）")
                cmd2 = [
                    av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
                    *_input_args(True), *_map_args(True),
                    *v_common, "-pass", "2", "-passlogfile", passlog,
                    *_audio_args(), *faststart_flags, str(temp.path),
                ]
                av._run(cmd2, "两遍交付编码（Pass 2）")
        else:
            assert eff_crf is not None and eff_maxrate is not None and eff_bufsize is not None and eff_level is not None
            cmd = [
                av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
                *_input_args(True), *_map_args(True),
                "-c:v", "libx264", "-preset", speed, "-profile:v", "high", "-level:v", eff_level,
                "-crf", str(eff_crf), "-maxrate", f"{eff_maxrate:g}M", "-bufsize", f"{eff_bufsize:g}M",
                "-g", str(gop_frames), "-keyint_min", str(gop_frames), "-sc_threshold", "0",
                "-pix_fmt", "yuv420p", *color_flags, *_audio_args(), *faststart_flags, str(temp.path),
            ]
            av._run(cmd, "交付编码")

        # 落盘前合规核验：像素格式、faststart、帧数及码率/GOP 实测
        out_meta = _fast_video_meta(temp.path)
        if preset != "prores":
            if out_meta["像素格式"] != "yuv420p":
                raise StateError(f"核验不通过：输出像素格式为 {out_meta['像素格式']}，预期 yuv420p")
            if out.suffix.lower() in {".mp4", ".mov"} and out_meta["faststart"] is False:
                raise StateError("核验不通过：输出文件未生效 faststart")
        if seq_info is not None:
            exact = av.video_facts(temp.path)
            if exact["帧数"] != seq_info["总文件数"]:
                raise StateError(f"核验不通过：输出 {exact['帧数']} 帧，与序列帧数 {seq_info['总文件数']} 不符")

        br_limit = max(25.0, (eff_maxrate or 25.0) * 1.35)
        br_rep, _, _ = _probe_video_bitrate_and_gop(temp.path, out_meta["时长"], 1.0, br_limit, 3.5, max(5.0, gop_sec + 1.0))
        out_size_mb = round(temp.path.stat().st_size / 1_000_000.0, 2)
        temp.commit()
    finally:
        temp.discard()

    plan_data["输出核验"] = {
        "文件大小_MB": out_size_mb,
        "时长_秒": out_meta["时长"],
        "像素格式": out_meta["像素格式"],
        "faststart": out_meta["faststart"],
        "平均码率_Mbps": br_rep["平均码率_Mbps"],
        "峰值码率_Mbps": br_rep["峰值码率_Mbps"],
        "最大关键帧间隔_秒": br_rep["最大关键帧间隔_秒"],
    }
    lines = [
        desc,
        f"核验通过：{out_size_mb} MB，{out_meta['时长']}s，{out_meta['像素格式']}"
        + ("" if out_meta["faststart"] is None else ("，faststart ✓" if out_meta["faststart"] else ""))
        + f"，均值 {br_rep['平均码率_Mbps']}Mbps / 峰值 {br_rep['峰值码率_Mbps']}Mbps，最大 GOP {br_rep['最大关键帧间隔_秒']}s",
    ]
    return plan_data, lines
