"""命令行入口：参数解析、校验顺序、输出与退出码。

校验顺序：
1. 解析完整命令路径和全部参数，拒绝未知参数、长参数缩写、多余位置参数和单值参数重复。
2. 识别 --help、--version。--help 只能单独使用，不做任何业务检查。
3. 检查必填参数和参数组合。
4. 处理模块检查值域、输入文件和输出位置，全部通过后才写文件。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from typing import Callable

from . import __version__
from .errors import MediaError, UsageError

PROG = "media.py"


class Once(argparse.Action):
    """单值参数：重复出现时拒绝。"""

    def __call__(self, parser, namespace, values, option_string=None):
        seen = getattr(namespace, "_seen", set())
        if self.dest in seen:
            raise UsageError(f"参数 {option_string} 只能出现一次")
        seen.add(self.dest)
        namespace._seen = seen
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


class Flag(Once):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=False, **kwargs)


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        translated = (
            message.replace("unrecognized arguments", "无法识别的参数")
            .replace("invalid choice", "无效的选项")
            .replace("expected one argument", "需要一个值")
            .replace("invalid int value", "不是整数")
            .replace("invalid float value", "不是数字")
            .replace("argument", "参数")
        )
        raise UsageError(f"{translated}。用 {self.prog} --help 查看用法")


# (命令路径, 说明, 参数定义, 必填参数, 执行函数, 是否写文件)
COMMANDS: list[tuple] = []


def command(path: str, summary: str, required: tuple[str, ...], writes: bool = True):
    def wrap(build: Callable):
        def register(run: Callable):
            COMMANDS.append((tuple(path.split()), summary, build, required, run, writes))
            return run
        return register
    return wrap


def opt(p, name, help_text, **kwargs):
    p.add_argument(name, action=Once, default=kwargs.pop("default", None), help=help_text, **kwargs)


def many(p, name, help_text):
    p.add_argument(name, action="append", default=[], help=help_text)


# ---------- 图片 ----------


def _b_crop(p):
    opt(p, "--input", "输入图片")
    opt(p, "--output", "输出图片，必须是还不存在的文件")
    opt(p, "--box", "按坐标裁切：x,y,宽,高，原点在左上角")
    opt(p, "--grid", "按格板裁切：行数,列数，与 --cell 一起用")
    opt(p, "--cell", "按格板裁切时取第几行第几列，从 1 起，例如 1,2")
    opt(p, "--gap", "格板的格间隔像素，默认 0", type=int)
    opt(p, "--margin", "格板四周的外边距像素，默认 0", type=int)
    opt(p, "--ratio", "按宽高比居中裁出最大范围，例如 3:4")


@command("image crop", "裁切：按坐标、按格板的一格、或按比例居中，三选一", ("input", "output"))(_b_crop)
def _r_crop(a):
    from . import images
    return images.crop(a.input, a.output, a.box, a.grid, a.cell, a.gap or 0, a.margin or 0, a.ratio, a.dry_run)


def _b_split(p):
    opt(p, "--input", "输入的格板图")
    opt(p, "--out-dir", "输出目录，必须已存在")
    opt(p, "--prefix", "输出文件名前缀，结果命名为 前缀-r行c列.png")
    opt(p, "--grid", "行数,列数")
    opt(p, "--gap", "格间隔像素，默认 0", type=int)
    opt(p, "--margin", "外边距像素，默认 0", type=int)


@command("image split", "把格板按行列全部切开，每格一张", ("input", "out_dir", "prefix", "grid"))(_b_split)
def _r_split(a):
    from . import images
    return images.split(a.input, a.out_dir, a.prefix, a.grid, a.gap or 0, a.margin or 0, a.dry_run)


def _b_grid(p):
    many(p, "--input", "输入图片，按从左到右、从上到下的顺序重复给出，至少 2 张")
    opt(p, "--output", "输出图片")
    opt(p, "--cols", "列数", type=int)
    opt(p, "--cell", "格子尺寸 宽x高，默认取第一张图的尺寸")
    opt(p, "--gap", "格间隔像素，默认 16", type=int)
    opt(p, "--bg", "底色 #RRGGBB，默认 #808080 中性灰")


@command("image grid", "多张图拼成格板，统一底色、格子和间隔", ("output", "cols"))(_b_grid)
def _r_grid(a):
    from . import images
    return images.grid(a.input, a.output, a.cols, a.cell, 16 if a.gap is None else a.gap, a.bg or "#808080", a.dry_run)


def _b_side(p):
    many(p, "--input", "输入图片，按从左到右的顺序重复给出，至少 2 张")
    opt(p, "--output", "输出图片")
    opt(p, "--height", "统一缩放到的高度，默认 1024", type=int)
    opt(p, "--gap", "间隔像素，默认 16", type=int)
    opt(p, "--bg", "底色 #RRGGBB，默认 #808080")
    many(p, "--label", "每张图上方的标签，数量与图片相同，按顺序给出")
    opt(p, "--font", "字体文件。标签含中文且系统里找不到中文字体时必须给")


@command("image side", "几张图缩到同一高度后并排，用于对照查看", ("output",))(_b_side)
def _r_side(a):
    from . import images
    return images.side(a.input, a.output, a.height or 1024, 16 if a.gap is None else a.gap, a.bg or "#808080", a.label, a.font, a.dry_run)


def _b_diff(p):
    opt(p, "--a", "图片 A")
    opt(p, "--b", "图片 B，尺寸必须与 A 相同")
    opt(p, "--region", "关注区域 x,y,宽,高。给出时分别报告区域内和区域外，并判断区域外是否一致")
    opt(p, "--tolerance", "单个通道差值超过多少算不同，0 到 255，默认 0", type=int)
    opt(p, "--heatmap", "差异热图输出路径，必须是还不存在的 PNG 等无损格式")


@command("image diff", "逐像素对比两张同尺寸的图，给出误差、PSNR，可检查指定区域外是否一致", ("a", "b"))(_b_diff)
def _r_diff(a):
    from . import images
    return images.diff(a.a, a.b, a.region, a.tolerance or 0, a.heatmap, a.dry_run)


def _b_replace(p):
    opt(p, "--base", "底图")
    opt(p, "--source", "提供替换内容的来源图")
    opt(p, "--output", "输出图片，必须是 PNG 等无损格式")
    opt(p, "--box", "底图里要被替换的范围 x,y,宽,高")
    opt(p, "--from", "来源图里对应范围的左上角 x,y，默认与 --box 相同")


@command("image replace", "把来源图的一个矩形区域原样换进底图，并核验其余像素未变", ("base", "source", "output", "box"))(_b_replace)
def _r_replace(a):
    from . import images
    return images.replace(a.base, a.source, a.output, a.box, getattr(a, "from"), a.dry_run)


def _b_composite(p):
    opt(p, "--base", "底图")
    opt(p, "--overlay", "叠加图。有透明通道时按透明度混合")
    opt(p, "--output", "输出图片，必须是 PNG 等无损格式")
    opt(p, "--at", "叠加图左上角放在底图的位置 x,y")
    opt(p, "--mask", "灰度遮罩，尺寸与叠加图相同，白色保留叠加图，黑色保留底图")
    opt(p, "--opacity", "整体不透明度，大于 0 且不超过 1，默认 1", type=float)


@command("image composite", "按像素合成：按透明通道、遮罩和不透明度把叠加图混合进底图，并核验其余像素未变", ("base", "overlay", "output", "at"))(_b_composite)
def _r_composite(a):
    from . import images
    return images.composite(a.base, a.overlay, a.output, a.at, a.mask, 1.0 if a.opacity is None else a.opacity, a.dry_run)


def _b_fit(p):
    opt(p, "--input", "输入图片")
    opt(p, "--output", "输出图片")
    opt(p, "--size", "目标尺寸 宽x高，例如 1344x768")
    opt(p, "--mode", "contain 等比缩放后补边，cover 等比缩放后居中裁掉多余部分，stretch 直接拉伸。默认 contain")
    opt(p, "--bg", "contain 补边的颜色 #RRGGBB，默认 #808080")


@command("image fit", "缩放到目标尺寸：补边、裁切或拉伸三选一", ("input", "output", "size"))(_b_fit)
def _r_fit(a):
    from . import images
    return images.fit(a.input, a.output, a.size, a.mode or "contain", a.bg or "#808080", a.dry_run)


def _b_inspect(p):
    opt(p, "--input", "输入图片")
    opt(p, "--bg-tolerance", "无透明通道时判定与四角纯底色相近的容差，0 到 60，默认 12", type=int)
    opt(p, "--top-colors", "提取主色数量，1 到 10，默认 5", type=int)


@command("image inspect", "只读体检图片：尺寸、32倍数状态、透明占比、主体精确 bbox、留白与主色", ("input",), writes=False)(_b_inspect)
def _r_inspect(a):
    from . import images
    return images.inspect(a.input, 12 if a.bg_tolerance is None else a.bg_tolerance, 5 if a.top_colors is None else a.top_colors)


def _b_check_seq(p):
    opt(p, "--in-dir", "序列帧目录")
    opt(p, "--pattern", "可选：文件名通配（frame_*.png）、printf 模板（frame_%%05d.png）或前缀")
    opt(p, "--expected-count", "可选：期望总帧数", type=int)
    opt(p, "--start-index", "可选：期望起始编号（如 0 或 1）", type=int)
    opt(p, "--size", "可选：期望分辨率 宽x高（如 1920x1080）")
    opt(p, "--min-bytes", "单帧最小有效字节数，默认 64", type=int)
    p.add_argument("--check-black", action=Flag, dest="check_black", help="开启全黑帧快速抽检（仅告警不判损坏）")
    opt(p, "--black-luma", "配合 --check-black，平均亮度低于此值记为疑似黑帧，0 到 64，默认 4.0", type=float)


@command("image check-seq", "只读校验序列帧：编号连续性、0字节与PNG/JPEG文件尾完整性、分辨率一致性与可选黑帧抽检", ("in_dir",), writes=False)(_b_check_seq)
def _r_check_seq(a):
    from . import images
    return images.check_seq(
        a.in_dir, a.pattern, a.expected_count, a.start_index, a.size,
        64 if a.min_bytes is None else a.min_bytes,
        bool(a.check_black),
        4.0 if a.black_luma is None else a.black_luma,
    )


def _b_chroma_key(p):
    opt(p, "--input", "绿底/品红底/纯色底原图")
    opt(p, "--output", "输出透明图片 .png、.webp、.tif 或 .tiff")
    opt(p, "--key", "背景色模式：green（默认）、magenta 或 #RRGGBB 纯色")
    opt(p, "--low", "软边缘下阈值（0..255），绿/品红默认 25，纯色默认 18", type=float)
    opt(p, "--high", "软边缘上阈值（0..255），绿/品红默认 150，纯色默认 48", type=float)
    opt(p, "--strong", "边界漫水强背景阈值（0..255），绿/品红默认 70，纯色默认等于 --low", type=float)
    opt(p, "--edge-band", "边缘过渡与去溢色带宽像素，0 到 20，默认 4", type=int)
    opt(p, "--trim-pad", "可选：抠像后按透明通道紧致裁边并保留的四周留白像素（>=0）", type=int)
    p.add_argument("--keep-interior", action=Flag, dest="keep_interior", help="仅抠与画布外边界连通的背景，保护主体内部封闭同色区域")


@command("image chroma-key", "纯绿/品红/纯色底确定性边界漫水抠像、边缘去溢色与可选紧致裁边（非自然照片抠图）", ("input", "output"))(_b_chroma_key)
def _r_chroma_key(a):
    from . import images
    return images.chroma_key(
        a.input, a.output, a.key or "green", a.low, a.high, a.strong,
        4 if a.edge_band is None else a.edge_band,
        a.trim_pad, bool(a.keep_interior), a.dry_run,
    )


def _b_split_sprites(p):
    opt(p, "--input", "已带透明通道的精灵/道具拼版图")
    opt(p, "--out-dir", "输出目录，必须已存在")
    opt(p, "--prefix", "按序号命名输出文件名前缀，生成 前缀-01.png ...（与 --names 二选一）")
    opt(p, "--names", "逗号分隔的精灵名称，数量必须与检出精灵数一致（与 --prefix 二选一）")
    opt(p, "--alpha-thresh", "判定前景的透明阈值，1 到 255，默认 40", type=int)
    opt(p, "--min-area", "过滤噪点的最小连通域面积（像素），默认 200", type=int)
    opt(p, "--pad", "每个精灵四周留白像素，0 到 128，默认 6", type=int)
    opt(p, "--row-band", "同行排序聚类高度（像素），不给则自动按中位高度估算", type=int)


@command("image split-sprites", "按透明通道连通域自动拆出精灵/道具拼版，逐个隔离裁切并原子落盘", ("input", "out_dir"))(_b_split_sprites)
def _r_split_sprites(a):
    from . import images
    return images.split_sprites(
        a.input, a.out_dir, a.prefix, a.names,
        40 if a.alpha_thresh is None else a.alpha_thresh,
        200 if a.min_area is None else a.min_area,
        6 if a.pad is None else a.pad,
        a.row_band, a.dry_run,
    )


# ---------- 视频与音频 ----------


def _b_vinfo(p):
    opt(p, "--input", "视频文件")


@command("video info", "视频的宽高、帧率、准确帧数、时长和音轨", ("input",), writes=False)(_b_vinfo)
def _r_vinfo(a):
    from . import av
    return av.video_info(a.input)


def _b_trim(p):
    opt(p, "--input", "视频文件")
    opt(p, "--output", "输出视频 .mp4、.mov 或 .mkv")
    opt(p, "--start-frame", "保留的第一帧，从 0 起", type=int)
    opt(p, "--end-frame", "保留的最后一帧，包含在内", type=int)


@command("video trim", "按帧号裁切，画面和声音一起裁，并核验输出帧数", ("input", "output", "start_frame", "end_frame"))(_b_trim)
def _r_trim(a):
    from . import av
    return av.trim(a.input, a.output, a.start_frame, a.end_frame, a.dry_run)


def _b_concat(p):
    many(p, "--input", "视频文件，按拼接顺序重复给出，至少 2 段")
    opt(p, "--output", "输出视频 .mp4、.mov 或 .mkv")


@command("video concat", "按顺序拼接视频，先核对宽高和帧率一致，并核验输出帧数", ("output",))(_b_concat)
def _r_concat(a):
    from . import av
    return av.concat(a.input, a.output, a.dry_run)


def _b_cuts(p):
    opt(p, "--input", "视频文件")
    opt(p, "--threshold", "画面变化分数超过多少算切点，0 到 1 之间，默认 0.25", type=float)
    opt(p, "--min-shot", "最短镜头秒数，距上一个切点不足这个时长的变化不算切点，默认 0.5", type=float)
    opt(p, "--sheet", "可选：写出镜头总览图的路径，每个镜头取开头、中段、结尾 3 帧")


@command("video cuts", "检测镜头切点，列出每个镜头的起止帧和时长，可选写出镜头总览图", ("input",))(_b_cuts)
def _r_cuts(a):
    from . import av
    return av.cuts(a.input, 0.25 if a.threshold is None else a.threshold, 0.5 if a.min_shot is None else a.min_shot, a.sheet, a.dry_run)


def _b_review_clip(p):
    opt(p, "--input", "视频文件")
    opt(p, "--output", "单段模式输出视频 .mp4、.mov 或 .mkv（配 --start、--duration）")
    opt(p, "--start", "单段起点秒数", type=float)
    opt(p, "--duration", "单段时长秒数", type=float)
    opt(p, "--spans", "批量区间：起点秒:时长秒，多个用逗号分隔，例如 62:22,134:11（配 --out-dir、--prefix）")
    opt(p, "--out-dir", "批量输出目录，必须已存在")
    opt(p, "--prefix", "批量输出文件名前缀，生成 前缀-01.mp4 ...")
    opt(p, "--height", "审片输出高度（不放大原片），120 到 2160，默认 720", type=int)
    opt(p, "--fps", "审片帧率上限，1 到 120，默认 30", type=int)
    opt(p, "--crf", "H.264 画质，12 到 35，默认 22", type=int)
    p.add_argument("--burn-tc", action=Flag, dest="burn_tc", help="在左上角烧录原片绝对时码（HH:MM:SS.mmm），方便多模态观看时精确报点")


@command("video review-clip", "快速切出轻量带音轨审片视频（支持多段批量与烧录绝对时码），供多模态直接观看核验", ("input",))(_b_review_clip)
def _r_review_clip(a):
    from . import video_extra
    return video_extra.review_clip(
        a.input, a.output, a.start, a.duration, a.spans, a.out_dir, a.prefix,
        720 if a.height is None else a.height,
        30 if a.fps is None else a.fps,
        22 if a.crf is None else a.crf,
        bool(a.burn_tc), a.dry_run,
    )


def _b_frames(p):
    opt(p, "--input", "视频文件")
    opt(p, "--at", "按秒数抽帧，逗号分隔，例如 78.98,80.35")
    opt(p, "--frames", "按精确帧号抽帧（从 0 起），逗号分隔，例如 4739,4740")
    opt(p, "--cut-at", "切点秒数：自动抽切点前 1 帧与后 1 帧对比并计算跳变热图", type=float)
    opt(p, "--cut-frame", "切点帧号（>=1）：自动抽切点前 1 帧与当帧对比并计算跳变热图", type=int)
    opt(p, "--output", "输出单图、多帧横排对照图或切点 3 格跳变对照图")
    opt(p, "--out-dir", "逐张保存无损 PNG 的目录（配 --prefix）")
    opt(p, "--prefix", "逐张保存文件名前缀（配 --out-dir）")
    opt(p, "--height", "拼图时统一缩放到该高度，120 到 2160，默认 540", type=int)


@command("video frames", "按秒或帧号精准抽帧，或抽取转场切点前后相邻两帧输出像素跳变热图与对照图", ("input",))(_b_frames)
def _r_frames(a):
    from . import video_extra
    return video_extra.frames(
        a.input, a.at, a.frames, a.cut_at, a.cut_frame,
        a.output, a.out_dir, a.prefix,
        540 if a.height is None else a.height, a.dry_run,
    )


def _b_audit(p):
    opt(p, "--input", "视频文件")
    opt(p, "--sample-fps", "动态体检抽样帧率，0.5 到 15，默认 4.0", type=float)
    opt(p, "--roi", "动态检测相对关注区 x,y,w,h，默认 0,0.08,1,0.76（自动避开顶部与底部字幕区）")
    opt(p, "--static-threshold", "低动态平静段判定阈值（帧间像素均差低于此值且有微动），默认 0.35", type=float)
    opt(p, "--static-sec", "连续真死帧或低动态段超过此秒数记入区间，默认 2.5", type=float)
    opt(p, "--bitrate-window", "码率统计窗口秒数，默认 1.0", type=float)
    opt(p, "--bitrate-limit", "码率暴涨绝对告警阈值（Mbps），默认 25.0", type=float)
    opt(p, "--bitrate-spike-ratio", "码率暴涨相对均值倍数阈值（且 >=12Mbps 生效），默认 3.5", type=float)
    opt(p, "--max-gop", "最大关键帧间隔告警阈值（秒），默认 5.0", type=float)
    opt(p, "--sheet", "可选：写出 4x6 全片体检联络表的图片路径（含时刻、动态、亮度与码率标注）")
    p.add_argument("--no-audio-check", action=Flag, dest="no_audio_check", help="跳过音轨响度与真峰值体检，加速纯画面巡检")


@command("video audit", "全片综合体检：滑窗码率暴涨、长 GOP、播放兼容（yuv420p/faststart/VFR）、真卡死死帧、黑白闪与音轨健康", ("input",))(_b_audit)
def _r_audit(a):
    from . import video_extra
    return video_extra.audit(
        a.input,
        4.0 if a.sample_fps is None else a.sample_fps,
        a.roi or "0,0.08,1,0.76",
        0.35 if a.static_threshold is None else a.static_threshold,
        2.5 if a.static_sec is None else a.static_sec,
        1.0 if a.bitrate_window is None else a.bitrate_window,
        25.0 if a.bitrate_limit is None else a.bitrate_limit,
        3.5 if a.bitrate_spike_ratio is None else a.bitrate_spike_ratio,
        5.0 if a.max_gop is None else a.max_gop,
        a.sheet, bool(a.no_audio_check), a.dry_run,
    )


def _b_mux(p):
    opt(p, "--video", "输入视频（取视频轨，无损复制）")
    opt(p, "--audio", "输入音频（取音频轨）")
    opt(p, "--output", "输出视频 .mp4、.mov 或 .mkv")
    opt(p, "--max-drift", "允许的音画最大时长差（秒），默认 0.25", type=float)
    opt(p, "--align", "对齐策略：strict 超差拒写（默认）、trim-audio 截短过长音频、pad-audio 补长过短音频、auto 长截短补")


@command("video mux", "无损复制视频轨并合流音轨，落盘前严格核验音画时长对齐", ("video", "audio", "output"))(_b_mux)
def _r_mux(a):
    from . import video_extra
    return video_extra.mux(a.video, a.audio, a.output, 0.25 if a.max_drift is None else a.max_drift, a.align or "strict", a.dry_run)


def _b_vdiff(p):
    opt(p, "--a", "视频 A（参考/旧版）")
    opt(p, "--b", "视频 B（新版/重压版）")
    opt(p, "--width", "对比缩放宽度（高度按比例取偶数），64 到 1920，默认 480", type=int)
    opt(p, "--pixel-threshold", "RGB 单通道最大差超过此值计为变化像素，0 到 255，默认 12", type=int)
    opt(p, "--changed-pct", "单帧变化像素占比超过此百分比记为变化帧，0 到 100，默认 0.05", type=float)


@command("video diff", "只读逐帧对比两段视频，精确列出变化时间段与未变化基线误差", ("a", "b"), writes=False)(_b_vdiff)
def _r_vdiff(a):
    from . import video_extra
    return video_extra.diff(
        a.a, a.b,
        480 if a.width is None else a.width,
        12 if a.pixel_threshold is None else a.pixel_threshold,
        0.05 if a.changed_pct is None else a.changed_pct,
    )


def _b_deliver(p):
    opt(p, "--input", "视频重编模式输入视频")
    opt(p, "--seq-dir", "序列帧编码模式输入目录（先自动完整性校验）")
    opt(p, "--pattern", "序列帧模式可选：文件通配/模板/前缀")
    opt(p, "--fps", "序列帧模式帧率，1 到 120", type=float)
    opt(p, "--audio", "序列帧模式可选：合流音轨文件")
    opt(p, "--output", "输出视频 .mp4、.mov 或 .mkv（prores 预设须为 .mov）")
    opt(p, "--preset", "交付预设：web-1080p（默认）、master-2k、master-4k、2pass、prores")
    opt(p, "--crf", "覆盖 CRF 预设画质，10 到 32", type=int)
    opt(p, "--maxrate", "覆盖 VBV 码率上限（Mbps），缓冲自动取 2 倍", type=float)
    opt(p, "--bitrate", "2pass 预设目标平均码率（Mbps），默认 8.0", type=float)
    opt(p, "--gop-sec", "关键帧固定间隔秒数，0.5 到 5.0，默认 1.0", type=float)
    opt(p, "--speed", "x264 编码速度档：fast、medium（默认）、slow")
    opt(p, "--audio-bitrate", "AAC 音频码率（kbps），128 到 320，默认随预设", type=int)


@command("video deliver", "VBV 限流、固定 GOP、bt709、yuv420p 与 faststart 合规交付编码（支持视频重编或序列帧直压）", ("output",))(_b_deliver)
def _r_deliver(a):
    from . import video_extra
    return video_extra.deliver(
        a.input, a.seq_dir, a.pattern, a.fps, a.audio, a.output,
        a.preset or "web-1080p", a.crf, a.maxrate, a.bitrate,
        1.0 if a.gop_sec is None else a.gop_sec,
        a.speed or "medium", a.audio_bitrate, a.dry_run,
    )


def _b_ainfo(p):
    opt(p, "--input", "音频文件，或带音轨的视频")


@command("audio info", "音频的时长、采样率、声道和响度", ("input",), writes=False)(_b_ainfo)
def _r_ainfo(a):
    from . import av
    return av.audio_info(a.input)


def _b_cut(p):
    opt(p, "--input", "音频文件，或带音轨的视频")
    opt(p, "--output", "输出音频 .wav、.flac、.mp3 或 .m4a")
    opt(p, "--start", "起点秒数", type=float)
    opt(p, "--duration", "长度秒数", type=float)


@command("audio cut", "按秒截取音频，并核验输出时长", ("input", "output", "start", "duration"))(_b_cut)
def _r_cut(a):
    from . import av
    return av.cut(a.input, a.output, a.start, a.duration, a.dry_run)


def _b_loud(p):
    opt(p, "--input", "音频文件，或带音轨的视频")
    opt(p, "--output", "输出音频 .wav、.flac、.mp3 或 .m4a")
    opt(p, "--target", "目标综合响度 LUFS，-40 到 -5，默认 -16", type=float)


@command("audio loudnorm", "EBU R128 统一到目标响度（优先二遍线性，如实报告实际执行模式及处理前后响度与真峰值）", ("input", "output"))(_b_loud)
def _r_loud(a):
    from . import av
    return av.loudnorm(a.input, a.output, -16.0 if a.target is None else a.target, a.dry_run)


def _b_analyze(p):
    opt(p, "--input", "音频文件，或带音轨的视频")
    opt(p, "--window", "分窗能量统计步长（秒），0.1 到 5.0，默认 0.5", type=float)
    opt(p, "--silence-db", "静音停顿判定阈值（dBFS），-80 到 -5，默认 -42", type=float)
    opt(p, "--min-silence", "最短静音停顿秒数，默认 0.35", type=float)
    opt(p, "--top-drops", "返回最多几个低频鼓点/能量突增候选点，0 到 20，默认 5", type=int)


@command("audio analyze", "分析音频能量曲线、削顶破音、静音停顿、BGM 鼓点突增落点与粗略 BPM", ("input",), writes=False)(_b_analyze)
def _r_analyze(a):
    from . import audio_extra
    return audio_extra.analyze(
        a.input,
        0.5 if a.window is None else a.window,
        -42.0 if a.silence_db is None else a.silence_db,
        0.35 if a.min_silence is None else a.min_silence,
        5 if a.top_drops is None else a.top_drops,
    )


def _b_trim_silence(p):
    opt(p, "--input", "单文件模式输入音频")
    opt(p, "--output", "单文件模式输出音频 .wav、.flac、.mp3 或 .m4a")
    opt(p, "--in-dir", "批量模式输入目录（扫描音频文件）")
    opt(p, "--out-dir", "批量模式输出目录，必须已存在")
    opt(p, "--ext", "批量模式统一输出扩展名，例如 .wav；不给则沿用原扩展名")
    opt(p, "--thresh-db", "静音判定阈值（dBFS），-80 到 -5，默认 -42", type=float)
    opt(p, "--pad-ms", "保留头尾呼吸边距（毫秒），0 到 500，默认 28", type=float)
    opt(p, "--fade-ms", "首尾防咔哒余弦微淡入淡出（毫秒），0 到 100，默认 8", type=float)


@command("audio trim-silence", "确定性裁去音频头尾静音并加微淡入淡出，支持单文件或目录原子批处理", ())(_b_trim_silence)
def _r_trim_silence(a):
    from . import audio_extra
    return audio_extra.trim_silence(
        a.input, a.output, a.in_dir, a.out_dir, a.ext,
        -42.0 if a.thresh_db is None else a.thresh_db,
        28.0 if a.pad_ms is None else a.pad_ms,
        8.0 if a.fade_ms is None else a.fade_ms,
        a.dry_run,
    )


def _b_adiff(p):
    opt(p, "--a", "音频或带音轨视频 A")
    opt(p, "--b", "音频或带音轨视频 B")
    opt(p, "--window", "分窗统计步长（秒），0.05 到 5.0，默认 0.25", type=float)
    opt(p, "--rel-threshold", "差值相对信号超过此阈值记为显著差异窗（dB），-80 到 -3，默认 -30", type=float)


@command("audio diff", "只读逐样本对比两段音频（48kHz 立体声），报告整体差值、时长差与显著差异区间", ("a", "b"), writes=False)(_b_adiff)
def _r_adiff(a):
    from . import audio_extra
    return audio_extra.diff(
        a.a, a.b,
        0.25 if a.window is None else a.window,
        -30.0 if a.rel_threshold is None else a.rel_threshold,
    )


def _b_envelope(p):
    opt(p, "--input", "音频文件，或带音轨的视频")
    opt(p, "--output", "输出包络文件 .json 或 .npy")
    opt(p, "--fps", "目标视频帧率，1 到 120，默认 60", type=float)
    opt(p, "--frames", "可选：精确输出总帧数（>=1），不给则按音频时长与帧率计算", type=int)
    opt(p, "--release", "指数衰减平滑系数（以 60fps 为参考时间常数自动按 --fps 换算），0 到 0.99，默认 0.85", type=float)


@command("audio envelope", "按目标帧率导出 4 通道归一化音频包络 [sub, transient, mid, high] 至 .json 或 .npy", ("input", "output"))(_b_envelope)
def _r_envelope(a):
    from . import audio_extra
    return audio_extra.envelope(
        a.input, a.output,
        60.0 if a.fps is None else a.fps,
        a.frames,
        0.85 if a.release is None else a.release,
        a.dry_run,
    )


# ---------- 解析与执行 ----------

_CONTROL = {"help", "json", "dry_run", "show_version", "show_catalog", "cmd0", "cmd1", "_seen"}
# 至少要给几次的列表参数
_MIN_LIST = {("image", "grid"): ("input", 2), ("image", "side"): ("input", 2), ("video", "concat"): ("input", 2)}


def _common(p, writes: bool, leaf: bool):
    p.add_argument("-h", "--help", action=Flag, dest="help", help="显示本命令的用法")
    if leaf:
        p.add_argument("--json", action=Flag, dest="json", help="以 JSON 输出，供程序读取")
    if writes:
        p.add_argument("--dry-run", action=Flag, dest="dry_run", help="只检查参数和输入并显示将要做什么，不写文件")


def build_parser():
    root = Parser(prog=PROG, description="图片、视频、音频的确定性处理。只写新文件，不覆盖，不删除。")
    _common(root, writes=False, leaf=False)
    root.add_argument("--version", action=Flag, dest="show_version", help="显示版本")
    root.add_argument("--catalog", action=Flag, dest="show_catalog", help="列出全部可用命令及参数契约（可配 --json）")
    root.add_argument("--json", action=Flag, dest="json", help="配合 --catalog 以 JSON 输出能力目录")
    sub = root.add_subparsers(dest="cmd0", metavar="对象", parser_class=Parser)
    groups, parsers, leaves = {}, {(): root}, {}
    for path, summary, build, required, run, writes in COMMANDS:
        group = path[0]
        if group not in groups:
            gp = sub.add_parser(group, help=f"{group} 的命令", prog=f"{PROG} {group}")
            _common(gp, writes=False, leaf=False)
            groups[group] = gp.add_subparsers(dest="cmd1", metavar="命令", parser_class=Parser)
            parsers[(group,)] = gp
        leaf = groups[group].add_parser(path[1], help=summary, description=summary, prog=f"{PROG} {' '.join(path)}",
                                        formatter_class=argparse.RawDescriptionHelpFormatter)
        build(leaf)
        _common(leaf, writes=writes, leaf=True)
        notes = []
        if required:
            notes.append("必填参数：" + "、".join("--" + n.replace("_", "-") for n in required))
        if path in _MIN_LIST:
            name, count = _MIN_LIST[path]
            notes.append(f"--{name} 至少给 {count} 次")
        if writes:
            notes.append("只写新文件，输出已存在时拒绝执行；--dry-run 只检查不写")
        leaf.epilog = "\n".join(notes)
        parsers[path] = leaf
        leaves[path] = (leaf, required, run)
    return root, parsers, leaves


def _build_catalog(leaves: dict) -> tuple[dict, list[str]]:
    items = []
    lines = [f"{PROG} {__version__} 能力目录（共 {len(COMMANDS)} 条确定性命令）："]
    for path, summary, _, required, _, writes in COMMANDS:
        leaf = leaves[path][0]
        opts = [
            act.option_strings[-1]
            for act in leaf._actions
            if act.option_strings and act.dest not in ("help", "json", "dry_run")
        ]
        cmd_name = " ".join(path)
        items.append({
            "命令": cmd_name,
            "说明": summary,
            "只读": not writes,
            "必填参数": ["--" + n.replace("_", "-") for n in required],
            "全部参数": opts,
        })
        lines.append(f"  {cmd_name:20s}  [{'只读' if not writes else '写新文件'}] {summary}")
    return {"版本": __version__, "命令数": len(items), "命令": items}, lines


def _given(args) -> list[str]:
    seen = sorted(d for d in getattr(args, "_seen", set()) if d not in _CONTROL)
    lists = [d for d, v in vars(args).items() if d not in _CONTROL and isinstance(v, list) and v]
    return seen + lists


def run(argv: list[str], out=None, err=None) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    as_json = "--json" in argv
    try:
        root, parsers, leaves = build_parser()
        args = root.parse_args(argv)
        path = tuple(p for p in (args.cmd0, getattr(args, "cmd1", None)) if p)
        if args.show_version:
            if path or args.help or args.show_catalog or args.json:
                raise UsageError("--version 只能单独使用：media.py --version")
            print(f"{PROG} {__version__}", file=out)
            return 0
        if args.show_catalog:
            if path or args.help:
                raise UsageError("--catalog 只能在根命令使用：media.py --catalog [--json]")
            data, lines = _build_catalog(leaves)
            _emit(out, as_json, "catalog", False, data, lines)
            return 0
        if args.help or path not in leaves:
            if args.help and (_given(args) or getattr(args, "dry_run", False) or getattr(args, "json", False)):
                raise UsageError("--help 只能单独使用，不能和其他参数一起给出")
            if not args.help:
                raise UsageError(f"缺少{'命令' if path else '对象和命令'}。用 {parsers.get(path, root).prog} --help 查看")
            print(parsers.get(path, root).format_help(), file=out)
            return 0

        leaf, required, runner = leaves[path]
        missing = [n for n in required if getattr(args, n, None) in (None, "")]
        if missing:
            raise UsageError("缺少必填参数：" + "、".join("--" + n.replace("_", "-") for n in missing) + f"。用 {leaf.prog} --help 查看")
        if path in _MIN_LIST:
            name, count = _MIN_LIST[path]
            if len(getattr(args, name)) < count:
                raise UsageError(f"--{name} 至少要给 {count} 次")
        if not hasattr(args, "dry_run"):
            args.dry_run = False
        data, lines = runner(args)
        _emit(out, as_json, " ".join(path), args.dry_run, data, lines)
        return 0
    except MediaError as error:
        if as_json:
            print(json.dumps({"ok": False, "error": {"type": type(error).__name__, "message": str(error)}}, ensure_ascii=False, indent=2), file=out)
        else:
            print(f"错误：{error}", file=err)
        return error.exit_code


def _emit(out, as_json, name, dry_run, data, lines):
    if as_json:
        print(json.dumps({"ok": True, "command": name, "dry_run": dry_run, "data": data}, ensure_ascii=False, default=str, indent=2), file=out)
        return
    if dry_run:
        print("【预演，没有写任何文件】", file=out)
    for line in lines:
        print(line, file=out)
    target = data.get("输出") if isinstance(data, dict) else None
    if target and not dry_run:
        if isinstance(target, list):
            print(f"已写出：{len(target)} 个文件", file=out)
        else:
            print(f"已写出：{target}", file=out)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    return run(sys.argv[1:])
