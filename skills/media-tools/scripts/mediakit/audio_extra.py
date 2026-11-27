"""音频扩展工具：向量化能量/静音停顿/低频鼓点起振沿/硬削波分析，以及确定性去头尾静音。

纯 ffmpeg 管道 + numpy 确定性信号处理，零重依赖（不引入 scipy 或 AI 模型）。
所有写出均通过 outputs.py 严格执行“只写新文件 + 临时文件核验后落盘”。
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import av
from .errors import StateError, UsageError
from .outputs import TempOutput, commit_all, require_distinct, require_input, require_new_output
from .video_extra import _read_exact, collect_runs


def _decode_pcm_f32(path: Path, sample_rate: int, channels: int) -> np.ndarray:
    """通过 ffmpeg 管道将音频或视频音轨解码为 float32 PCM 数组，形状为 (N, channels)。"""
    args = [
        av._tool("ffmpeg"), "-nostdin", "-loglevel", "error",
        "-i", str(path), "-vn",
        "-ac", str(channels), "-ar", str(sample_rate),
        "-f", "f32le", "-",
    ]
    completed = subprocess.run(args, capture_output=True)
    if completed.returncode != 0:
        raise StateError(f"解码 {path.name} 音轨失败：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    raw = completed.stdout
    stride = channels * 4
    n = len(raw) // stride
    if n == 0:
        raise StateError(f"{path.name} 解码后没有任何音频样本")
    return np.frombuffer(raw[: n * stride], dtype=np.float32).reshape((n, channels)).copy()


def _db(val: float) -> float:
    return round(20.0 * math.log10(max(val, 1e-6)), 2)


# ---------- 1. 音频能量、停顿、鼓点与硬削波分析 analyze ----------


def _detect_hard_clipping(pcm_multi: np.ndarray, sr: int) -> tuple[int, int, list[float]]:
    """区分真实硬削波失真（任一声道连续 >=3 个样本贴顶 >=0.998）与单点有损解码过冲（>=1.0）。"""
    abs_m = np.abs(pcm_multi)
    overshoot_samples = int((abs_m >= 1.0).sum())
    # 任一声道连续 >= 3 样本贴顶（>= 0.998）才是削顶平头失真
    at_rail = abs_m >= 0.998
    hard_mask = np.zeros(len(pcm_multi), dtype=bool)
    if len(pcm_multi) >= 3:
        for ch in range(pcm_multi.shape[1]):
            col = at_rail[:, ch]
            run3 = col[:-2] & col[1:-1] & col[2:]
            hard_mask[:-2] |= run3
    hard_hits = np.where(hard_mask)[0]
    hard_events = 0
    hard_times: list[float] = []
    if len(hard_hits) > 0:
        # 间隔 >= 0.05s 归并为一个削波事件
        gap_n = int(round(sr * 0.05))
        last = -gap_n * 2
        for idx in hard_hits:
            if idx - last >= gap_n:
                hard_events += 1
                if len(hard_times) < 10:
                    hard_times.append(round(idx / float(sr), 2))
            last = idx
    return hard_events, overshoot_samples, hard_times


def _batched_stft_bands(pcm_mono: np.ndarray, sr: int, hop_n: int, fft_n: int) -> tuple[np.ndarray, np.ndarray]:
    """分批向量化计算全频与低频（20..160Hz 鼓点带）能量曲线，O(N) 耗时且内存受控。"""
    n_len = len(pcm_mono)
    if n_len < fft_n:
        padded = np.pad(pcm_mono, (0, fft_n - n_len))
        n_frames = 1
    else:
        n_frames = (n_len - fft_n) // hop_n + 1
        padded = pcm_mono

    freqs = np.fft.rfftfreq(fft_n, d=1.0 / sr)
    low_band = (freqs >= 20.0) & (freqs <= 160.0)
    hann = np.hanning(fft_n).astype(np.float32)

    full_e = np.empty(n_frames, dtype=np.float64)
    low_e = np.empty(n_frames, dtype=np.float64)

    # 每次处理最多 2048 帧，兼容长达数小时的音频且不占过多内存
    batch = 2048
    view = np.lib.stride_tricks.sliding_window_view(padded, fft_n)[::hop_n]
    for s in range(0, n_frames, batch):
        e = min(n_frames, s + batch)
        chunk = view[s:e] * hann
        mag2 = np.abs(np.fft.rfft(chunk, axis=1)) ** 2
        full_e[s:e] = mag2.mean(axis=1)
        low_e[s:e] = mag2[:, low_band].mean(axis=1) if low_band.any() else 0.0
    return full_e, low_e


def _estimate_bpm(low_env: np.ndarray, hop_sec: float) -> tuple[float | None, float]:
    """基于低频能量上升沿包络的自相关估算 70..170 BPM 节拍与置信度。"""
    if len(low_env) < int(4.0 / hop_sec):
        return None, 0.0
    onset = np.maximum(0.0, np.diff(low_env))
    if float(np.std(onset)) < 1e-6:
        return None, 0.0
    onset = onset - onset.mean()
    corr = np.correlate(onset, onset, mode="full")[len(onset) - 1 :]
    if corr[0] <= 0:
        return None, 0.0
    corr = corr / corr[0]
    min_lag = max(1, int(round((60.0 / 170.0) / hop_sec)))
    max_lag = min(len(corr) - 1, int(round((60.0 / 70.0) / hop_sec)))
    if max_lag <= min_lag:
        return None, 0.0
    win = corr[min_lag : max_lag + 1]
    best_offset = int(np.argmax(win))
    conf = float(win[best_offset])
    if conf < 0.16:
        return None, round(conf, 3)
    bpm = 60.0 / ((min_lag + best_offset) * hop_sec)
    return round(bpm, 1), round(conf, 3)


def analyze(
    input_path: str,
    window: float,
    silence_db: float,
    min_silence: float,
    top_drops: int,
) -> tuple[dict, list[str]]:
    """分析音频整体响度、硬削波与解码过冲、静音停顿区间、低频鼓点起振落点与粗略 BPM。"""
    if not 0.1 <= window <= 5.0:
        raise UsageError("--window 必须在 0.1 到 5.0 秒之间")
    if not -80.0 <= silence_db <= -5.0:
        raise UsageError("--silence-db 必须在 -80 到 -5 dBFS 之间")
    if min_silence <= 0:
        raise UsageError("--min-silence 必须大于 0")
    if not 0 <= top_drops <= 20:
        raise UsageError("--top-drops 必须在 0 到 20 之间")

    source = require_input(input_path, "音频")
    facts = av.audio_facts(source)
    sr = 24000
    ch = max(1, min(2, facts["声道"] or 1))
    pcm_multi = _decode_pcm_f32(source, sample_rate=sr, channels=ch)
    pcm = pcm_multi.mean(axis=1) if ch > 1 else pcm_multi[:, 0]
    dur = len(pcm) / float(sr)

    # 1. 原声道峰值、RMS 与硬削波检测（区分真削波失真与有损单点过冲）
    peak_amp = float(np.abs(pcm_multi).max())
    rms_amp = float(np.sqrt(np.mean(pcm_multi.astype(np.float64) ** 2)))
    hard_events, overshoot_samples, hard_times = _detect_hard_clipping(pcm_multi, sr)

    # 2. 20ms 步进静音停顿检测（复用公共区间归并）
    step_s = 0.02
    step_n = int(round(sr * step_s))
    n_steps = max(1, len(pcm) // step_n)
    blocks = pcm[: n_steps * step_n].reshape((n_steps, step_n))
    block_rms = np.sqrt(np.mean(blocks.astype(np.float64) ** 2, axis=1))
    thresh_amp = 10.0 ** (silence_db / 20.0)
    silences = collect_runs(block_rms < thresh_amp, step_s, min_silence, dur)

    # 3. 向量化 STFT 频带能量 + O(N) 前缀和滑窗检测鼓点/能量起振落点
    hop_s = 0.05
    hop_n = int(round(sr * hop_s))
    fft_n = 2048
    full_e, low_e = _batched_stft_bands(pcm, sr, hop_n, fft_n)
    n_frames = len(full_e)

    # 噪声底限钳制在 -55 dB，避免短暂静音停顿拉出虚假 +40 dB 评分压过真正主鼓点进点
    full_db = np.maximum(-55.0, 10.0 * np.log10(np.maximum(full_e, 1e-12)))
    low_db = np.maximum(-55.0, 10.0 * np.log10(np.maximum(low_e, 1e-12)))

    drops: list[dict] = []
    win_f = int(round(2.0 / hop_s))
    if top_drops > 0 and n_frames > win_f * 2 + 4:
        full_p40 = float(np.percentile(full_db, 40))
        cs_low = np.concatenate([[0.0], np.cumsum(low_db)])
        cs_full = np.concatenate([[0.0], np.cumsum(full_db)])
        idx_arr = np.arange(win_f, n_frames - win_f)
        pre_low = (cs_low[idx_arr] - cs_low[idx_arr - win_f]) / win_f
        post_low = (cs_low[idx_arr + win_f] - cs_low[idx_arr]) / win_f
        pre_full = (cs_full[idx_arr] - cs_full[idx_arr - win_f]) / win_f
        post_full = (cs_full[idx_arr + win_f] - cs_full[idx_arr]) / win_f

        low_jump = post_low - pre_low
        full_jump = post_full - pre_full
        valid = (post_full > full_p40) & (low_jump > 2.5) & (full_jump > 1.2)
        scores = np.full(n_frames, -999.0, dtype=np.float64)
        scores[idx_arr[valid]] = low_jump[valid] * 0.65 + full_jump[valid] * 0.35

        min_gap_f = int(round(2.5 / hop_s))
        work = scores.copy()
        for _ in range(top_drops):
            best_i = int(np.argmax(work))
            if work[best_i] <= 0:
                break
            rel_idx = best_i - win_f
            pl = float(pre_low[rel_idx])
            ql = float(post_low[rel_idx])
            pf = float(pre_full[rel_idx])
            qf = float(post_full[rel_idx])

            # 前向回溯校准精确起振沿：在粗落点前 1.8s 内定位低频首次越过前/后段中位线的起始拍点
            mid_low = pl + (ql - pl) * 0.55
            search_lo = max(win_f, best_i - int(round(1.8 / hop_s)))
            refined = best_i
            for k in range(search_lo, best_i + 1):
                if low_db[k] >= mid_low and float(np.mean(low_db[k : min(n_frames, k + 4)])) >= mid_low:
                    refined = k
                    break

            drops.append({
                "秒": round(refined * hop_s, 2),
                "低频增幅dB": round(ql - pl, 2),
                "全频增幅dB": round(qf - pf, 2),
                "综合跃升分": round(float(work[best_i]), 2),
            })
            work[max(0, best_i - min_gap_f) : min(n_frames, best_i + min_gap_f + 1)] = -999.0

    # 4. 粗略 BPM 估计
    bpm, bpm_conf = _estimate_bpm(np.sqrt(np.maximum(low_e, 0.0)), hop_s)

    # 5. 按 --window 聚合能量序列
    win_n = max(1, int(round(sr * window)))
    n_win = max(1, int(math.ceil(len(pcm) / win_n)))
    timeline: list[dict] = []
    for wi in range(n_win):
        seg = pcm[wi * win_n : min(len(pcm), (wi + 1) * win_n)]
        if len(seg) == 0:
            continue
        w_rms = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2)))
        f_lo = min(n_frames - 1, int(round((wi * window) / hop_s)))
        f_hi = min(n_frames, max(f_lo + 1, int(round(((wi + 1) * window) / hop_s))))
        ratio = float(np.mean(low_e[f_lo:f_hi]) / max(float(np.mean(full_e[f_lo:f_hi])), 1e-12))
        timeline.append({
            "起秒": round(wi * window, 2),
            "RMS_dBFS": _db(w_rms),
            "低频占比": round(ratio, 3),
        })

    data = {
        "来源": facts,
        "峰值_dBFS": _db(peak_amp),
        "整体RMS_dBFS": _db(rms_amp),
        "硬削波段数": hard_events,
        "硬削波时刻_秒": hard_times,
        "超0dBFS峰值样本数": overshoot_samples,
        "估算BPM": bpm,
        "BPM置信度": bpm_conf,
        "静音停顿区间": silences,
        "鼓点能量突增候选": drops,
        "分窗能量": timeline,
    }

    lines = [
        f"{source.name}：{facts['时长']}s，整体 RMS {data['整体RMS_dBFS']} dBFS，峰值 {data['峰值_dBFS']} dBFS，"
        + (f"估算节拍 {bpm} BPM（置信度 {bpm_conf}）" if bpm else "无明显固定节拍"),
        f"削波检测：硬削波失真 {hard_events} 处"
        + (f"（时刻：{', '.join(str(x) + 's' for x in hard_times)}）" if hard_times else "（无硬削波破音）")
        + (f"；另解码单点过冲样本 {overshoot_samples} 个" if overshoot_samples else ""),
        f"静音停顿（< {silence_db} dBFS 且 >= {min_silence}s）：共 {len(silences)} 处",
    ]
    for sl in silences[:8]:
        lines.append(f"  静音 {sl['起秒']:.2f}s ~ {sl['止秒']:.2f}s（{sl['时长秒']:.2f}s）")
    if len(silences) > 8:
        lines.append(f"  ……其余 {len(silences) - 8} 处见 --json")
    if drops:
        lines.append("鼓点/能量起振候选点（按显著度排序）：")
        for dp in drops:
            lines.append(f"  {dp['秒']:.2f}s：低频 +{dp['低频增幅dB']:.1f} dB，全频 +{dp['全频增幅dB']:.1f} dB")
    return data, lines


# ---------- 2. 确定性头尾静音裁切 trim-silence ----------


def _trim_one_file(source: Path, target: Path, thresh_db: float, pad_ms: float, fade_ms: float) -> tuple[TempOutput, dict]:
    """对单个音频裁切头尾静音并加余弦防咔哒淡入淡出，写出到临时文件并核验时长。"""
    facts = av.audio_facts(source)
    sr = facts["采样率"] or 48000
    ch = facts["声道"] or 2
    pcm = _decode_pcm_f32(source, sample_rate=sr, channels=ch)
    orig_len = len(pcm)
    orig_sec = orig_len / float(sr)

    amp = np.max(np.abs(pcm), axis=1)
    thresh = 10.0 ** (thresh_db / 20.0)
    idx = np.where(amp > thresh)[0]
    if len(idx) == 0:
        raise StateError(f"{source.name} 整段音频都低于静音阈值 {thresh_db} dBFS，无法裁切")

    pad_n = int(round(sr * pad_ms / 1000.0))
    s = max(0, int(idx[0]) - pad_n)
    e = min(orig_len, int(idx[-1]) + 1 + pad_n)
    seg = pcm[s:e].copy()

    fn = min(int(round(sr * fade_ms / 1000.0)), len(seg) // 4)
    if fn > 1:
        ramp = (0.5 * (1.0 - np.cos(np.pi * np.arange(fn) / fn))).astype(np.float32)[:, None]
        seg[:fn] *= ramp
        seg[-fn:] *= ramp[::-1]

    expected_sec = len(seg) / float(sr)
    temp = TempOutput(target)
    try:
        cmd = [
            av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
            "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", "-",
            *av._codec_for(target), str(temp.path),
        ]
        completed = subprocess.run(cmd, input=seg.astype(np.float32).tobytes(), capture_output=True)
        if completed.returncode != 0:
            raise StateError(f"编码 {target.name} 失败：{completed.stderr.decode('utf-8', 'replace').strip()[-300:]}")
        written = av.audio_facts(temp.path)
        if abs(written["时长"] - expected_sec) > 0.08:
            raise StateError(f"核验不通过：{target.name} 输出 {written['时长']}s，预期 {expected_sec:.3f}s")
    except Exception:
        temp.discard()
        raise

    info = {
        "输入": source.name,
        "原始秒": round(orig_sec, 3),
        "裁去开头毫秒": round(s * 1000.0 / sr, 1),
        "裁去结尾毫秒": round((orig_len - e) * 1000.0 / sr, 1),
        "净时长秒": written["时长"],
        "文件": target,
    }
    return temp, info


def trim_silence(
    input_path: str | None,
    output: str | None,
    in_dir: str | None,
    out_dir: str | None,
    ext: str | None,
    thresh_db: float,
    pad_ms: float,
    fade_ms: float,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """去除音频头尾静音并加微淡入淡出，支持单文件或目录原子批处理。"""
    if not -80.0 <= thresh_db <= -5.0:
        raise UsageError("--thresh-db 必须在 -80 到 -5 dBFS 之间")
    if not 0.0 <= pad_ms <= 500.0:
        raise UsageError("--pad-ms 必须在 0 到 500 毫秒之间")
    if not 0.0 <= fade_ms <= 100.0:
        raise UsageError("--fade-ms 必须在 0 到 100 毫秒之间")

    single = any(v is not None for v in (input_path, output))
    batch = any(v is not None for v in (in_dir, out_dir, ext))
    if single and batch:
        raise UsageError("单文件模式（--input/--output）与批量模式（--in-dir/--out-dir）不能混用")
    if not single and not batch:
        raise UsageError("请指定 --input 与 --output，或指定 --in-dir 与 --out-dir")

    pairs: list[tuple[Path, Path]] = []
    if single:
        if not input_path or not output:
            raise UsageError("单文件模式必须同时给出 --input 和 --output")
        pairs.append((require_input(input_path, "音频"), require_new_output(output, av.AUDIO_EXT)))
    else:
        if not in_dir or not out_dir:
            raise UsageError("批量模式必须同时给出 --in-dir 和 --out-dir")
        src_dir, dst_dir = Path(in_dir), Path(out_dir)
        if not src_dir.is_dir():
            raise StateError(f"输入目录不存在：{src_dir}")
        if not dst_dir.is_dir():
            raise StateError(f"输出目录不存在：{dst_dir}")
        target_ext = None
        if ext is not None:
            norm_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            if norm_ext not in av.AUDIO_EXT:
                raise UsageError(f"--ext「{ext}」不支持，只能是 {'、'.join(sorted(av.AUDIO_EXT))}")
            target_ext = norm_ext
        sources = sorted(p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in av.AUDIO_EXT)
        if not sources:
            raise StateError(f"目录 {src_dir} 中没有可处理的音频文件")
        for s in sources:
            out_name = s.stem + (target_ext or s.suffix.lower())
            pairs.append((s, require_new_output(dst_dir / out_name, av.AUDIO_EXT)))
        require_distinct([t for _, t in pairs])

    if dry_run:
        data = {
            "数量": len(pairs),
            "阈值dBFS": thresh_db,
            "边距毫秒": pad_ms,
            "微淡入淡出毫秒": fade_ms,
            "输出": pairs[0][1] if single else [t for _, t in pairs],
        }
        lines = [f"将对 {len(pairs)} 个音频执行头尾静音裁切（阈值 {thresh_db} dBFS，边距 {pad_ms}ms，淡化 {fade_ms}ms）"]
        return data, lines

    temps: list[TempOutput] = []
    infos: list[dict] = []
    try:
        for src, dst in pairs:
            temp, info = _trim_one_file(src, dst, thresh_db, pad_ms, fade_ms)
            temps.append(temp)
            infos.append(info)
        commit_all(temps)
    except Exception:
        for temp in temps:
            temp.discard()
        raise

    data = {
        "数量": len(infos),
        "阈值dBFS": thresh_db,
        "边距毫秒": pad_ms,
        "微淡入淡出毫秒": fade_ms,
        "结果": infos,
        "输出": pairs[0][1] if single else [t for _, t in pairs],
    }
    lines = [f"已裁切 {len(infos)} 个音频的头尾静音并核验通过："]
    for it in infos:
        lines.append(
            f"  {it['输入']}：{it['原始秒']:.3f}s → {it['净时长秒']:.3f}s"
            f"（去头 {it['裁去开头毫秒']:.0f}ms，去尾 {it['裁去结尾毫秒']:.0f}ms）"
        )
    return data, lines


# ---------- 3. 两段音频波形回归对比 diff ----------


def diff(
    a_path: str,
    b_path: str,
    window: float,
    rel_threshold: float,
) -> tuple[dict, list[str]]:
    """流式分窗逐样本对比两段音频（48kHz 立体声，O(1) 内存），报告整体差值、时长差与显著差异区间。"""
    if not 0.05 <= window <= 5.0:
        raise UsageError("--window 必须在 0.05 到 5.0 秒之间")
    if not -80.0 <= rel_threshold <= -3.0:
        raise UsageError("--rel-threshold 必须在 -80 到 -3 dB 之间")

    src_a = require_input(a_path, "音频 A")
    src_b = require_input(b_path, "音频 B")
    facts_a = av.audio_facts(src_a)
    facts_b = av.audio_facts(src_b)

    sr = 48000
    stride = 2 * 4  # 立体声 float32 每帧 8 字节
    win_n = max(1, int(round(sr * window)))
    chunk_bytes = win_n * stride

    cmd_a = [av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(src_a), "-vn", "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]
    cmd_b = [av._tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(src_b), "-vn", "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]

    na = 0
    nb = 0
    n_cmp = 0
    peak_diff = 0.0
    sum_sq_diff = 0.0
    sum_sq_a = 0.0
    sum_sq_b = 0.0
    win_flags_list: list[bool] = []
    loud_windows: list[dict] = []

    with tempfile.TemporaryFile() as err_fa, tempfile.TemporaryFile() as err_fb:
        pa = subprocess.Popen(cmd_a, stdout=subprocess.PIPE, stderr=err_fa)
        pb = subprocess.Popen(cmd_b, stdout=subprocess.PIPE, stderr=err_fb)
        try:
            assert pa.stdout is not None and pb.stdout is not None
            while True:
                ba = _read_exact(pa.stdout, chunk_bytes)
                bb = _read_exact(pb.stdout, chunk_bytes)
                ca = len(ba) // stride
                cb = len(bb) // stride
                na += ca
                nb += cb
                m = min(ca, cb)
                if m > 0:
                    wa = np.frombuffer(ba[: m * stride], dtype=np.float32).reshape((m, 2)).astype(np.float64)
                    wb = np.frombuffer(bb[: m * stride], dtype=np.float32).reshape((m, 2)).astype(np.float64)
                    wd = wa - wb
                    peak_diff = max(peak_diff, float(np.abs(wd).max()))
                    sq_d = float(np.sum(wd ** 2))
                    sq_a = float(np.sum(wa ** 2))
                    sq_b = float(np.sum(wb ** 2))
                    sum_sq_diff += sq_d
                    sum_sq_a += sq_a
                    sum_sq_b += sq_b

                    ra = math.sqrt(sq_a / (m * 2))
                    rb = math.sqrt(sq_b / (m * 2))
                    flagged = False
                    if max(ra, rb) > 1e-5:
                        rd = math.sqrt(sq_d / (m * 2))
                        r_rel = round(_db(rd) - _db(max(ra, rb)), 2)
                        if r_rel > rel_threshold:
                            flagged = True
                            loud_windows.append({
                                "起秒": round(n_cmp / sr, 2),
                                "止秒": round((n_cmp + m) / sr, 2),
                                "相对差异dB": r_rel,
                                "差值RMS_dBFS": _db(rd),
                            })
                    win_flags_list.append(flagged)
                    n_cmp += m
                if ca == 0 and cb == 0:
                    break
            rc_a, rc_b = pa.wait(), pb.wait()
            err_fa.seek(0)
            err_a = err_fa.read().decode("utf-8", "replace").strip()
            err_fb.seek(0)
            err_b = err_fb.read().decode("utf-8", "replace").strip()
            if rc_a != 0:
                raise StateError(f"解码音频 A 失败：{err_a[-300:]}")
            if rc_b != 0:
                raise StateError(f"解码音频 B 失败：{err_b[-300:]}")
        finally:
            for proc in (pa, pb):
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()

    if n_cmp == 0:
        raise StateError("未能从输入音频解码出可对比样本")

    rms_diff = math.sqrt(sum_sq_diff / (n_cmp * 2))
    rms_a = math.sqrt(sum_sq_a / (n_cmp * 2))
    rms_b = math.sqrt(sum_sq_b / (n_cmp * 2))
    diff_peak_db = _db(peak_diff)
    diff_rms_db = _db(rms_diff)
    ref_rms_db = _db(rms_a)
    # 相对差异以双边较强信号为分母，避免 A 全静音而 B 有声时算出虚假 +110dB
    rel_db = round(diff_rms_db - _db(max(rms_a, rms_b)), 2)
    identical = (na == nb) and (peak_diff == 0.0)
    dur_diff_ms = round(abs(na - nb) * 1000.0 / sr, 2)

    win_flags = np.array(win_flags_list, dtype=bool)
    diff_spans = collect_runs(win_flags, window, min(window * 0.5, n_cmp / float(sr)), n_cmp / float(sr)) if len(win_flags) > 0 else []

    data = {
        "音频A": facts_a,
        "音频B": facts_b,
        "样本数A": na,
        "样本数B": nb,
        "时长差_毫秒": dur_diff_ms,
        "完全一致": identical,
        "差异峰值_dBFS": diff_peak_db,
        "差异RMS_dBFS": diff_rms_db,
        "参考RMS_dBFS": ref_rms_db,
        "相对差异_dB": rel_db,
        "窗口秒": window,
        "相对阈值_dB": rel_threshold,
        "显著差异窗数": len(loud_windows),
        "显著差异区间": diff_spans,
        "显著差异窗样本": loud_windows[:20],
    }
    lines = [
        f"音频对比 {src_a.name} vs {src_b.name}："
        + ("完全一致" if identical else f"存在差异（差值峰值 {diff_peak_db} dBFS，差值 RMS {diff_rms_db} dBFS，相对信号 {rel_db:+.2f} dB）"),
        f"长度对比：A {na / sr:.3f}s（{na} 样本）vs B {nb / sr:.3f}s（{nb} 样本），差 {dur_diff_ms} ms",
        f"显著差异窗（>{rel_threshold} dB，窗长 {window}s）：共 {len(loud_windows)} 窗，归并 {len(diff_spans)} 段",
    ]
    for sp in diff_spans[:8]:
        lines.append(f"  差异段 {sp['起秒']:.2f}s ~ {sp['止秒']:.2f}s（{sp['时长秒']:.2f}s）")
    if len(diff_spans) > 8:
        lines.append(f"  ……其余 {len(diff_spans) - 8} 段见 --json")
    return data, lines


# ---------- 4. 帧级多频段音频包络导出 envelope ----------

_ENVELOPE_EXT = {".json", ".npy"}


def envelope(
    input_path: str,
    output: str,
    fps: float,
    frames: int | None,
    release: float,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """按目标帧率导出 4 通道归一化音频包络 [sub, transient, mid, high] 至 .json 或 .npy。"""
    if not 1.0 <= fps <= 120.0:
        raise UsageError("--fps 必须在 1 到 120 之间")
    if frames is not None and frames < 1:
        raise UsageError("--frames 必须大于等于 1")
    if not 0.0 <= release <= 0.99:
        raise UsageError("--release 必须在 0 到 0.99 之间")

    source = require_input(input_path, "音频")
    out = require_new_output(output, _ENVELOPE_EXT)
    facts = av.audio_facts(source)
    est_frames = frames if frames is not None else max(1, int(round(facts["时长"] * fps)))

    data = {
        "来源": facts,
        "帧率": fps,
        "帧数": est_frames,
        "通道": ["sub", "transient", "mid", "high"],
        "频段定义Hz": {"sub": "20-110", "transient": "60-6000_flux", "mid": "180-1600", "high": "2400-11000"},
        "衰减系数": release,
        "输出": out,
    }
    lines = [f"将按 {fps}fps 提取 {source.name} 的 4 通道音频包络（共 {est_frames} 帧，衰减 {release}）→ {out.name}"]
    if dry_run:
        return data, lines

    sr = 24000
    pcm = _decode_pcm_f32(source, sample_rate=sr, channels=1)[:, 0]
    dur = len(pcm) / float(sr)
    n_frames = frames if frames is not None else max(1, int(round(dur * fps)))

    fft_n = 2048
    half = fft_n // 2
    fft_short = 512
    half_short = fft_short // 2
    padded = np.pad(pcm, (half, half + fft_n), mode="constant")
    freqs = np.fft.rfftfreq(fft_n, d=1.0 / sr)
    m_sub = (freqs >= 20.0) & (freqs <= 110.0)
    m_mid = (freqs >= 180.0) & (freqs <= 1600.0)
    m_high = (freqs >= 2400.0) & (freqs <= 11000.0)
    hann = np.hanning(fft_n).astype(np.float32)

    # 瞬态通道采用 512 采样（21.3ms）短窗 STFT，避免 85ms 长窗把单帧鼓点抹宽
    freqs_short = np.fft.rfftfreq(fft_short, d=1.0 / sr)
    m_flux = (freqs_short >= 60.0) & (freqs_short <= 6000.0)
    hann_short = np.hanning(fft_short).astype(np.float32)

    raw = np.zeros((n_frames, 4), dtype=np.float64)
    centers = np.rint((np.arange(n_frames, dtype=np.float64) + 0.5) * (sr / fps)).astype(np.int64)
    max_start = len(padded) - fft_n
    starts = np.clip(centers, 0, max_start)
    # 短窗中心对齐同一原始样本 c（padded 坐标为 c + half，故短窗起点为 c + half - half_short）
    starts_short = np.clip(centers + (half - half_short), 0, len(padded) - fft_short)

    # 分批执行帧中心对齐 STFT，控制大时长音频内存占用
    batch = 1024
    prev_flux_mag: np.ndarray | None = None
    offsets = np.arange(fft_n, dtype=np.int64)
    offsets_short = np.arange(fft_short, dtype=np.int64)
    for b0 in range(0, n_frames, batch):
        b1 = min(n_frames, b0 + batch)
        idx_mat = starts[b0:b1, None] + offsets[None, :]
        win_batch = padded[idx_mat] * hann
        pow2 = np.abs(np.fft.rfft(win_batch, axis=1)) ** 2

        raw[b0:b1, 0] = np.sqrt(pow2[:, m_sub].mean(axis=1)) if m_sub.any() else 0.0
        raw[b0:b1, 2] = np.sqrt(pow2[:, m_mid].mean(axis=1)) if m_mid.any() else 0.0
        raw[b0:b1, 3] = np.sqrt(pow2[:, m_high].mean(axis=1)) if m_high.any() else 0.0

        # 短窗正向频谱通量（Spectral Flux）：精确刻画相邻帧的重拍起振瞬态
        idx_s = starts_short[b0:b1, None] + offsets_short[None, :]
        cur_flux = np.abs(np.fft.rfft(padded[idx_s] * hann_short, axis=1))[:, m_flux]
        if prev_flux_mag is None:
            prev_mat = np.vstack([cur_flux[0:1], cur_flux[:-1]])
        else:
            prev_mat = np.vstack([prev_flux_mag[None, :], cur_flux[:-1]])
        raw[b0:b1, 1] = np.maximum(0.0, cur_flux - prev_mat).mean(axis=1)
        prev_flux_mag = cur_flux[-1].copy()

    # P99 归一化（上限 1.35 保留高潮瞬态余量）+ 按 60fps 参考时间常数换算的指数回落平滑
    envs = np.zeros((n_frames, 4), dtype=np.float32)
    rel_scales = (1.0, 0.90, 1.04, 0.96)
    fps_exp = 60.0 / fps
    for ch_i, scale in enumerate(rel_scales):
        col = raw[:, ch_i]
        p99 = float(np.percentile(col, 99.0))
        normed = np.clip(col / p99, 0.0, 1.35) if p99 > 1e-8 else np.zeros_like(col)
        rel_60 = min(0.99, release * scale)
        rel_c = (rel_60 ** fps_exp) if rel_60 > 0.0 else 0.0
        if rel_c <= 0.0:
            envs[:, ch_i] = normed.astype(np.float32)
        else:
            val = 0.0
            for fi in range(n_frames):
                x = float(normed[fi])
                val = x if x > val else (val * rel_c + x * (1.0 - rel_c))
                envs[fi, ch_i] = val

    temp = TempOutput(out)
    try:
        if out.suffix.lower() == ".npy":
            with temp.path.open("wb") as fh:
                np.save(fh, envs)
            loaded = np.load(temp.path)
            if loaded.shape != (n_frames, 4):
                raise StateError(f"核验不通过：写出 .npy 形状 {loaded.shape} 与预期 {(n_frames, 4)} 不符")
        else:
            payload = {
                "fps": fps,
                "frames": n_frames,
                "channels": ["sub", "transient", "mid", "high"],
                "envelopes": [[round(float(v), 4) for v in row] for row in envs],
            }
            temp.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            check = json.loads(temp.path.read_text(encoding="utf-8"))
            if len(check.get("envelopes", [])) != n_frames:
                raise StateError(f"核验不通过：写出 .json 帧数与预期 {n_frames} 不符")
        temp.commit()
    finally:
        temp.discard()

    ch_stats = {
        name: {"均值": round(float(envs[:, i].mean()), 4), "峰值": round(float(envs[:, i].max()), 4)}
        for i, name in enumerate(("sub", "transient", "mid", "high"))
    }
    data["帧数"] = n_frames
    data["各通道统计"] = ch_stats
    lines = [
        f"已导出 {n_frames} 帧 × 4 通道包络（{fps}fps，格式 {out.suffix.lower()}）",
        "各通道峰值：" + "，".join(f"{k}={v['峰值']}" for k, v in ch_stats.items()),
    ]
    return data, lines
