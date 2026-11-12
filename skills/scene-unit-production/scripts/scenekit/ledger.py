"""进度台账与内容文件的操作：初始化、流水、补充澄清、待办、进度、文件头状态。"""

from __future__ import annotations

import re
from pathlib import Path

from . import templates as T
from .errors import StateError, UsageError
from .layout import Clock, Scene
from .plan import Plan

_BAD_DIR_CHARS = re.compile(r"[\s/\\:*?\"<>|]")
_STATUS_LINE = re.compile(r"^状态：")


def init_scene(root: Path, scene_id: str, name: str, request_file: Path) -> tuple[Plan, Path]:
    """建立场景目录骨架。目录已存在时拒绝，不覆盖任何已有内容。"""
    root = Path(root)
    if not root.is_dir():
        raise StateError(f"工作目录不存在：{root}")
    for label, value in (("场景编号", scene_id), ("场景名称", name)):
        if not value or _BAD_DIR_CHARS.search(value):
            raise UsageError(f"{label}「{value}」不能为空，也不能含空格或路径符号")
    request_file = Path(request_file)
    if not request_file.is_file():
        raise StateError(f"找不到原始需求文件：{request_file}")
    request = request_file.read_text(encoding="utf-8").strip()
    if not request:
        raise StateError(f"原始需求文件是空的：{request_file}")

    scene_dir = root / f"场景-{scene_id}-{name}"
    if scene_dir.exists():
        raise StateError(f"场景目录已存在，不覆盖：{scene_dir}")

    plan = Plan(scene_dir)
    for sub in ("提示词/资产", "提示词/视频", "提示词/参考文件"):
        plan.mkdir(scene_dir / sub)
    ledger_doc = plan.new_doc(
        scene_dir / "进度台账.md",
        T.progress_ledger(scene_id, name, Clock.date(), request, scene_dir.as_posix()),
    )
    plan.new_doc(scene_dir / "剧本.md", T.content_doc("剧本", scene_id, name))
    plan.new_doc(scene_dir / "分镜表.md", T.content_doc("分镜表", scene_id, name))
    plan.new_doc(scene_dir / "提示词" / "提示词索引.md", T.prompt_index(scene_id, name))

    _append_numbered(
        ledger_doc,
        T.SEC_LOG,
        T.H_LOG,
        [Clock.datetime(), "1", "建立场景目录", "已建立", scene_dir.name, "收集基本信息并写分镜表"],
    )
    return plan, scene_dir


def _append_numbered(doc, title: str, header: list[str], cells: list[object]) -> int:
    """追加一行并自动编序号，返回序号。"""
    rows = doc.rows(title, header)
    numbers = [int(row["序号"]) for row in rows if row["序号"].isdigit()]
    number = (max(numbers) if numbers else 0) + 1
    doc.append_row(title, header, [number, *cells])
    return number


def check_step(step: str) -> str:
    if step not in T.PROGRESS_STEPS:
        raise UsageError(f"步骤「{step}」不合规：只能是 {'、'.join(T.PROGRESS_STEPS)}")
    return step


def add_log(
    plan: Plan, scene: Scene, step: str, did: str, result: str, files: str = "", next_step: str = ""
) -> int:
    check_step(step)
    for label, value in (("做了什么", did), ("结果", result)):
        if not value.strip():
            raise UsageError(f"流水的「{label}」不能为空")
    doc = plan.doc(scene.ledger)
    return _append_numbered(
        doc, T.SEC_LOG, T.H_LOG, [Clock.datetime(), step, did, result, files, next_step]
    )


def add_clarify(plan: Plan, scene: Scene, step: str, question: str, answer: str, impact: str) -> int:
    check_step(step)
    for label, value in (("问题或背景", question), ("用户的答复", answer), ("影响", impact)):
        if not value.strip():
            raise UsageError(f"补充澄清的「{label}」不能为空")
    doc = plan.doc(scene.ledger)
    return _append_numbered(
        doc, T.SEC_CLARIFY, T.H_CLARIFY, [Clock.date(), step, question, answer, impact]
    )


def add_todo(plan: Plan, scene: Scene, item: str, owner: str, step: str) -> int:
    check_step(step)
    if not item.strip():
        raise UsageError("待办事项不能为空")
    if owner not in T.TODO_OWNERS:
        raise UsageError(f"「等谁」只能是 {'、'.join(T.TODO_OWNERS)}")
    doc = plan.doc(scene.ledger)
    return _append_numbered(
        doc, T.SEC_TODO, T.H_TODO, ["未完成", item, owner, step, Clock.date(), ""]
    )


def finish_todo(plan: Plan, scene: Scene, number: int) -> dict[str, str]:
    doc = plan.doc(scene.ledger)
    rows = [row for row in doc.rows(T.SEC_TODO, T.H_TODO) if row["序号"] == str(number)]
    if not rows:
        raise StateError(f"待办表里没有序号为 {number} 的事项")
    if rows[0]["状态"] == "已完成":
        plan.notes.append(f"待办 {number} 已经是已完成，无变化")
        return rows[0]
    return doc.update_row(
        T.SEC_TODO, T.H_TODO, str(number), {"状态": "已完成", "完成日期": Clock.date()}
    )


def set_progress(plan: Plan, scene: Scene, step: str, status: str, note: str | None) -> dict[str, str]:
    check_step(step)
    if status not in T.PROGRESS_STATUSES:
        raise UsageError(f"进度状态「{status}」不合规：只能是 {'、'.join(T.PROGRESS_STATUSES)}")
    doc = plan.doc(scene.ledger)
    label = T.PROGRESS_STEPS[step]
    current = [row for row in doc.rows(T.SEC_PROGRESS, T.H_PROGRESS) if row["步骤"] == label]
    if not current:
        raise StateError(f"进度表里找不到「{label}」这一行")
    if current[0]["状态"] == status and note is None:
        plan.notes.append(f"步骤 {step} 已经是「{status}」，无变化")
        return current[0]
    updates: dict[str, object] = {"状态": status}
    updates["确认日期"] = Clock.date() if status == "已确认" else ""
    if note is not None:
        updates["备注"] = note
    return doc.update_row(T.SEC_PROGRESS, T.H_PROGRESS, label, updates)


def set_doc_status(plan: Plan, scene: Scene, kind: str, status: str) -> str:
    """修改剧本、分镜表、空间设计文件头里的状态行。文件不存在时按文件头建立。"""
    if kind not in T.CONTENT_DOCS:
        raise UsageError(f"内容文件「{kind}」不合规：只能是 {'、'.join(T.CONTENT_DOCS)}")
    if status not in T.DOC_STATUSES:
        raise UsageError(f"文件状态「{status}」不合规：只能是 {'、'.join(T.DOC_STATUSES)}")
    line = "状态：已确认，" + Clock.date() if status == "已确认" else "状态：待确认"
    path = scene.content_doc(kind)

    if not path.is_file():
        if kind == "画风卡":
            scene.require_assets()
        scene_id, name = scene.identity()
        text = T.content_doc(kind, scene_id, name).replace("状态：待确认", line)
        plan.new_doc(path, text)
        return f"已建立 {path.name}，{line}"

    doc = plan.doc(path)
    for index, existing in enumerate(doc.lines[:12]):
        if _STATUS_LINE.match(existing.strip()):
            if existing.strip() == line:
                plan.notes.append(f"{path.name} 已经是「{line}」，无变化")
            else:
                doc.lines[index] = line
                doc.dirty = True
            return f"{path.name}：{line}"
    raise StateError(f"{path.name} 的开头找不到「状态：」这一行，文件头可能被改动过")
