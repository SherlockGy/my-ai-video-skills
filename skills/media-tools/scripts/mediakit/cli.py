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


@command("audio loudnorm", "统一到目标响度，报告处理前后的响度", ("input", "output"))(_b_loud)
def _r_loud(a):
    from . import av
    return av.loudnorm(a.input, a.output, -16.0 if a.target is None else a.target, a.dry_run)


# ---------- 解析与执行 ----------

_CONTROL = {"help", "json", "dry_run", "show_version", "cmd0", "cmd1", "_seen"}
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
            if path or args.help:
                raise UsageError("--version 只能单独使用：media.py --version")
            print(f"{PROG} {__version__}", file=out)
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
    if target and not isinstance(target, list) and not dry_run:
        print(f"已写出：{target}", file=out)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    return run(sys.argv[1:])
