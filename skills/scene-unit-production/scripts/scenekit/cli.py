"""命令行入口：参数解析、校验顺序、输出与退出码。

校验顺序：
1. 解析完整命令路径和全部参数，拒绝未知参数、多余位置参数和单值参数重复。
2. 识别 --help、--version 控制模式。--help 只能单独使用，不做任何业务检查。
3. 检查必填参数和参数组合。
4. 业务模块检查值域、文件和台账状态，全部通过后才执行改动。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import Callable

from . import __version__, assets, checks, frames, ledger, prompts, videos
from . import templates as T
from .errors import SceneKitError, StateError, UsageError
from .layout import Scene
from .plan import Plan

PROG = "scene.py"
LOG_DEFAULT, LOG_MAX = 5, 50
LIMIT_DEFAULT, LIMIT_MAX = 20, 200


class Once(argparse.Action):
    """单值参数：重复出现时拒绝，不静默取第一个或最后一个。"""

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
    """解析失败时抛出 UsageError，由顶层统一输出中文说明和退出码。"""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        translated = (
            message.replace("unrecognized arguments", "无法识别的参数")
            .replace("the following arguments are required", "缺少参数")
            .replace("invalid choice", "无效的选项")
            .replace("expected one argument", "需要一个值")
            .replace("argument", "参数")
        )
        raise UsageError(f"{translated}。用 {self.prog} --help 查看用法")


# ---------- 命令表 ----------

# 每条叶子命令：(命令路径, 说明, 参数定义函数, 必填参数, 执行函数, 是否有改动)
Command = tuple[tuple[str, ...], str, Callable, tuple[str, ...], Callable, bool]
COMMANDS: list[Command] = []


def command(path: str, summary: str, required: tuple[str, ...] = (), mutating: bool = True):
    def wrap(build):
        def register(run):
            COMMANDS.append((tuple(path.split()), summary, build, required, run, mutating))
            return run

        return register

    return wrap


def opt(parser: argparse.ArgumentParser, name: str, help_text: str, **kwargs) -> None:
    parser.add_argument(name, action=Once, default=kwargs.pop("default", None), help=help_text, **kwargs)


def scene_opt(parser):
    opt(parser, "--scene", "场景目录，即 场景-{编号}-{名称} 这一层")


def step_opt(parser, help_text="所在步骤：" + "、".join(T.PROGRESS_STEPS)):
    opt(parser, "--step", help_text)


# ---------- 进度台账 ----------


def _b_init(p):
    opt(p, "--root", "工作目录，场景目录建在它下面")
    opt(p, "--id", "场景编号，例如 01")
    opt(p, "--name", "场景名称，例如 化妆间")
    opt(p, "--request-file", "保存用户原话的文本文件，原样写入原始需求")


@command("init", "建立场景目录、进度台账、剧本、分镜表和提示词目录", ("root", "id", "name", "request_file"))(_b_init)
def _r_init(args, plan_box):
    plan, scene_dir = ledger.init_scene(Path(args.root).resolve(), args.id, args.name, Path(args.request_file))
    plan_box.append(plan)
    return {"场景目录": scene_dir}, [f"场景目录：{scene_dir}"]


def _b_status(p):
    scene_opt(p)
    opt(p, "--logs", f"显示最近几条流水，默认 {LOG_DEFAULT}，最多 {LOG_MAX}", type=int)
    opt(p, "--limit", f"待办和未完成资产各显示几条，默认 {LIMIT_DEFAULT}，最多 {LIMIT_MAX}", type=int)


@command("status", "断点摘要：当前步骤、待办、未完成资产、各段状态、最近流水", ("scene",), mutating=False)(_b_status)
def _r_status(args, plan_box):
    logs = _bounded_int(args.logs, LOG_DEFAULT, LOG_MAX, "--logs", minimum=0)
    limit = _bounded_int(args.limit, LIMIT_DEFAULT, LIMIT_MAX, "--limit")
    data = checks.summarize(Scene(Path(args.scene)), logs, limit)
    return data, _status_lines(data)


def _b_log(p):
    scene_opt(p)
    step_opt(p)
    opt(p, "--did", "做了什么")
    opt(p, "--result", "结果")
    opt(p, "--files", "涉及的文件或资产")
    opt(p, "--next", "下一步")


@command("log add", "在进度台账的流水末尾追加一行", ("scene", "step", "did", "result"))(_b_log)
def _r_log(args, plan_box):
    scene, plan = _open(args, plan_box)
    number = ledger.add_log(plan, scene, args.step, args.did, args.result, args.files or "", args.next or "")
    return {"序号": number}, [f"流水第 {number} 条"]


def _b_clarify(p):
    scene_opt(p)
    step_opt(p)
    opt(p, "--question", "问题或背景")
    opt(p, "--answer", "用户的答复，照录要点")
    opt(p, "--impact", "影响：改变了哪个步骤、哪项资产或哪条规则")


@command("clarify add", "在补充澄清末尾追加一行", ("scene", "step", "question", "answer", "impact"))(_b_clarify)
def _r_clarify(args, plan_box):
    scene, plan = _open(args, plan_box)
    number = ledger.add_clarify(plan, scene, args.step, args.question, args.answer, args.impact)
    return {"序号": number}, [f"补充澄清第 {number} 条"]


def _b_todo_add(p):
    scene_opt(p)
    opt(p, "--item", "待办事项")
    opt(p, "--owner", "等谁：" + "、".join(T.TODO_OWNERS))
    step_opt(p, "来源步骤：" + "、".join(T.PROGRESS_STEPS))


@command("todo add", "登记一条待办", ("scene", "item", "owner", "step"))(_b_todo_add)
def _r_todo_add(args, plan_box):
    scene, plan = _open(args, plan_box)
    number = ledger.add_todo(plan, scene, args.item, args.owner, args.step)
    return {"序号": number}, [f"待办第 {number} 条：{args.item}"]


def _b_todo_done(p):
    scene_opt(p)
    opt(p, "--number", "待办的序号", type=int)


@command("todo done", "把一条待办标为已完成", ("scene", "number"))(_b_todo_done)
def _r_todo_done(args, plan_box):
    scene, plan = _open(args, plan_box)
    row = ledger.finish_todo(plan, scene, args.number)
    return {"序号": args.number, "事项": row["事项"]}, [f"待办 {args.number} 已完成：{row['事项']}"]


def _b_progress(p):
    scene_opt(p)
    step_opt(p)
    opt(p, "--status", "状态：" + "、".join(T.PROGRESS_STATUSES))
    opt(p, "--note", "备注。给出时覆盖原备注")


@command("progress set", "修改进度表里某一步的状态", ("scene", "step", "status"))(_b_progress)
def _r_progress(args, plan_box):
    scene, plan = _open(args, plan_box)
    before = ledger.set_progress(plan, scene, args.step, args.status, args.note)
    return {"步骤": args.step, "原状态": before["状态"], "新状态": args.status}, [
        f"步骤 {args.step}：{before['状态']} → {args.status}"
    ]


def _b_doc(p):
    scene_opt(p)
    opt(p, "--doc", "内容文件：" + "、".join(T.CONTENT_DOCS))
    opt(p, "--status", "状态：" + "、".join(T.DOC_STATUSES))


@command("doc set-status", "修改剧本、分镜表、空间设计的文件头状态，文件不存在时建立", ("scene", "doc", "status"))(_b_doc)
def _r_doc(args, plan_box):
    scene, plan = _open(args, plan_box)
    message = ledger.set_doc_status(plan, scene, args.doc, args.status)
    return {"文件": args.doc, "状态": args.status}, [message]


# ---------- 资产 ----------


def _b_asset_init(p):
    scene_opt(p)


@command("asset init", "建立 资产/ 下的四个目录和资产台账", ("scene",))(_b_asset_init)
def _r_asset_init(args, plan_box):
    scene, plan = _open(args, plan_box)
    assets.init_assets(plan, scene)
    return {}, ["已建立资产目录和资产台账"]


def _b_asset_add(p):
    scene_opt(p)
    opt(p, "--name", "资产名，例如 角色-艾拉-常服-脸部定妆")
    opt(p, "--type-file", "类型文件，例如 face-makeup.md；用户提供的文件写「用户提供」")
    opt(p, "--spec", "规格要点")
    opt(p, "--shots", "用于哪些镜头，例如 S01、S03")
    opt(p, "--status", "登记时的状态：" + "、".join(T.ASSET_ADD_STATUSES) + "，默认 待制作")


@command("asset add", "在资产台账登记一项资产", ("scene", "name", "type_file", "spec", "shots"))(_b_asset_add)
def _r_asset_add(args, plan_box):
    scene, plan = _open(args, plan_box)
    status = args.status or "待制作"
    assets.add_asset(plan, scene, args.name, args.type_file, args.spec, args.shots, status)
    return {"资产名": args.name, "状态": status}, [f"已登记 {args.name}，状态 {status}"]


def _b_asset_prior(p):
    scene_opt(p)
    opt(p, "--name", "资产名，须已在台账登记")
    opt(p, "--file", "用户指定的文件，通常来自素材库。只复制，不改动原文件")
    opt(p, "--note", "补充备注，例如素材库里的版本")


@command("asset prior", "把用户指定的文件复制为先验资产", ("scene", "name", "file"))(_b_asset_prior)
def _r_asset_prior(args, plan_box):
    scene, plan = _open(args, plan_box)
    target = assets.set_prior(plan, scene, args.name, Path(args.file), args.note)
    return {"资产名": args.name, "文件": target}, [f"{args.name}@先验 → {_rel(target, scene.root)}"]


def _b_asset_submit(p):
    scene_opt(p)
    opt(p, "--name", "资产名")
    opt(p, "--file", "新生成的文件。只复制，不改动原文件")
    opt(p, "--prompt", "这次生成用的提示词版本，例如 P02")


@command("asset submit", "登记一个新生成的资产版本，复制进 待确认/", ("scene", "name", "file", "prompt"))(_b_asset_submit)
def _r_asset_submit(args, plan_box):
    scene, plan = _open(args, plan_box)
    version, target = assets.submit_version(plan, scene, args.name, Path(args.file), args.prompt)
    return {"资产名": args.name, "版本": version, "文件": target}, [
        f"{args.name}@{version} → {_rel(target, scene.root)}，等用户验收"
    ]


def _b_asset_confirm(p):
    scene_opt(p)
    opt(p, "--name", "资产名")
    opt(p, "--version", "版本号，例如 v02")
    opt(p, "--note", "用户意见")


@command("asset confirm", "用户确认后，把版本移入 已确认/ 并设为当前版本", ("scene", "name", "version"))(_b_asset_confirm)
def _r_asset_confirm(args, plan_box):
    scene, plan = _open(args, plan_box)
    messages = assets.confirm_version(plan, scene, args.name, args.version, args.note)
    return {"资产名": args.name, "版本": args.version}, messages


def _b_asset_discard(p):
    scene_opt(p)
    opt(p, "--name", "资产名")
    opt(p, "--version", "版本号")
    opt(p, "--reason", "具体偏差，下一个提示词版本据此纠正")


@command("asset discard", "验收不合格或用户不要，把版本移入 废弃/", ("scene", "name", "version", "reason"))(_b_asset_discard)
def _r_asset_discard(args, plan_box):
    scene, plan = _open(args, plan_box)
    messages = assets.discard_version(plan, scene, args.name, args.version, args.reason)
    return {"资产名": args.name, "版本": args.version}, messages


# ---------- 提示词 ----------


def _b_prompt_asset(p):
    scene_opt(p)
    opt(p, "--asset", "资产名")
    opt(p, "--text-file", "保存提示词全文的文本文件")
    opt(p, "--program-steps", "程序裁切或拼贴没有提示词时，写处理步骤。与 --text-file 二选一")
    p.add_argument("--ref", action="append", default=[], help="参考图，写成「资产名@版本=职责」，按传入顺序重复给出")
    opt(p, "--source", "来源：按模板新写，或复用 对象@P版本")
    opt(p, "--change", "相对上一版的改动，首版写「无」")
    opt(p, "--method", "工具与方式，例如「GPT 内置生图，新生成」")


@command("prompt asset", "新增一个资产提示词版本，留存参考图并更新索引", ("scene", "asset", "source", "change", "method"))(_b_prompt_asset)
def _r_prompt_asset(args, plan_box):
    scene, plan = _open(args, plan_box)
    data = prompts.add_asset_prompt(
        plan, scene, args.asset, _path(args.text_file), args.program_steps, args.ref,
        args.source, args.change, args.method,
    )
    return data, _prompt_lines(data, scene)


def _b_prompt_video(p):
    scene_opt(p)
    opt(p, "--segment", "段名，例如 段-S01-S03")
    opt(p, "--text-file", "保存提示词全文的文本文件")
    p.add_argument("--ref", action="append", default=[], help="参考输入「资产名@版本=职责」，按接入顺序重复给出")
    p.add_argument("--control", action="append", default=[], help="控制视频「资产名@版本=职责」，不占提示词标签")
    opt(p, "--source", "来源：按步骤 4 的模板新写，或复用 段名@P版本")
    opt(p, "--change", "相对上一版的改动，首版写「无」")
    opt(p, "--config-diff", "与固定配置的差异，没有写「无」")


@command("prompt video", "新增一个视频提示词版本，留存参考输入", ("scene", "segment", "text_file", "source", "change", "config_diff"))(_b_prompt_video)
def _r_prompt_video(args, plan_box):
    scene, plan = _open(args, plan_box)
    data = videos.add_prompt(
        plan, scene, args.segment, Path(args.text_file), args.ref, args.control,
        args.source, args.change, args.config_diff,
    )
    lines = _prompt_lines(data, scene)
    lines.append("接入顺序与标签：" + "、".join(data["标签"]) if data["标签"] else "没有参考输入")
    return data, lines


# ---------- 视频 ----------


def _b_video_plan(p):
    scene_opt(p)
    opt(p, "--shots", "镜号范围，例如 S01-S03 或 S04")
    opt(p, "--durations", "各镜时长，逗号分隔的秒数，例如 4,4,4.25")
    opt(p, "--route", "路线：" + "、".join(T.VIDEO_ROUTES) + "，默认 多参考")
    opt(p, "--split-from", "从哪个段拆出来。原段会标为已拆分")
    opt(p, "--note", "备注")


@command("video plan", "建立一个段：算帧数和切点，登记分段表，建立提示词档案", ("scene", "shots", "durations"))(_b_video_plan)
def _r_video_plan(args, plan_box):
    scene, plan = _open(args, plan_box)
    data = videos.plan_segment(
        plan, scene, args.shots, args.durations, args.route or "多参考", args.split_from, args.note
    )
    lines = [f"{data['段名']}：{data['帧数']} 帧，{data['时长']} 秒"]
    if data["切点时间"]:
        lines.append("切点：" + "、".join(data["切点时间"]))
    lines.extend(f"{item['镜号']}：第 {item['起始帧']} 到 {item['结束帧']} 帧" for item in data["各镜帧范围"])
    if data["不足最短帧数"]:
        lines.append("合计时长不足最短帧数，按 124 帧生成，成片时裁到需要的帧数")
    return data, lines


def _b_video_submit(p):
    scene_opt(p)
    opt(p, "--segment", "段名")
    opt(p, "--file", "新生成的视频文件。只复制，不改动原文件")
    opt(p, "--prompt", "生成时用的提示词版本，例如 P01。与 --seed 一起给出")
    opt(p, "--seed", "生成时的种子", type=int)
    opt(p, "--derived-from", "裁切的来源「段名@版本」，只能是待审片或成片。与 --keep-frames 一起给出")
    opt(p, "--keep-frames", "从来源保留的帧范围「起始帧-结束帧」，例如 0-191")
    opt(p, "--round", "轮次，从 1 起", type=int)


@command("video submit", "登记一个新视频版本，复制进 待审片/。生成的给 --prompt 和 --seed，裁切的给 --derived-from 和 --keep-frames", ("scene", "segment", "file", "round"))(_b_video_submit)
def _r_video_submit(args, plan_box):
    scene, plan = _open(args, plan_box)
    version, target = videos.submit_version(
        plan, scene, args.segment, Path(args.file), args.prompt, args.seed, args.round,
        args.derived_from, args.keep_frames,
    )
    return {"段名": args.segment, "版本": version, "文件": target}, [
        f"{args.segment}@{version} → {_rel(target, scene.root)}，抽帧质检后请用户审片"
    ]


def _b_video_review(p):
    scene_opt(p)
    opt(p, "--segment", "段名")
    opt(p, "--version", "版本号")
    opt(p, "--verdict", "审片结论：成片 或 废片")
    opt(p, "--reason", "定为废片的原因，废片时必填")
    opt(p, "--hard", "硬性项结果，例如「全部通过」或「H2 不通过」")
    opt(p, "--score", "总分 0 到 100", type=int)
    opt(p, "--note", "用户意见")


@command("video review", "用户审片后，把版本移入 成片/ 或 废片/", ("scene", "segment", "version", "verdict"))(_b_video_review)
def _r_video_review(args, plan_box):
    scene, plan = _open(args, plan_box)
    messages = videos.review_version(
        plan, scene, args.segment, args.version, args.verdict, args.reason, args.hard, args.score, args.note
    )
    return {"段名": args.segment, "版本": args.version, "结论": args.verdict}, messages


def _b_video_route(p):
    scene_opt(p)
    opt(p, "--segment", "段名")
    opt(p, "--route", "新路线：" + "、".join(T.VIDEO_ROUTES))
    opt(p, "--reason", "原因：不通过的镜号、未通过的项和已经试过的改动")


@command("video route", "改一段的路线。转兜底时状态标为转兜底", ("scene", "segment", "route", "reason"))(_b_video_route)
def _r_video_route(args, plan_box):
    scene, plan = _open(args, plan_box)
    messages = videos.change_route(plan, scene, args.segment, args.route, args.reason)
    return {"段名": args.segment, "路线": args.route}, messages


def _b_frames(p):
    scene_opt(p)
    opt(p, "--segment", "段名")
    opt(p, "--version", "版本号")
    opt(p, "--step", "连续帧的间隔，默认 6", type=int)
    p.add_argument("--peak", action="append", default=[], help="峰值帧「镜号=帧号」，可重复")
    p.add_argument("--speech", action="append", default=[], help="说话帧「镜号=帧号」，可重复")


@command("frames extract", "按切点抽切入、中点、切出、连续帧，以及指定的峰值帧和说话帧", ("scene", "segment", "version"))(_b_frames)
def _r_frames(args, plan_box):
    scene = Scene(Path(args.scene))
    plan = Plan(scene.root)
    labels, result = videos.segment_length(plan, scene, args.segment)
    _, video = videos.find_video(scene, args.segment, args.version)
    requests = frames.plan_frames(
        labels, result, 6 if args.step is None else args.step,
        frames.parse_frame_marks(args.peak, "--peak"), frames.parse_frame_marks(args.speech, "--speech"),
    )
    out_dir = scene.frames / f"{args.segment}_{args.version}"
    if args.dry_run:
        names = [item.name for item in requests]
        return {"输出目录": out_dir, "计划导出": names}, [f"将导出 {len(names)} 帧到 {_rel(out_dir, scene.root)}"]
    report = frames.extract_frames(video, out_dir, requests)
    lines = [f"已导出 {len(report['written'])} 帧到 {_rel(out_dir, scene.root)}"]
    if report["skipped"]:
        lines.append(f"已存在未覆盖：{len(report['skipped'])} 帧")
    if report["missing"]:
        lines.append(f"超出视频长度没有导出：{'、'.join(report['missing'])}")
    return {"输出目录": out_dir, **report}, lines


# ---------- 计算与检查 ----------


def _b_calc(p):
    opt(p, "--durations", "各镜时长，逗号分隔的秒数")


@command("calc length", "计算合法帧数和切点时间，不读写任何文件", ("durations",), mutating=False)(_b_calc)
def _r_calc(args, plan_box):
    result = frames.compute_length(frames.parse_durations(args.durations))
    data = {
        "合计秒数": round(result.total_seconds, 3),
        "帧数": result.length,
        "时长": frames.format_seconds(result.seconds),
        "切点时间": result.cut_timestamps,
        "各镜帧范围": [{"起始帧": s.start, "结束帧": s.end} for s in result.shots],
        "不足最短帧数": result.padded,
    }
    lines = [f"length = {result.length}（{data['时长']} 秒）"]
    if result.cut_timestamps:
        lines.append("切点：" + "、".join(result.cut_timestamps))
    return data, lines


def _b_check(p):
    scene_opt(p)
    opt(p, "--limit", f"最多显示几条问题，默认 {LIMIT_DEFAULT * 2}，最多 {LIMIT_MAX}", type=int)


@command("check", "一致性检查：台账、目录、命名、版本、留存文件", ("scene",), mutating=False)(_b_check)
def _r_check(args, plan_box):
    limit = _bounded_int(args.limit, LIMIT_DEFAULT * 2, LIMIT_MAX, "--limit")
    issues = checks.run_checks(Scene(Path(args.scene)))
    errors = [item for item in issues if item.level == checks.ERROR]
    shown = issues[:limit]
    data = {
        "通过": not errors,
        "错误数": len(errors),
        "提示数": len(issues) - len(errors),
        "总数": len(issues),
        "返回数": len(shown),
        "问题": [item.as_dict() for item in shown],
    }
    lines = [f"[{item.level}] {item.area}：{item.message}" for item in shown]
    lines.append(f"检查结果：{'通过' if not errors else '不通过'}，错误 {data['错误数']} 条，提示 {data['提示数']} 条")
    if len(issues) > len(shown):
        lines.append(f"还有 {len(issues) - len(shown)} 条未显示，用 --limit {min(len(issues), LIMIT_MAX)} 查看")
    if errors:
        raise _CheckFailed(data, lines)
    return data, lines


class _CheckFailed(StateError):
    def __init__(self, data, lines):
        super().__init__("一致性检查不通过")
        self.data, self.lines = data, lines


# ---------- 公共函数 ----------


def _open(args, plan_box) -> tuple[Scene, Plan]:
    scene = Scene(Path(args.scene))
    plan = Plan(scene.root)
    plan_box.append(plan)
    return scene, plan


def _path(value):
    return Path(value) if value is not None else None


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def _bounded_int(value, default, maximum, name, minimum=1):
    if value is None:
        return default
    if value < minimum or value > maximum:
        raise UsageError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _prompt_lines(data, scene) -> list[str]:
    lines = [f"{data['对象']}@{data['提示词版本']} 已写入 {_rel(data['档案'], scene.root)}"]
    retained = sorted({path.name for path in data["留存文件"]})
    if retained:
        lines.append("提交生成时使用 提示词/参考文件/ 里的：" + "、".join(retained))
    return lines


def _status_lines(data) -> list[str]:
    lines = [f"场景：{data['场景']}", f"当前步骤：{data['当前步骤']}"]
    lines.append("进度：" + "；".join(f"{item['步骤']} {item['状态']}" for item in data["进度"]))
    todos = data["未完成待办"]
    lines.append(f"未完成待办 {todos['总数']} 条" + ("：" if todos["条目"] else ""))
    lines.extend(f"  {row['序号']}. [{row['等谁']}] {row['事项']}" for row in todos["条目"])
    if data["资产统计"]:
        lines.append("资产：" + "、".join(f"{k} {v}" for k, v in data["资产统计"].items()))
    open_assets = data["未完成资产"]
    lines.extend(f"  {row['状态']}：{row['资产名']}" for row in open_assets["条目"])
    if data["分段"]:
        lines.append("分段：" + "；".join(f"{s['段名']} {s['状态']}" for s in data["分段"]))
    recent = data["最近流水"]
    lines.append(f"最近流水（共 {recent['总数']} 条，显示 {recent['返回数']} 条）：")
    lines.extend(f"  {row['序号']}. {row['日期时间']} [{row['步骤']}] {row['做了什么']}：{row['结果']}" for row in recent["条目"])
    hidden = [
        f"待办还有 {todos['总数'] - todos['返回数']} 条" if todos["总数"] > todos["返回数"] else "",
        f"未完成资产还有 {open_assets['总数'] - open_assets['返回数']} 条" if open_assets["总数"] > open_assets["返回数"] else "",
    ]
    hidden = [item for item in hidden if item]
    if hidden:
        lines.append("未显示：" + "；".join(hidden) + "。用 --limit 调大查看")
    return lines


# ---------- 解析与执行 ----------


def _common(parser: argparse.ArgumentParser, mutating: bool, leaf: bool) -> None:
    parser.add_argument("-h", "--help", action=Flag, dest="help", help="显示本命令的用法")
    if leaf:
        parser.add_argument("--json", action=Flag, dest="json", help="以 JSON 输出，供程序读取")
    if mutating:
        parser.add_argument("--dry-run", action=Flag, dest="dry_run", help="只显示将要做的改动，不执行")


def build_parser() -> tuple[Parser, dict]:
    root = Parser(prog=PROG, description="场景单元工作流的记账与文件流转工具。只复制和移动文件，不提供删除。")
    _common(root, mutating=False, leaf=False)
    root.add_argument("--version", action=Flag, dest="show_version", help="显示版本")
    root_sub = root.add_subparsers(dest="cmd0", metavar="命令", parser_class=Parser)

    groups: dict[str, argparse._SubParsersAction] = {}
    group_parsers: dict[tuple[str, ...], Parser] = {(): root}
    leaves: dict[tuple[str, ...], tuple] = {}
    for path, summary, build, required, run, mutating in COMMANDS:
        if len(path) == 1:
            leaf = root_sub.add_parser(path[0], help=summary, description=summary, prog=f"{PROG} {path[0]}")
        else:
            group = path[0]
            if group not in groups:
                group_parser = root_sub.add_parser(group, help=f"{group} 下的命令", prog=f"{PROG} {group}")
                _common(group_parser, mutating=False, leaf=False)
                groups[group] = group_parser.add_subparsers(dest="cmd1", metavar="子命令", parser_class=Parser)
                group_parsers[(group,)] = group_parser
            leaf = groups[group].add_parser(
                path[1], help=summary, description=summary, prog=f"{PROG} {path[0]} {path[1]}"
            )
        build(leaf)
        _common(leaf, mutating=mutating, leaf=True)
        if required:
            leaf.epilog = "必填参数：" + "、".join("--" + name.replace("_", "-") for name in required)
        if mutating:
            leaf.epilog = (leaf.epilog or "") + "\n会改动文件。先完成全部校验再执行；--dry-run 只显示计划。"
        leaf.formatter_class = argparse.RawDescriptionHelpFormatter
        leaves[path] = (leaf, required, run, mutating)
        group_parsers[path] = leaf
    return root, {"leaves": leaves, "parsers": group_parsers}


_CONTROL = {"help", "json", "dry_run", "show_version", "cmd0", "cmd1", "_seen"}


def _given(args: argparse.Namespace) -> list[str]:
    """用户实际给出的业务参数（不含控制参数）。"""
    return sorted(dest for dest in getattr(args, "_seen", set()) if dest not in _CONTROL) + [
        dest for dest, value in vars(args).items()
        if dest not in _CONTROL and isinstance(value, list) and value
    ]


def run(argv: list[str], out=None, err=None) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    as_json = "--json" in argv
    try:
        root, registry = build_parser()
        args = root.parse_args(argv)
        path = tuple(part for part in (args.cmd0, getattr(args, "cmd1", None)) if part)
        target = registry["parsers"].get(path, root)

        # 控制模式：--version 只能在根命令单独使用，--help 不能和业务参数一起用
        if args.show_version:
            if path or args.help:
                raise UsageError("--version 只能单独使用：scene.py --version")
            print(f"{PROG} {__version__}", file=out)
            return 0
        if args.help or path not in registry["leaves"]:
            if args.help and (_given(args) or getattr(args, "dry_run", False) or getattr(args, "json", False)):
                raise UsageError("--help 只能单独使用，不能和其他参数一起给出")
            if not args.help and path:
                raise UsageError(f"「{' '.join(path)}」需要子命令。用 {target.prog} --help 查看")
            if not args.help:
                raise UsageError(f"缺少命令。用 {PROG} --help 查看")
            print(target.format_help(), file=out)
            return 0

        leaf, required, runner, mutating = registry["leaves"][path]
        missing = [name for name in required if getattr(args, name, None) in (None, "")]
        if missing:
            raise UsageError(
                "缺少必填参数：" + "、".join("--" + name.replace("_", "-") for name in missing)
                + f"。用 {leaf.prog} --help 查看"
            )

        plan_box: list[Plan] = []
        data, lines = runner(args, plan_box)
        planned: list[str] = []
        notes: list[str] = []
        dry_run = bool(getattr(args, "dry_run", False))
        for plan in plan_box:
            planned.extend(plan.describe())
            notes.extend(plan.notes)
            if not dry_run:
                plan.execute()
        _emit(out, as_json, " ".join(path), dry_run, data, lines, planned, notes, bool(plan_box))
        return 0
    except SceneKitError as error:
        data = getattr(error, "data", None)
        lines = getattr(error, "lines", None)
        if as_json:
            payload = {"ok": False, "error": {"type": type(error).__name__, "message": str(error)}}
            if data is not None:
                payload["data"] = data
            print(json.dumps(payload, ensure_ascii=False, default=str, indent=2), file=out)
        else:
            for line in lines or []:
                print(line, file=out)
            print(f"错误：{error}", file=err)
        return error.exit_code


def _emit(out, as_json, command_name, dry_run, data, lines, planned, notes, has_plan) -> None:
    if as_json:
        payload = {
            "ok": True,
            "command": command_name,
            "dry_run": dry_run,
            "data": data,
            "changes": planned,
            "notes": notes,
        }
        print(json.dumps(payload, ensure_ascii=False, default=str, indent=2), file=out)
        return
    if dry_run:
        print("【预演，未执行任何改动】", file=out)
    for line in lines:
        print(line, file=out)
    for note in notes:
        print(f"说明：{note}", file=out)
    if has_plan and planned:
        print(("将要" if dry_run else "已完成") + "的改动：", file=out)
        for item in planned:
            print(f"  - {item}", file=out)
    elif has_plan and not planned:
        print("没有产生改动", file=out)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    return run(sys.argv[1:])
