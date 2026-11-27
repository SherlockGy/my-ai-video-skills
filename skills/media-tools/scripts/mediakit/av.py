"""视频和音频处理，底层调用 ffmpeg 和 ffprobe。

裁切和拼接都重新编码，保证按帧精确。写出后用 ffprobe 重新数帧或测时长，核验结果与预期一致才算成功。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from .errors import EnvError, StateError, UsageError
from .outputs import TempOutput, require_input, require_new_output

VIDEO_EXT = {".mp4", ".mov", ".mkv"}
AUDIO_EXT = {".wav", ".flac", ".mp3", ".m4a"}
VIDEO_CODEC = ["-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p"]
AUDIO_CODEC = ["-c:a", "aac", "-b:a", "192k"]


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise EnvError(f"找不到 {name}。请先安装 FFmpeg 并加入 PATH")
    return path


def _run(args: list[str], stage: str) -> tuple[str, str]:
    """运行外部命令，返回标准输出和错误输出。失败时带上错误输出的最后几行。"""
    completed = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if completed.returncode != 0:
        tail = "\n".join(completed.stderr.strip().splitlines()[-6:])
        raise StateError(f"{stage}失败：{tail or '没有错误输出'}")
    return completed.stdout, completed.stderr


def probe(path: Path, count_frames: bool = False) -> dict:
    """读取媒体信息。count_frames 为真时逐帧解码计数，结果准确但较慢。"""
    args = [_tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams"]
    if count_frames:
        args += ["-count_frames"]
    stdout, _ = _run(args + [str(path)], f"读取 {path.name} 的信息")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as error:
        raise StateError(f"ffprobe 返回的 {path.name} 信息无法解析") from error


def _video_stream(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)


def _audio_stream(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)


def video_facts(path: Path) -> dict:
    info = probe(path, count_frames=True)
    video = _video_stream(info)
    if video is None:
        raise StateError(f"{path.name} 里没有视频流")
    fps = Fraction(video.get("r_frame_rate", "0/1"))
    frames = int(video.get("nb_read_frames") or video.get("nb_frames") or 0)
    audio = _audio_stream(info)
    return {
        "宽": int(video["width"]),
        "高": int(video["height"]),
        "帧率": float(fps) if fps else 0.0,
        "帧率分数": str(fps),
        "帧数": frames,
        "时长": round(float(info.get("format", {}).get("duration", 0)), 3),
        "视频编码": video.get("codec_name"),
        "音轨": None if audio is None else {
            "编码": audio.get("codec_name"),
            "采样率": int(audio.get("sample_rate", 0)),
            "声道": int(audio.get("channels", 0)),
            # 部分容器不记录音轨自己的时长，此时为 None
            "时长": None if audio.get("duration") is None else round(float(audio["duration"]), 3),
        },
    }


def video_info(input_path: str) -> tuple[dict, list[str]]:
    facts = video_facts(require_input(input_path, "视频"))
    audio = facts["音轨"]
    lines = [
        f"{facts['宽']}x{facts['高']}，{facts['帧率分数']} 帧每秒，{facts['帧数']} 帧，{facts['时长']} 秒，编码 {facts['视频编码']}",
        "音轨：无" if audio is None else f"音轨：{audio['编码']}，{audio['采样率']} Hz，{audio['声道']} 声道",
    ]
    return facts, lines


def trim(input_path: str, output: str, start: int, end: int, dry_run: bool) -> tuple[dict, list[str]]:
    """按帧号裁切，起止帧都包含在内。画面和声音一起裁，重新编码保证按帧精确。"""
    if start < 0 or end < start:
        raise UsageError("帧号不合规：--start-frame 不能小于 0，--end-frame 不能小于 --start-frame")
    out = require_new_output(output, VIDEO_EXT)
    source = require_input(input_path, "视频")
    facts = video_facts(source)
    if end >= facts["帧数"]:
        raise StateError(f"--end-frame {end} 超出视频范围，视频共 {facts['帧数']} 帧，帧号从 0 到 {facts['帧数'] - 1}")
    fps = Fraction(facts["帧率分数"])
    keep = end - start + 1
    begin_s, end_s = float(start / fps), float((end + 1) / fps)
    data = {"来源": facts, "保留帧": f"{start}-{end}", "保留帧数": keep, "保留秒数": round(keep / float(fps), 3), "输出": out}
    lines = [f"保留第 {start} 到 {end} 帧，共 {keep} 帧，{data['保留秒数']} 秒，对应 {begin_s:.3f} 到 {end_s:.3f} 秒"]
    if dry_run:
        return data, lines
    args = [_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
            "-vf", f"trim=start_frame={start}:end_frame={end + 1},setpts=PTS-STARTPTS"]
    if facts["音轨"]:
        args += ["-af", f"atrim=start={begin_s:.6f}:end={end_s:.6f},asetpts=PTS-STARTPTS", *AUDIO_CODEC]
    temp = TempOutput(out)
    try:
        _run(args + VIDEO_CODEC + [str(temp.path)], "裁切视频")
        written = video_facts(temp.path)
        if written["帧数"] != keep:
            raise StateError(f"核验不通过：输出 {written['帧数']} 帧，应为 {keep} 帧，没有写出结果")
        temp.commit()
    finally:
        temp.discard()
    lines.append(f"核验通过：输出 {keep} 帧")
    return data, lines


def concat(inputs: list[str], output: str, dry_run: bool) -> tuple[dict, list[str]]:
    """按顺序拼接。各段宽高和帧率必须相同，音轨要么都有要么都没有。"""
    if len(inputs) < 2:
        raise UsageError("拼接至少需要 2 段视频，用 --input 按顺序重复给出")
    out = require_new_output(output, VIDEO_EXT)
    sources = [require_input(p, f"第 {i + 1} 段视频") for i, p in enumerate(inputs)]
    facts = [video_facts(p) for p in sources]
    first = facts[0]
    for index, item in enumerate(facts[1:], start=2):
        if (item["宽"], item["高"], item["帧率分数"]) != (first["宽"], first["高"], first["帧率分数"]):
            raise StateError(
                f"第 {index} 段是 {item['宽']}x{item['高']}、{item['帧率分数']} 帧每秒，"
                f"与第 1 段的 {first['宽']}x{first['高']}、{first['帧率分数']} 不同，先用 image 或其他方式统一后再拼接"
            )
    with_audio = [item["音轨"] is not None for item in facts]
    if any(with_audio) and not all(with_audio):
        missing = [str(i + 1) for i, has in enumerate(with_audio) if not has]
        raise StateError(f"第 {'、'.join(missing)} 段没有音轨，其余段有。音轨要么都有要么都没有")
    total = sum(item["帧数"] for item in facts)
    audio = all(with_audio)
    fps = Fraction(first["帧率分数"])

    # 每段的声音按该段画面长度补静音或截掉多余部分，避免某段音画长度不一致导致后面各段错位
    seconds = [item["帧数"] / fps for item in facts]
    adjusted = []
    if audio:
        for index, (item, length) in enumerate(zip(facts, seconds), start=1):
            audio_len = item["音轨"]["时长"]
            if audio_len is not None and abs(audio_len - float(length)) > float(1 / fps):
                adjusted.append(f"第 {index} 段声音 {audio_len} 秒、画面 {float(length):.3f} 秒")
    data = {"段数": len(sources), "各段帧数": [item["帧数"] for item in facts], "合计帧数": total, "有音轨": audio,
            "按画面长度对齐声音的段": adjusted, "输出": out}
    lines = [f"按顺序拼接 {len(sources)} 段，合计 {total} 帧，{'带' if audio else '不带'}音轨"]
    if adjusted:
        lines.append("以下段的声音与画面长度相差超过 1 帧，已按画面长度补静音或截掉多余部分：" + "；".join(adjusted))
    if dry_run:
        return data, lines
    args = [_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y"]
    for path in sources:
        args += ["-i", str(path)]
    parts, streams = [], ""
    for i, length in enumerate(seconds):
        if audio:
            parts.append(f"[{i}:a:0]apad,atrim=end={float(length):.6f},asetpts=PTS-STARTPTS[a{i}]")
        streams += f"[{i}:v:0]" + (f"[a{i}]" if audio else "")
    graph = ";".join(parts + [f"{streams}concat=n={len(sources)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else "")])
    args += ["-filter_complex", graph, "-map", "[v]"] + (["-map", "[a]", *AUDIO_CODEC] if audio else [])
    temp = TempOutput(out)
    try:
        _run(args + VIDEO_CODEC + [str(temp.path)], "拼接视频")
        written = video_facts(temp.path)
        if written["帧数"] != total:
            raise StateError(f"核验不通过：输出 {written['帧数']} 帧，应为 {total} 帧，没有写出结果")
        expected = float(total / fps)
        audio_len = (written["音轨"] or {}).get("时长")
        # 声音编码会带来几十毫秒的首尾填充，容差取 0.1 秒
        if audio and audio_len is not None and abs(audio_len - expected) > 0.1:
            raise StateError(f"核验不通过：输出声音 {audio_len} 秒，画面 {expected:.3f} 秒，没有写出结果")
        temp.commit()
    finally:
        temp.discard()
    lines.append(f"核验通过：输出 {total} 帧" + ("，声音与画面等长" if audio else ""))
    return data, lines


# ---------- 切点检测 ----------


def _scene_scores(path: Path) -> list[float]:
    """逐帧的画面变化分数（0 到 1）。用 metadata 滤镜把分数写进本次调用自己的临时文件，再按固定格式解析。"""
    temp = TempOutput(Path("scene-scores.txt"))
    try:
        # 临时文件名不含特殊字符，在它所在目录运行 ffmpeg，避免滤镜参数里的路径转义
        args = [_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-i", str(path.resolve()), "-an",
                "-vf", f"scale=320:-2,select='gte(scene\\,0)',metadata=print:file={temp.path.name}", "-f", "null", "-"]
        completed = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=temp.path.parent)
        if completed.returncode != 0:
            raise StateError(f"切点检测失败：{completed.stderr.strip()[-300:] or '没有错误输出'}")
        text = temp.path.read_text(encoding="utf-8", errors="replace")
    finally:
        temp.discard()
    scores = [float(s) for s in re.findall(r"lavfi\.scene_score=([0-9.]+)", text)]
    if not scores:
        raise StateError(f"没有读到 {path.name} 的画面变化分数")
    return scores


def _grab_frames(path: Path, numbers: list[int], width: int, height: int) -> list[bytes]:
    """按帧号取出若干帧，缩放后以 RGB 原始像素从管道读回，不落临时图片。"""
    select = "+".join(f"eq(n\\,{n})" for n in numbers)
    args = [_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(path), "-an",
            "-vf", f"select='{select}',scale={width}:{height}", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    completed = subprocess.run(args, capture_output=True)
    if completed.returncode != 0:
        raise StateError(f"抽帧失败：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    size = width * height * 3
    data = completed.stdout
    if len(data) != size * len(numbers):
        raise StateError(f"抽帧数量不对：应为 {len(numbers)} 帧，实际 {len(data) // size} 帧")
    return [data[i * size:(i + 1) * size] for i in range(len(numbers))]


def cuts(input_path: str, threshold: float, min_shot: float, sheet: str | None, dry_run: bool) -> tuple[dict, list[str]]:
    """检测镜头切点：画面变化分数超过阈值、且距上一个切点不少于最短镜头时长的帧，算作新镜头的第一帧。"""
    if not 0 < threshold < 1:
        raise UsageError("--threshold 必须在 0 到 1 之间，不含两端")
    if min_shot <= 0:
        raise UsageError("--min-shot 必须大于 0")
    from . import images
    sheet_out = require_new_output(sheet, images.IMAGE_EXT) if sheet else None
    source = require_input(input_path, "视频")
    if dry_run:
        return ({"输入": source, "阈值": threshold, "最短镜头秒": min_shot, "总览图": sheet_out},
                [f"将检测 {source.name} 的切点，阈值 {threshold}，最短镜头 {min_shot} 秒" + (f"，并写出总览图 {sheet_out}" if sheet_out else "")])
    facts = video_facts(source)
    fps = Fraction(facts["帧率分数"])
    scores = _scene_scores(source)
    min_frames = max(1, round(min_shot * float(fps)))
    starts = [0]
    for n, score in enumerate(scores):
        if n > 0 and score > threshold and n - starts[-1] >= min_frames:
            starts.append(n)
    total = facts["帧数"] or len(scores)
    shots = []
    for index, start in enumerate(starts):
        end = (starts[index + 1] if index + 1 < len(starts) else total) - 1
        shots.append({"镜": index + 1, "起始帧": start, "结束帧": end, "起始秒": round(start / float(fps), 3),
                      "时长秒": round((end - start + 1) / float(fps), 3), "切点分数": round(scores[start], 3) if start else None})
    data = {"输入": source, "帧数": total, "帧率": facts["帧率分数"], "阈值": threshold, "最短镜头秒": min_shot, "镜头数": len(shots), "镜头": shots}
    lines = [f"{source.name}：{total} 帧，{facts['帧率分数']} 帧每秒，检测到 {len(shots)} 个镜头（阈值 {threshold}，最短 {min_shot} 秒）"]
    lines += [f"  镜{s['镜']:02d} 帧 {s['起始帧']}-{s['结束帧']}，{s['起始秒']:.3f} 秒起，{s['时长秒']:.3f} 秒" for s in shots]

    if sheet_out:
        # 每个镜头取开头、中段、结尾 3 帧，离切点各 2 帧；竖屏每行放 2 个镜头，横屏每行 1 个
        thumb_h = 320
        thumb_w = max(2, round(facts["宽"] * thumb_h / facts["高"] / 2) * 2)
        picks = []
        for s in shots:
            a, b = s["起始帧"], s["结束帧"]
            picks.append(sorted({min(a + 2, b), (a + b) // 2, max(b - 2, a)}))
        wanted = sorted({n for trio in picks for n in trio})
        raw = dict(zip(wanted, _grab_frames(source, wanted, thumb_w, thumb_h)))
        per_row = 2 if facts["高"] >= facts["宽"] else 1
        gap, label_h = 8, 26
        group_w = 3 * thumb_w + 2 * gap
        width = per_row * group_w + (per_row + 1) * gap * 2
        rows = -(-len(shots) // per_row)
        height = rows * (thumb_h + label_h + gap * 2) + gap
        canvas = images.Image.new("RGB", (width, height), (128, 128, 128))
        draw = images.ImageDraw.Draw(canvas)
        font = images._find_font(None, 18, need_cjk=False)
        for i, (s, trio) in enumerate(zip(shots, picks)):
            r, c = divmod(i, per_row)
            x0 = gap * 2 + c * (group_w + gap * 2)
            y0 = gap + r * (thumb_h + label_h + gap * 2)
            draw.text((x0, y0 + 2), f"S{s['镜']:02d}  {s['起始秒']:.2f}s  {s['时长秒']:.2f}s", fill=(255, 255, 255), font=font)
            for k, n in enumerate(trio):
                tile = images.Image.frombytes("RGB", (thumb_w, thumb_h), raw[n])
                canvas.paste(tile, (x0 + k * (thumb_w + gap), y0 + label_h))
        images._write(canvas, sheet_out)
        data["总览图"] = sheet_out
        lines.append(f"总览图：每个镜头一组 3 帧（开头、中段、结尾），组上方标注镜号、起始秒和时长，已写出 {sheet_out}")
    return data, lines


# ---------- 音频 ----------


def _loudness(path: Path, target: float = -16.0) -> dict:
    """用 loudnorm 的测量模式读响度与动态统计，供检测与二遍线性标准化共用。"""
    _, report = _run([_tool("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path),
                      "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], f"测量 {path.name} 的响度")
    # loudnorm 的测量结果打印在错误输出里
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", report, re.S)
    if not match:
        raise StateError(f"没能从 ffmpeg 输出里读到 {path.name} 的响度")
    values = json.loads(match.group(0))
    return {
        "综合响度": float(values["input_i"]),
        "真峰值": float(values["input_tp"]),
        "响度范围LRA": float(values["input_lra"]),
        "_measured": {
            "I": values["input_i"],
            "TP": values["input_tp"],
            "LRA": values["input_lra"],
            "thresh": values["input_thresh"],
            "offset": values["target_offset"],
        },
    }


def _public_loudness(raw: dict) -> dict:
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def audio_facts(path: Path) -> dict:
    info = probe(path)
    audio = _audio_stream(info)
    if audio is None:
        raise StateError(f"{path.name} 里没有音轨")
    return {
        "时长": round(float(info.get("format", {}).get("duration", 0)), 3),
        "编码": audio.get("codec_name"),
        "采样率": int(audio.get("sample_rate", 0)),
        "声道": int(audio.get("channels", 0)),
    }


def audio_info(input_path: str) -> tuple[dict, list[str]]:
    path = require_input(input_path, "音频")
    facts = audio_facts(path)
    facts.update(_public_loudness(_loudness(path)))
    lines = [
        f"{facts['时长']} 秒，{facts['编码']}，{facts['采样率']} Hz，{facts['声道']} 声道，"
        f"综合响度 {facts['综合响度']} LUFS，真峰值 {facts['真峰值']} dBTP，LRA {facts['响度范围LRA']} LU"
    ]
    return facts, lines


def _codec_for(path: Path) -> list[str]:
    return {".wav": ["-c:a", "pcm_s16le"], ".flac": ["-c:a", "flac"], ".mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
            ".m4a": AUDIO_CODEC}[path.suffix.lower()]


def cut(input_path: str, output: str, start: float, duration: float, dry_run: bool) -> tuple[dict, list[str]]:
    if start < 0 or duration <= 0:
        raise UsageError("--start 不能小于 0，--duration 必须大于 0")
    out = require_new_output(output, AUDIO_EXT)
    source = require_input(input_path, "音频")
    facts = audio_facts(source)
    if start + duration > facts["时长"] + 0.001:
        raise StateError(f"截取到 {start + duration:.3f} 秒，超出音频长度 {facts['时长']} 秒")
    data = {"来源": facts, "起点": start, "长度": duration, "输出": out}
    lines = [f"截取 {start:.3f} 到 {start + duration:.3f} 秒，共 {duration:.3f} 秒"]
    if dry_run:
        return data, lines
    temp = TempOutput(out)
    try:
        _run([_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-i", str(source), "-vn",
              "-af", f"atrim=start={start:.6f}:duration={duration:.6f},asetpts=PTS-STARTPTS",
              *_codec_for(out), str(temp.path)], "截取音频")
        written = audio_facts(temp.path)
        if abs(written["时长"] - duration) > 0.05:
            raise StateError(f"核验不通过：输出 {written['时长']} 秒，应为 {duration:.3f} 秒，没有写出结果")
        temp.commit()
    finally:
        temp.discard()
    lines.append(f"核验通过：输出 {written['时长']} 秒")
    return data, lines


def loudnorm(input_path: str, output: str, target: float, dry_run: bool) -> tuple[dict, list[str]]:
    if not -40 <= target <= -5:
        raise UsageError("--target 必须在 -40 到 -5 LUFS 之间")
    out = require_new_output(output, AUDIO_EXT)
    source = require_input(input_path, "音频")
    before_raw = _loudness(source, target=target)
    before = _public_loudness(before_raw)
    measured = before_raw["_measured"]
    # 实测值全部为有限数值时优先尝试 EBU R128 二遍线性标准化，实际模式以第二遍 FFmpeg 报告为准
    use_two_pass = all(
        not (str(measured[k]).lower() in ("-inf", "inf", "nan"))
        for k in ("I", "TP", "LRA", "thresh", "offset")
    )
    planned_mode = "二遍线性（优先尝试）" if use_two_pass else "单遍动态"
    data = {"目标响度": target, "模式": planned_mode, "处理前": before, "输出": out}
    lines = [f"处理前综合响度 {before['综合响度']} LUFS，目标 {target} LUFS（{planned_mode}）"]
    if dry_run:
        return data, lines
    if use_two_pass:
        af_str = (
            f"loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:print_format=json:"
            f"measured_I={measured['I']}:measured_TP={measured['TP']}:"
            f"measured_LRA={measured['LRA']}:measured_thresh={measured['thresh']}:offset={measured['offset']}"
        )
    else:
        af_str = f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json"
    temp = TempOutput(out)
    try:
        _, report = _run([_tool("ffmpeg"), "-nostdin", "-hide_banner", "-y", "-i", str(source), "-vn",
                          "-af", af_str, "-ar", str(audio_facts(source)["采样率"]),
                          *_codec_for(out), str(temp.path)], "统一响度")
        match = re.search(r"\{[^{}]*\"normalization_type\"[^{}]*\}", report, re.S)
        norm_type = json.loads(match.group(0)).get("normalization_type", "").lower() if match else ""
        if use_two_pass:
            if norm_type == "linear":
                actual_mode = "二遍线性"
            elif norm_type == "dynamic":
                actual_mode = "二遍动态（真峰值或动态范围受限回退）"
            else:
                actual_mode = "二遍（未读到实际模式）"
        else:
            actual_mode = "单遍动态"
        after = _public_loudness(_loudness(temp.path))
        temp.commit()
    finally:
        temp.discard()
    data["模式"] = actual_mode
    data["FFmpeg实际模式"] = norm_type or None
    data["处理后"] = after
    lines = [
        f"处理前综合响度 {before['综合响度']} LUFS，目标 {target} LUFS（实际：{actual_mode}）",
        f"处理后综合响度 {after['综合响度']} LUFS，真峰值 {after['真峰值']} dBTP",
    ]
    if abs(after["综合响度"] - target) > 1.5:
        lines.append("说明：处理后与目标相差超过 1.5 LUFS，常见于极短或极安静的音频")
    return data, lines
