"""视频的分段、版本登记与审片流转。

每个视频版本先进 待审片/，用户审片后才移入 成片/ 或 废片/。本模块不删除任何文件。
"""

from __future__ import annotations

import re
from pathlib import Path

from . import frames, ledger, prompts
from . import templates as T
from .errors import StateError, UsageError
from .layout import Scene
from .naming import (
    VERSION_RE,
    check_prompt_version,
    check_segment,
    check_version,
    next_number,
    parse_shots,
    segment_name,
    segment_shots,
    shot_label,
)
from .plan import Plan


def _segment_rows(plan: Plan, scene: Scene) -> list[dict[str, str]]:
    return plan.doc(scene.ledger).rows(T.SEC_SEGMENTS, T.H_SEGMENTS)


def segment_row(plan: Plan, scene: Scene, segment: str) -> dict[str, str]:
    check_segment(segment)
    for row in _segment_rows(plan, scene):
        if row["段名"] == segment:
            return row
    raise StateError(f"分段表里没有「{segment}」，请先用 video plan 建立这一段")


def _update_segment(plan: Plan, scene: Scene, segment: str, updates: dict[str, object]) -> None:
    plan.doc(scene.ledger).update_row(T.SEC_SEGMENTS, T.H_SEGMENTS, segment, updates)


def plan_segment(
    plan: Plan, scene: Scene, shots_text: str, durations_text: str, route: str,
    split_from: str | None, note: str | None,
) -> dict[str, object]:
    """建立一个段：算出段名、合法帧数和切点时间，登记分段表并建立提示词档案。"""
    shots = parse_shots(shots_text)
    durations = frames.parse_durations(durations_text)
    if len(durations) != len(shots):
        raise UsageError(f"镜头有 {len(shots)} 个，各镜时长给了 {len(durations)} 个，数量必须一致")
    if route not in T.VIDEO_ROUTES:
        raise UsageError(f"路线「{route}」不合规：只能是 {'、'.join(T.VIDEO_ROUTES)}")
    if len(shots) > 4:
        raise UsageError("一段最多 4 个镜头，请拆成更小的段")
    result = frames.compute_length(durations)
    segment = segment_name(shots)
    scene.require_prompts()

    rows = _segment_rows(plan, scene)
    if any(row["段名"] == segment for row in rows):
        raise StateError(f"分段表里已经有「{segment}」")
    if split_from is not None:
        check_segment(split_from)
        if not any(row["段名"] == split_from for row in rows):
            raise StateError(f"--split-from 指定的「{split_from}」不在分段表里")
        if not set(shots) <= set(segment_shots(split_from)):
            raise UsageError(f"「{segment}」的镜头不在「{split_from}」的范围内，不是从它拆出来的")

    # 同一个镜头只能属于一个在用的段。被拆分的原段和已标为已拆分的段不算
    for row in rows:
        if row["状态"] == "已拆分" or row["段名"] == split_from:
            continue
        overlap = sorted(set(shots) & set(segment_shots(row["段名"])))
        if overlap:
            labels = "、".join(shot_label(number) for number in overlap)
            raise StateError(
                f"镜头 {labels} 已经属于「{row['段名']}」。要把它拆出来，请加 --split-from {row['段名']}"
            )

    doc = plan.doc(scene.ledger)
    shot_labels = "、".join(shot_label(number) for number in shots)
    duration_text = ", ".join(f"{value:g}" for value in durations)
    remark_parts = []
    if result.cut_timestamps:
        remark_parts.append("切点 " + "、".join(result.cut_timestamps))
    if result.padded:
        remark_parts.append(f"合计 {result.total_seconds:g} 秒，不足最短帧数，成片时裁到需要的帧数")
    if split_from:
        remark_parts.append(f"拆自 {split_from}")
    if note:
        remark_parts.append(note)
    doc.append_row(
        T.SEC_SEGMENTS, T.H_SEGMENTS,
        [segment, shot_labels, duration_text, result.length, frames.format_seconds(result.seconds),
         route, "待生成", "无", "。".join(remark_parts)],
    )
    doc.append_to_section(
        T.SEC_VIDEO,
        [f"### {segment}", "", *_empty_version_table()],
        level=2,
    )
    if split_from:
        before = next(row for row in rows if row["段名"] == split_from)
        remark = f"{before['备注']}。已拆出 {segment}".lstrip("。")
        _update_segment(plan, scene, split_from, {"状态": "已拆分", "备注": remark})

    plan.new_doc(
        scene.video_prompt(segment),
        T.video_prompt_header(segment, shot_labels, route, result.length, frames.format_seconds(result.seconds)),
    )
    ledger.add_log(
        plan, scene, "4", f"建立段 {segment}", f"{result.length} 帧，路线 {route}",
        f"提示词/视频/{segment}.md", "写提示词并用 prompt video 登记",
    )
    return {
        "段名": segment,
        "帧数": result.length,
        "时长": frames.format_seconds(result.seconds),
        "切点时间": result.cut_timestamps,
        "各镜帧范围": [
            {"镜号": shot_label(number), "起始帧": shot.start, "结束帧": shot.end}
            for number, shot in zip(shots, result.shots)
        ],
        "不足最短帧数": result.padded,
    }


def _empty_version_table() -> list[str]:
    header = T.H_VIDEO_VERSIONS
    return ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]


def add_prompt(
    plan: Plan, scene: Scene, segment: str, text_file: Path, refs: list[str], controls: list[str],
    source: str, change: str, config_diff: str,
) -> dict[str, object]:
    row = segment_row(plan, scene, segment)
    data = prompts.add_video_prompt(
        plan, scene, segment, row["路线"], text_file, refs, controls, source, change, config_diff
    )
    prompts.upsert_index(plan, scene, segment, prompts.KIND_VIDEO, row["路线"], row["成片版本"])
    ledger.add_log(
        plan, scene, "4", f"新增提示词版本 {segment}@{data['提示词版本']}", "试用中",
        f"提示词/视频/{segment}.md", "生成后用 video submit 登记",
    )
    return data


def _versions_on_disk(scene: Scene, segment: str) -> dict[str, tuple[str, Path]]:
    pattern = re.compile(re.escape(segment) + r"_(v\d{2})$")
    found: dict[str, tuple[str, Path]] = {}
    for directory in T.VIDEO_DIRS:
        folder = scene.video_dir(directory)
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            match = pattern.match(path.stem) if path.is_file() else None
            if not match:
                continue
            version = match.group(1)
            if version in found:
                raise StateError(
                    f"{segment} 的 {version} 同时出现在 {found[version][0]}/ 和 {directory}/，请先人工核对"
                )
            found[version] = (directory, path)
    return found


def find_video(scene: Scene, segment: str, version: str) -> tuple[str, Path]:
    check_segment(segment)
    check_version(version)
    on_disk = _versions_on_disk(scene, segment)
    if version not in on_disk:
        raise StateError(f"在 待审片/、成片/、废片/ 里都找不到 {segment}_{version}")
    return on_disk[version]


DERIVED_PREFIX = "裁切自 "
_KEEP_FRAMES = re.compile(r"^(\d+)-(\d+)$")


def submit_version(
    plan: Plan, scene: Scene, segment: str, file: Path, prompt_version: str | None, seed: int | None,
    round_number: int, derived_from: str | None = None, keep_frames: str | None = None,
) -> tuple[str, Path]:
    """登记一个新视频版本：取下一个版本号，复制进 待审片/。

    两种来源二选一：
    - 生成：给出提示词版本和种子。
    - 裁切：给出来源「段名@版本」和保留的帧范围。来源只能在 待审片/ 或 成片/，废片不作为输入。
    """
    generated = prompt_version is not None or seed is not None
    derived = derived_from is not None or keep_frames is not None
    if generated and derived:
        raise UsageError("--prompt/--seed 与 --derived-from/--keep-frames 只能二选一")
    if not generated and not derived:
        raise UsageError("缺少来源：生成的版本给 --prompt 和 --seed，裁切的版本给 --derived-from 和 --keep-frames")
    if generated and (prompt_version is None or seed is None):
        raise UsageError("生成的版本必须同时给 --prompt 和 --seed")
    if derived and (derived_from is None or keep_frames is None):
        raise UsageError("裁切的版本必须同时给 --derived-from 和 --keep-frames")
    if round_number < 1:
        raise UsageError("--round 必须是不小于 1 的整数")
    if generated:
        check_prompt_version(prompt_version)
        if seed < 0:
            raise UsageError("--seed 必须是非负整数")
    else:
        if "@" not in derived_from:
            raise UsageError("--derived-from 应写成「段名@版本」，例如 段-S01-S03@v02")
        source_segment, source_version = derived_from.rsplit("@", 1)
        check_segment(source_segment)
        check_version(source_version)
        match = _KEEP_FRAMES.match(keep_frames)
        if not match or int(match.group(2)) < int(match.group(1)):
            raise UsageError("--keep-frames 应写成「起始帧-结束帧」，例如 0-191，结束帧不小于起始帧")

    row = segment_row(plan, scene, segment)
    if row["状态"] == "已拆分":
        raise StateError(f"「{segment}」已拆分，不能再登记新版本")
    source = Path(file)
    if not source.is_file():
        raise StateError(f"找不到新生成的视频文件：{source}")
    if not source.suffix:
        raise StateError(f"视频文件没有扩展名，无法按规则命名：{source}")

    archive = plan.doc(scene.video_prompt(segment))
    if generated:
        prompts.find_section(archive, prompt_version)
        origin = prompt_version
        seed_text: object = seed
    else:
        source_dir, _ = find_video(scene, source_segment, source_version)
        if source_dir == "废片":
            raise StateError(f"{derived_from} 是废片，废片不作为任何输入")
        source_rows = plan.doc(scene.ledger).rows(source_segment, T.H_VIDEO_VERSIONS, level=3)
        source_row = next((r for r in source_rows if r["版本"] == source_version), None)
        if source_row is None:
            raise StateError(f"进度台账里找不到 {derived_from} 的版本记录")
        origin = f"{DERIVED_PREFIX}{derived_from}，第 {keep_frames} 帧"
        seed_text = source_row["种子"]
    doc = plan.doc(scene.ledger)
    version_rows = doc.rows(segment, T.H_VIDEO_VERSIONS, level=3)

    numbers = [int(VERSION_RE.match(v).group(1)) for v in _versions_on_disk(scene, segment)]
    numbers += [int(VERSION_RE.match(r["版本"]).group(1)) for r in version_rows if VERSION_RE.match(r["版本"])]
    version = f"v{next_number(numbers):02d}"
    target = scene.video_dir("待审片") / f"{segment}_{version}{source.suffix.lower()}"
    for directory in T.VIDEO_DIRS:
        plan.mkdir(scene.video_dir(directory))
    plan.mkdir(scene.frames)
    plan.copy(source, target)

    doc.append_row(
        segment, T.H_VIDEO_VERSIONS,
        [version, round_number, origin, seed_text, "待审片", "", "", "待质检", ""], level=3,
    )
    _update_segment(plan, scene, segment, {"状态": "待审片"})
    if generated:
        prompts.add_output(archive, prompts.KIND_VIDEO, prompt_version, [version, seed, "待质检"])
        prompts.refresh_statuses(archive, prompts.KIND_VIDEO)
    prompts.upsert_index(plan, scene, segment, prompts.KIND_VIDEO, row["路线"], row["成片版本"])
    ledger.add_log(
        plan, scene, "4", f"登记视频版本 {segment}@{version}", "待审片",
        f"{target.name}，{origin}，种子 {seed_text}", "抽帧质检后请用户审片",
    )
    return version, target


def _is_derived(doc, segment: str, version: str) -> bool:
    rows = doc.rows(segment, T.H_VIDEO_VERSIONS, level=3)
    return any(r["版本"] == version and r["提示词版本"].startswith(DERIVED_PREFIX) for r in rows)


def review_version(
    plan: Plan, scene: Scene, segment: str, version: str, verdict: str,
    reason: str | None, hard: str | None, score: int | None, note: str | None,
) -> list[str]:
    """用户审片后：定为成片或废片并移动文件，旧成片一并处理。"""
    row = segment_row(plan, scene, segment)
    if verdict not in ("成片", "废片"):
        raise UsageError("--verdict 只能是 成片 或 废片")
    if verdict == "废片" and not (reason or "").strip():
        raise UsageError("定为废片时必须用 --reason 写明原因")
    if verdict == "成片" and reason is not None:
        raise UsageError("--reason 只在定为废片时使用。成片的意见请用 --note")
    if score is not None and not 0 <= score <= 100:
        raise UsageError("--score 必须在 0 到 100 之间")

    split = row["状态"] == "已拆分"
    if split and verdict == "成片":
        raise StateError(f"「{segment}」已拆分，不能再定成片。请审片拆出来的段")

    directory, path = find_video(scene, segment, version)
    if directory == verdict:
        plan.notes.append(f"{segment}@{version} 已经在 {verdict}/，无变化")
        return []
    if directory == "废片":
        raise StateError(f"{segment}@{version} 已经是废片，不能再改为成片")
    doc = plan.doc(scene.ledger)
    archive = plan.doc(scene.video_prompt(segment))
    plan.move(path, scene.video_dir(verdict) / path.name)
    messages: list[str] = []
    final_version = row["成片版本"]

    updates: dict[str, object] = {"所在目录": verdict, "结论": verdict}
    if hard is not None:
        updates["硬性项"] = hard
    if score is not None:
        updates["总分"] = score
    opinion = "；".join(part for part in (reason, note) if part)
    if opinion:
        updates["用户意见"] = opinion
    doc.update_row(segment, T.H_VIDEO_VERSIONS, version, updates, level=3)
    # 裁切出来的版本没有提示词版本，提示词档案里没有它的产出行
    if not _is_derived(doc, segment, version):
        prompts.update_output(archive, prompts.KIND_VIDEO, version, {"结论": verdict})
    messages.append(f"{segment}@{version} 移入 {verdict}/")

    if verdict == "成片":
        # 每段只有一个当前成片，旧成片移入废片
        if VERSION_RE.match(final_version or "") and final_version != version:
            old_dir, old_path = find_video(scene, segment, final_version)
            if old_dir == "成片":
                plan.move(old_path, scene.video_dir("废片") / old_path.name)
                doc.update_row(
                    segment, T.H_VIDEO_VERSIONS, final_version,
                    {"所在目录": "废片", "结论": "废片", "用户意见": f"被 {version} 取代"}, level=3,
                )
                if not _is_derived(doc, segment, final_version):
                    prompts.update_output(archive, prompts.KIND_VIDEO, final_version, {"结论": "废片"})
                messages.append(f"旧成片 {final_version} 移入 废片/")
        final_version = version
        _update_segment(plan, scene, segment, {"状态": "成片", "成片版本": version})
    elif split:
        # 已拆分的原段只记录这个版本的结论，分段状态保持已拆分
        messages.append(f"「{segment}」已拆分，分段状态不变")
    else:
        # 定为废片后，分段的状态取决于是否还有成片或其他待审片
        if final_version == version:
            final_version = "无"
        remaining = [
            r for r in doc.rows(segment, T.H_VIDEO_VERSIONS, level=3)
            if r["版本"] != version and r["所在目录"] == "待审片"
        ]
        if VERSION_RE.match(final_version or ""):
            status = "成片"
        elif remaining:
            status = "待审片"
        else:
            status = "待重跑"
        _update_segment(plan, scene, segment, {"状态": status, "成片版本": final_version})
        messages.append(f"分段表里「{segment}」的状态为「{status}」")

    prompts.refresh_statuses(archive, prompts.KIND_VIDEO)
    prompts.upsert_index(plan, scene, segment, prompts.KIND_VIDEO, row["路线"], final_version)
    ledger.add_log(
        plan, scene, "5", f"审片 {segment}@{version}", verdict, path.name,
        "" if verdict == "成片" else "按重跑规则只改一个变量后重新生成",
    )
    return messages


def change_route(plan: Plan, scene: Scene, segment: str, route: str, reason: str) -> list[str]:
    """改一段的路线。改为兜底路线时状态标为转兜底，改回多参考时标为待重跑。"""
    if route not in T.VIDEO_ROUTES:
        raise UsageError(f"路线「{route}」不合规：只能是 {'、'.join(T.VIDEO_ROUTES)}")
    if not reason.strip():
        raise UsageError("--reason 不能为空：写明不通过的镜号、未通过的项和已经试过的改动")
    row = segment_row(plan, scene, segment)
    if row["状态"] in ("已拆分", "成片"):
        raise StateError(f"「{segment}」的状态是{row['状态']}，不能改路线")
    if row["路线"] == route:
        plan.notes.append(f"「{segment}」的路线已经是{route}，无变化")
        return []

    status = "待重跑" if route == "多参考" else "转兜底"
    remark = f"{row['备注']}。{row['路线']} 改为 {route}：{reason}".lstrip("。")
    _update_segment(plan, scene, segment, {"路线": route, "状态": status, "备注": remark})

    # 提示词档案文件头里的路线同步修改，已有的提示词版本保持不变
    archive = plan.doc(scene.video_prompt(segment))
    for index, line in enumerate(archive.lines[:8]):
        if line.startswith("- 路线："):
            archive.lines[index] = f"- 路线：{route}"
            archive.dirty = True
            break
    else:
        raise StateError(f"提示词/视频/{segment}.md 的文件头找不到「- 路线：」这一行")
    prompts.upsert_index(plan, scene, segment, prompts.KIND_VIDEO, route, row["成片版本"])
    ledger.add_log(plan, scene, "5", f"{segment} 改为{route}", status, f"提示词/视频/{segment}.md", "按兜底路线文件准备输入")
    return [f"「{segment}」路线：{row['路线']} → {route}，状态：{status}"]


def segment_length(plan: Plan, scene: Scene, segment: str) -> tuple[list[str], frames.LengthResult]:
    """从分段表读出这一段的镜号和各镜时长，用于抽帧。"""
    row = segment_row(plan, scene, segment)
    shots = segment_shots(segment)
    durations = frames.parse_durations(row["各镜时长"])
    if len(durations) != len(shots):
        raise StateError(f"分段表里「{segment}」的各镜时长与镜头数量对不上，请先核对分段表")
    return [shot_label(number) for number in shots], frames.compute_length(durations)
