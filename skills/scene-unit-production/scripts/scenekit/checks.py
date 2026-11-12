"""一致性检查与断点摘要。两者都只读，不改任何文件。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import prompts
from . import templates as T
from .errors import SceneKitError
from .layout import Scene
from .mdtable import Document
from .naming import PRIOR, SEGMENT_RE, VERSION_RE, check_asset_name

ERROR = "错误"
HINT = "提示"
_NAME_TOKEN = re.compile(r"(?:画风|角色|场景|镜头|声音)-[^\s、，,；;<>|]+")


@dataclass
class Issue:
    level: str
    area: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"级别": self.level, "范围": self.area, "问题": self.message}


class _Collector:
    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def error(self, area: str, message: str) -> None:
        self.issues.append(Issue(ERROR, area, message))

    def hint(self, area: str, message: str) -> None:
        self.issues.append(Issue(HINT, area, message))

    def guard(self, area: str, action):
        """执行一段读取。读不出来时记为错误并继续检查其余部分。"""
        try:
            return action()
        except SceneKitError as error:
            self.error(area, str(error))
            return None


def run_checks(scene: Scene) -> list[Issue]:
    found = _Collector()
    ledger_doc = found.guard("进度台账", lambda: Document.load(scene.ledger))
    if ledger_doc is not None:
        _check_ledger(scene, ledger_doc, found)
    if scene.asset_ledger.is_file():
        _check_assets(scene, found)
    else:
        found.hint("资产", "还没有资产台账，步骤 3A 开始时运行 asset init")
    _check_prompts(scene, found)
    if ledger_doc is not None:
        _check_videos(scene, ledger_doc, found)
    return found.issues


def _check_ledger(scene: Scene, doc: Document, found: _Collector) -> None:
    area = "进度台账"
    for title, header in (
        (T.SEC_INFO, T.H_INFO), (T.SEC_CLARIFY, T.H_CLARIFY), (T.SEC_PROGRESS, T.H_PROGRESS),
        (T.SEC_TODO, T.H_TODO), (T.SEC_SEGMENTS, T.H_SEGMENTS), (T.SEC_LOG, T.H_LOG),
    ):
        found.guard(area, lambda t=title, h=header: doc.table(t, h))

    progress = found.guard(area, lambda: doc.rows(T.SEC_PROGRESS, T.H_PROGRESS)) or []
    labels = [row["步骤"] for row in progress]
    for label in T.PROGRESS_STEPS.values():
        if label not in labels:
            found.error(area, f"进度表缺少「{label}」这一行")
    for row in progress:
        if row["状态"] not in T.PROGRESS_STATUSES:
            found.error(area, f"进度表「{row['步骤']}」的状态「{row['状态']}」不在允许的取值内")

    for row in found.guard(area, lambda: doc.rows(T.SEC_TODO, T.H_TODO)) or []:
        if row["状态"] not in T.TODO_STATUSES:
            found.error(area, f"待办 {row['序号']} 的状态「{row['状态']}」不在允许的取值内")

    for kind in ("剧本", "分镜表"):
        if not scene.content_doc(kind).is_file():
            found.error("内容文件", f"缺少 {kind}.md")

    # 进度台账不写提示词正文：出现代码块或参考标签时提醒
    text = doc.text()
    if "~~~" in text or "```" in text or "<Picture" in text or "subject_definitions" in text:
        found.hint(area, "进度台账里疑似写入了提示词正文。提示词只放在 提示词/ 下的档案里")


def _check_assets(scene: Scene, found: _Collector) -> None:
    area = "资产"
    doc = found.guard(area, lambda: Document.load(scene.asset_ledger))
    if doc is None:
        return
    rows = found.guard(area, lambda: doc.rows(T.SEC_ASSETS, T.H_ASSETS))
    if rows is None:
        return
    found.guard(area, lambda: doc.table(T.SEC_EXPRESSIONS, T.H_EXPRESSIONS))
    coverage = found.guard(area, lambda: doc.rows(T.SEC_COVERAGE, T.H_COVERAGE)) or []

    names: dict[str, dict[str, str]] = {}
    for row in rows:
        name = row["资产名"]
        if name in names:
            found.error(area, f"资产台账里「{name}」登记了多行")
        names[name] = row
        found.guard(area, lambda n=name: check_asset_name(n))
        if row["状态"] not in T.ASSET_STATUSES:
            found.error(area, f"「{name}」的状态「{row['状态']}」不在允许的取值内")

    # 逐个目录扫描文件，按资产名归集各版本所在位置
    on_disk: dict[str, dict[str, list[str]]] = {}
    pattern = re.compile(r"^(?P<name>.+)_(?P<version>v\d{2}|先验)$")
    for directory in T.ASSET_DIRS:
        folder = scene.asset_dir(directory)
        if not folder.is_dir():
            found.error(area, f"缺少目录 资产/{directory}/")
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file():
                continue
            match = pattern.match(path.stem)
            if not match:
                found.error(area, f"资产/{directory}/{path.name} 的文件名不符合「资产名_版本」的规则")
                continue
            name, version = match.group("name"), match.group("version")
            if name not in names:
                found.error(area, f"资产/{directory}/{path.name} 对应的资产没有在台账登记")
            if (version == PRIOR) != (directory == "先验"):
                found.error(area, f"资产/{directory}/{path.name} 的版本后缀与所在目录不符")
            on_disk.setdefault(name, {}).setdefault(version, []).append(directory)

    for name, row in names.items():
        versions = on_disk.get(name, {})
        for version, places in versions.items():
            if len(places) > 1:
                found.error(area, f"「{name}」的 {version} 同时出现在 {'、'.join(places)}")
        status, current = row["状态"], row["当前版本"]
        pending = [v for v, places in versions.items() if "待确认" in places]
        if status == "先验" and "先验" not in versions.get(PRIOR, []):
            found.error(area, f"「{name}」状态是先验，但 资产/先验/ 里没有它的文件")
        if status == "已确认" and "已确认" not in versions.get(current, []):
            found.error(area, f"「{name}」状态是已确认，但 资产/已确认/ 里没有当前版本 {current or '（空）'}")
        if status == "待确认" and not pending:
            found.error(area, f"「{name}」状态是待确认，但 资产/待确认/ 里没有它的文件")
        if status != "待确认" and pending:
            found.error(area, f"「{name}」在 资产/待确认/ 里有 {'、'.join(pending)}，台账状态却是「{status}」")
        if len(pending) > 1:
            found.error(area, f"「{name}」同时有多个版本在 待确认/：{'、'.join(pending)}")
        if status in T.ASSET_ADD_STATUSES and current:
            found.error(area, f"「{name}」状态是「{status}」，当前版本却写着 {current}")

    # 镜头覆盖表引用的资产必须存在；尚不可用的给出提示
    for row in coverage:
        for column in ("机位空景", "角色资产", "定位图", "其他"):
            for token in _NAME_TOKEN.findall(row[column].replace("<br>", "、")):
                if token not in names:
                    found.error("镜头覆盖", f"{row['镜号']} 引用的「{token}」不在资产台账里")
                elif names[token]["状态"] not in ("先验", "已确认"):
                    found.hint("镜头覆盖", f"{row['镜号']} 需要的「{token}」还不可用，状态是「{names[token]['状态']}」")

    _check_asset_prompts(scene, names, on_disk, found)


def _check_asset_prompts(scene: Scene, names, on_disk, found: _Collector) -> None:
    area = "资产提示词"
    for name, versions in on_disk.items():
        generated = [version for version in versions if version != PRIOR]
        if not generated or name not in names:
            continue
        archive_path = scene.asset_prompt(name)
        if not archive_path.is_file():
            found.error(area, f"「{name}」有生成的版本，却没有提示词档案 提示词/资产/{name}.md")
            continue
        doc = found.guard(area, lambda p=archive_path: Document.load(p))
        outputs = found.guard(area, lambda d=doc: prompts.output_rows(d, prompts.KIND_ASSET)) if doc else None
        if outputs is None:
            continue
        recorded = {item["资产版本"]: item["结论"] for _, item in outputs}
        for version in generated:
            if version not in recorded:
                found.error(area, f"「{name}」的 {version} 没有登记在提示词档案的产出表里")
                continue
            place = versions[version][0]
            expected = {"待确认": {"待确认"}, "已确认": {"已确认", "旧版"}, "废弃": {"废弃"}}.get(place, set())
            if recorded[version] not in expected:
                found.error(
                    area, f"「{name}」的 {version} 在 资产/{place}/，档案里的结论却是「{recorded[version]}」"
                )


def _check_prompts(scene: Scene, found: _Collector) -> None:
    area = "提示词"
    if not scene.prompt_index.is_file():
        found.error(area, "缺少 提示词/提示词索引.md")
        return
    index = found.guard(area, lambda: Document.load(scene.prompt_index))
    indexed: set[tuple[str, str]] = set()
    if index is not None:
        table = found.guard(area, lambda: prompts._index_table(index))
        if table is not None:
            indexed = {(row["对象"], row["类别"]) for row in table.as_dicts()}

    for kind, folder, refs_header in (
        (prompts.KIND_ASSET, scene.asset_prompts, T.H_ASSET_REFS),
        (prompts.KIND_VIDEO, scene.video_prompts, T.H_VIDEO_REFS),
    ):
        if not folder.is_dir():
            found.error(area, f"缺少目录 提示词/{kind}/")
            continue
        for path in sorted(folder.glob("*.md")):
            doc = found.guard(area, lambda p=path: Document.load(p))
            if doc is None:
                continue
            sections = prompts.prompt_sections(doc)
            if sections and (path.stem, kind) not in indexed:
                found.error(area, f"提示词/{kind}/{path.name} 没有登记在提示词索引里")
            for section in sections:
                table = found.guard(
                    area,
                    lambda d=doc, s=section, h=refs_header: d.table_in_range(s.start, s.end, h, f"「{s.version}」"),
                )
                for row in table.as_dicts() if table else []:
                    if row["留存文件"] and not (scene.retained / row["留存文件"]).is_file():
                        found.error(
                            area,
                            f"{path.stem}@{section.version} 的参考文件 {row['留存文件']} 不在 提示词/参考文件/ 里",
                        )


def _check_videos(scene: Scene, ledger_doc: Document, found: _Collector) -> None:
    area = "视频"
    segments = found.guard(area, lambda: ledger_doc.rows(T.SEC_SEGMENTS, T.H_SEGMENTS)) or []
    names = {row["段名"] for row in segments}
    pattern = re.compile(r"^(?P<segment>段-S\d{2}(?:-S\d{2})?)_(?P<version>v\d{2})$")

    on_disk: dict[str, dict[str, str]] = {}
    for directory in T.VIDEO_DIRS:
        folder = scene.video_dir(directory)
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file():
                continue
            match = pattern.match(path.stem)
            if not match:
                # 成片目录里允许放场景内拼接的整场视频
                if not (directory == "成片" and path.stem.startswith("场景-")):
                    found.error(area, f"{directory}/{path.name} 的文件名不符合「段名_版本」的规则")
                continue
            segment, version = match.group("segment"), match.group("version")
            if segment not in names:
                found.error(area, f"{directory}/{path.name} 对应的段没有在分段表登记")
            if version in on_disk.setdefault(segment, {}):
                found.error(area, f"{segment} 的 {version} 同时出现在多个目录")
            on_disk[segment][version] = directory

    for row in segments:
        segment = row["段名"]
        if not SEGMENT_RE.match(segment):
            found.error(area, f"分段表里的段名「{segment}」不合规")
            continue
        if row["状态"] not in T.SEGMENT_STATUSES:
            found.error(area, f"「{segment}」的状态「{row['状态']}」不在允许的取值内")
        if row["路线"] not in T.VIDEO_ROUTES:
            found.error(area, f"「{segment}」的路线「{row['路线']}」不在允许的取值内")
        versions = found.guard(area, lambda s=segment: ledger_doc.rows(s, T.H_VIDEO_VERSIONS, level=3))
        if versions is None:
            continue
        disk = on_disk.get(segment, {})
        finals = [v["版本"] for v in versions if v["所在目录"] == "成片"]
        if len(finals) > 1:
            found.error(area, f"「{segment}」有多个成片：{'、'.join(finals)}，每段只能有一个当前成片")
        final = row["成片版本"]
        if VERSION_RE.match(final or "") and final not in finals:
            found.error(area, f"分段表写「{segment}」的成片版本是 {final}，版本表里它却不在成片目录")
        if row["状态"] == "成片" and not finals:
            found.error(area, f"「{segment}」状态是成片，版本表里却没有成片")
        for version in versions:
            label, place = version["版本"], version["所在目录"]
            if place not in T.VIDEO_DIRS:
                found.error(area, f"{segment}@{label} 的所在目录「{place}」不在允许的取值内")
            elif disk.get(label) != place:
                actual = disk.get(label)
                where = f"实际在 {actual}/" if actual else "三个目录里都没有这个文件"
                found.error(area, f"版本表写 {segment}@{label} 在 {place}/，{where}")
        for label in disk:
            if label not in {version["版本"] for version in versions}:
                found.error(area, f"{disk[label]}/ 里的 {segment}_{label} 没有登记在版本表里")
        if not scene.video_prompt(segment).is_file():
            found.error(area, f"「{segment}」没有提示词档案 提示词/视频/{segment}.md")


# ---------- 断点摘要 ----------


def summarize(scene: Scene, log_limit: int, item_limit: int) -> dict[str, object]:
    """断点摘要：当前步骤、未完成待办、未完成的资产、各段状态和最近的流水。"""
    doc = Document.load(scene.ledger)
    scene_id, name = scene.identity()
    progress = doc.rows(T.SEC_PROGRESS, T.H_PROGRESS)
    current = next((row["步骤"] for row in progress if row["状态"] != "已确认"), "全部已确认")

    todos = [row for row in doc.rows(T.SEC_TODO, T.H_TODO) if row["状态"] != "已完成"]
    logs = doc.rows(T.SEC_LOG, T.H_LOG)
    segments = doc.rows(T.SEC_SEGMENTS, T.H_SEGMENTS)

    asset_counts: dict[str, int] = {}
    open_assets: list[dict[str, str]] = []
    if scene.asset_ledger.is_file():
        for row in Document.load(scene.asset_ledger).rows(T.SEC_ASSETS, T.H_ASSETS):
            asset_counts[row["状态"]] = asset_counts.get(row["状态"], 0) + 1
            if row["状态"] in ("待确认", "待制作", "待用户提供"):
                open_assets.append({"资产名": row["资产名"], "状态": row["状态"], "类型文件": row["类型文件"]})
    # 待确认排在最前：已有版本等用户验收，应先处理
    order = {"待确认": 0, "待制作": 1, "待用户提供": 2}
    open_assets.sort(key=lambda item: order[item["状态"]])

    return {
        "场景": f"{scene_id} {name}",
        "当前步骤": current,
        "进度": [{"步骤": row["步骤"], "状态": row["状态"]} for row in progress],
        "未完成待办": _bounded(todos, item_limit),
        "资产统计": asset_counts,
        "未完成资产": _bounded(open_assets, item_limit),
        "分段": [
            {"段名": row["段名"], "状态": row["状态"], "成片版本": row["成片版本"]} for row in segments
        ],
        "最近流水": {
            "总数": len(logs),
            "返回数": min(len(logs), log_limit),
            "条目": logs[-log_limit:] if log_limit > 0 else [],
        },
    }


def _bounded(items: list, limit: int) -> dict[str, object]:
    return {"总数": len(items), "返回数": min(len(items), limit), "条目": items[:limit]}
