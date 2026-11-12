"""资产台账与资产版本的流转。

目录决定文件能否被使用：先验/ 和 已确认/ 可以作为输入，待确认/ 和 废弃/ 不可以。
本模块只复制和移动文件，不删除任何文件。
"""

from __future__ import annotations

import re
from pathlib import Path

from . import ledger, prompts
from . import templates as T
from .errors import StateError, UsageError
from .layout import Clock, Scene, find_files
from .naming import PRIOR, VERSION_RE, check_asset_name, check_prompt_version, check_version, next_number
from .plan import Plan


def catalog_type_files() -> list[str]:
    """资产类型文件以 skill 的 catalog/assets 目录为准，脚本不另存一份清单。"""
    catalog = Path(__file__).resolve().parents[2] / "catalog" / "assets"
    if not catalog.is_dir():
        return []
    return sorted(path.name for path in catalog.glob("*.md") if path.name != "README.md")


def init_assets(plan: Plan, scene: Scene) -> None:
    if scene.asset_ledger.exists():
        raise StateError(f"资产台账已存在，不覆盖：{scene.asset_ledger}")
    scene_id, name = scene.identity()
    for directory in T.ASSET_DIRS:
        plan.mkdir(scene.asset_dir(directory))
    plan.new_doc(scene.asset_ledger, T.asset_ledger(scene_id, name))
    ledger.add_log(plan, scene, "3A", "建立资产目录和资产台账", "已建立", "资产/资产台账.md", "逐类登记资产")


def _row(plan: Plan, scene: Scene, name: str) -> dict[str, str]:
    scene.require_assets()
    rows = plan.doc(scene.asset_ledger).rows(T.SEC_ASSETS, T.H_ASSETS)
    for row in rows:
        if row["资产名"] == name:
            return row
    raise StateError(f"资产台账里没有「{name}」，请先用 asset add 登记")


def _update(plan: Plan, scene: Scene, name: str, updates: dict[str, object]) -> None:
    plan.doc(scene.asset_ledger).update_row(T.SEC_ASSETS, T.H_ASSETS, name, updates)


def add_asset(
    plan: Plan, scene: Scene, name: str, type_file: str, spec: str, shots: str, status: str
) -> None:
    scene.require_assets()
    check_asset_name(name)
    if status not in T.ASSET_ADD_STATUSES:
        raise UsageError(
            f"登记时的状态「{status}」不合规：只能是 {'、'.join(T.ASSET_ADD_STATUSES)}。"
            "先验、待确认、已确认由对应的命令写入"
        )
    allowed = [*catalog_type_files(), T.USER_PROVIDED]
    if type_file not in allowed:
        raise UsageError(f"类型文件「{type_file}」不合规：只能是 {'、'.join(allowed)}")
    if not spec.strip() or not shots.strip():
        raise UsageError("规格要点和用于镜头都不能为空")

    doc = plan.doc(scene.asset_ledger)
    if any(row["资产名"] == name for row in doc.rows(T.SEC_ASSETS, T.H_ASSETS)):
        raise StateError(f"资产台账里已经有「{name}」")
    doc.append_row(T.SEC_ASSETS, T.H_ASSETS, [name, type_file, spec, shots, status, "", ""])


def _versions_on_disk(scene: Scene, name: str) -> dict[str, tuple[str, Path]]:
    """扫描四个目录，返回该资产每个版本所在的目录和文件。"""
    pattern = re.compile(re.escape(name) + r"_(v\d{2}|先验)$")
    found: dict[str, tuple[str, Path]] = {}
    for directory in T.ASSET_DIRS:
        folder = scene.asset_dir(directory)
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            match = pattern.match(path.stem) if path.is_file() else None
            if not match:
                continue
            version = match.group(1)
            if version in found:
                raise StateError(
                    f"{name} 的 {version} 同时出现在 {found[version][0]}/ 和 {directory}/，请先人工核对"
                )
            found[version] = (directory, path)
    return found


def _require_file(path: Path, label: str) -> Path:
    path = Path(path)
    if not path.is_file():
        raise StateError(f"找不到{label}：{path}")
    if not path.suffix:
        raise StateError(f"{label}没有扩展名，无法按规则命名：{path}")
    return path


def set_prior(plan: Plan, scene: Scene, name: str, file: Path, note: str | None) -> Path:
    """把用户指定的文件复制为先验资产。源文件不动，已有先验文件时不覆盖。"""
    row = _row(plan, scene, name)
    source = _require_file(file, "要指定为先验资产的文件")
    if row["状态"] not in T.ASSET_ADD_STATUSES:
        raise StateError(
            f"「{name}」当前状态是「{row['状态']}」，只有待制作、预备、待用户提供的资产能指定为先验"
        )
    if _versions_on_disk(scene, name):
        raise StateError(f"「{name}」在资产目录里已经有文件，不能再指定为先验")

    target = scene.asset_dir("先验") / f"{name}_{PRIOR}{source.suffix.lower()}"
    plan.copy(source, target)
    remark = f"来源：{source}"
    if note:
        remark += f"。{note}"
    if row["备注"]:
        remark = f"{row['备注']}。{remark}"
    _update(plan, scene, name, {"状态": "先验", "当前版本": PRIOR, "备注": remark})
    ledger.add_log(plan, scene, "3A", f"指定先验资产 {name}", "已存入 资产/先验/", target.name, "")
    return target


def submit_version(plan: Plan, scene: Scene, name: str, file: Path, prompt_version: str) -> tuple[str, Path]:
    """登记一个新生成的版本：取下一个版本号，复制进 待确认/。"""
    row = _row(plan, scene, name)
    source = _require_file(file, "新生成的资产文件")
    check_prompt_version(prompt_version)
    archive_path = scene.asset_prompt(name)
    if not archive_path.is_file():
        raise StateError(f"「{name}」还没有提示词档案，请先用 prompt asset 登记这次用的提示词")
    archive = plan.doc(archive_path)
    prompts.find_section(archive, prompt_version)

    on_disk = _versions_on_disk(scene, name)
    pending = [version for version, (directory, _) in on_disk.items() if directory == "待确认"]
    if pending:
        raise StateError(
            f"「{name}」的 {pending[0]} 还在 待确认/ 等用户验收。先用 asset confirm 或 asset discard 处理它"
        )

    numbers = [int(VERSION_RE.match(version).group(1)) for version in on_disk if version != PRIOR]
    numbers += [
        int(VERSION_RE.match(item["资产版本"]).group(1))
        for _, item in prompts.output_rows(archive, prompts.KIND_ASSET)
        if VERSION_RE.match(item["资产版本"])
    ]
    version = f"v{next_number(numbers):02d}"
    target = scene.asset_dir("待确认") / f"{name}_{version}{source.suffix.lower()}"
    plan.copy(source, target)

    prompts.add_output(archive, prompts.KIND_ASSET, prompt_version, [version, Clock.date(), "待确认", "", ""])
    prompts.refresh_statuses(archive, prompts.KIND_ASSET)
    _update(plan, scene, name, {"状态": "待确认"})
    prompts.upsert_index(plan, scene, name, prompts.KIND_ASSET, row["类型文件"], prompts._current_asset_output(row))
    ledger.add_log(
        plan, scene, "3B", f"登记资产版本 {name}@{version}", "待确认",
        f"{target.name}，提示词 {prompt_version}", "按类型文件验收后请用户确认",
    )
    return version, target


def _referenced_by_final_video(plan: Plan, scene: Scene, token: str) -> bool:
    """旧版本是否被某个成片用过：查视频提示词档案里含该引用且有成片产出的提示词版本。"""
    if not scene.video_prompts.is_dir():
        return False
    for path in sorted(scene.video_prompts.glob("*.md")):
        doc = plan.doc(path)
        for section in prompts.prompt_sections(doc):
            refs = doc.table_in_range(section.start, section.end, T.H_VIDEO_REFS, f"「{section.version}」")
            if not any(row["资产名@版本"] == token for row in refs.as_dicts()):
                continue
            outputs = doc.table_in_range(section.start, section.end, T.H_VIDEO_OUTPUTS, f"「{section.version}」")
            if any(row["结论"] == "成片" for row in outputs.as_dicts()):
                return True
    return False


def confirm_version(plan: Plan, scene: Scene, name: str, version: str, note: str | None) -> list[str]:
    """用户确认后：移入 已确认/，成为当前版本，被取代的旧版本一并处理。"""
    row = _row(plan, scene, name)
    check_version(version)
    on_disk = _versions_on_disk(scene, name)
    if version not in on_disk:
        raise StateError(f"资产目录里找不到 {name}@{version}")
    directory, path = on_disk[version]
    messages: list[str] = []
    if directory == "已确认" and row["当前版本"] == version:
        plan.notes.append(f"{name}@{version} 已经是已确认的当前版本，无变化")
        return messages
    if directory != "待确认":
        raise StateError(f"{name}@{version} 在 {directory}/ 里，只有 待确认/ 里的版本能确认")

    archive = plan.doc(scene.asset_prompt(name))
    plan.move(path, scene.asset_dir("已确认") / path.name)
    prompts.update_output(
        archive, prompts.KIND_ASSET, version, {"结论": "已确认", "验收与用户意见": note or "用户确认"}
    )
    messages.append(f"{name}@{version} 移入 已确认/，成为当前版本")

    # 被取代的旧版本：被成片用过的留在已确认里标为旧版，其余移入废弃
    old = row["当前版本"]
    if old and old != version and VERSION_RE.match(old) and old in on_disk and on_disk[old][0] == "已确认":
        if _referenced_by_final_video(plan, scene, f"{name}@{old}"):
            prompts.update_output(archive, prompts.KIND_ASSET, old, {"结论": "旧版"})
            messages.append(f"旧版本 {old} 被成片用过，留在 已确认/ 并标为旧版，只用于复跑")
        else:
            old_path = on_disk[old][1]
            plan.move(old_path, scene.asset_dir("废弃") / old_path.name)
            prompts.update_output(
                archive, prompts.KIND_ASSET, old, {"结论": "废弃", "偏差": f"被 {version} 取代"}
            )
            messages.append(f"旧版本 {old} 没有被成片用过，移入 废弃/")
    elif old == PRIOR:
        messages.append("原先验文件保留在 先验/，当前版本改为新确认的版本")

    prompts.refresh_statuses(archive, prompts.KIND_ASSET)
    _update(plan, scene, name, {"状态": "已确认", "当前版本": version})
    updated = dict(row, 当前版本=version)
    prompts.upsert_index(
        plan, scene, name, prompts.KIND_ASSET, row["类型文件"], prompts._current_asset_output(updated)
    )
    ledger.add_log(plan, scene, "3B", f"用户确认资产 {name}@{version}", "已确认", path.name, "")
    return messages


def discard_version(plan: Plan, scene: Scene, name: str, version: str, reason: str) -> list[str]:
    """验收不通过或用户不要：移入 废弃/，记下偏差。不在不合格的图上修补。"""
    row = _row(plan, scene, name)
    check_version(version)
    if not reason.strip():
        raise UsageError("--reason 不能为空：写明具体偏差，下一个提示词版本据此纠正")
    on_disk = _versions_on_disk(scene, name)
    if version not in on_disk:
        raise StateError(f"资产目录里找不到 {name}@{version}")
    directory, path = on_disk[version]
    if directory == "废弃":
        plan.notes.append(f"{name}@{version} 已经在 废弃/，无变化")
        return []
    if directory == "先验":
        raise StateError("先验资产由用户指定，不能用本命令废弃")

    archive = plan.doc(scene.asset_prompt(name))
    plan.move(path, scene.asset_dir("废弃") / path.name)
    prompts.update_output(archive, prompts.KIND_ASSET, version, {"结论": "废弃", "偏差": reason})
    prompts.refresh_statuses(archive, prompts.KIND_ASSET)

    # 废弃后台账回到哪个状态，取决于是否还有可用的当前版本
    current = row["当前版本"]
    if current == version:
        current = ""
    if current == PRIOR:
        status = "先验"
    elif current and current in on_disk and on_disk[current][0] == "已确认":
        status = "已确认"
    elif PRIOR in on_disk and on_disk[PRIOR][0] == "先验":
        # 废弃的是生成版本，但这项资产原本有用户指定的先验文件，回到先验
        status, current = "先验", PRIOR
    else:
        status, current = "待制作", ""
    _update(plan, scene, name, {"状态": status, "当前版本": current})
    prompts.upsert_index(
        plan, scene, name, prompts.KIND_ASSET, row["类型文件"],
        prompts._current_asset_output({"当前版本": current}),
    )
    ledger.add_log(
        plan, scene, "3B", f"废弃资产版本 {name}@{version}", f"台账状态改为{status}",
        path.name, "从合格的输入重新生成，不在该图上修补",
    )
    messages = [f"{name}@{version} 移入 废弃/，台账状态改为「{status}」"]

    # 连续废弃达到 3 个版本时提醒：按规则应停止生成，先与用户商量
    outputs = sorted(
        (item for _, item in prompts.output_rows(archive, prompts.KIND_ASSET)),
        key=lambda item: item["资产版本"],
    )
    streak = 0
    for item in reversed(outputs):
        if item["结论"] != "废弃" or item["偏差"].startswith("被 "):
            break
        streak += 1
    if streak >= 3:
        messages.append(
            f"「{name}」已连续 {streak} 个版本废弃。按规则停止生成，向用户说明各版本的偏差并商量下一步"
        )
    return messages
