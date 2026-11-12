"""提示词档案、提示词索引和参考文件留存。

一个提示词版本 = 一套参考输入 + 一份提示词全文（视频另含配置差异）。
档案里的版本只追加；参考文件留存一份后不再移动，资产文件怎样流转都不影响追溯。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from . import ledger
from . import templates as T
from .errors import StateError, UsageError
from .layout import Clock, Scene, find_files
from .mdtable import Document, render_table
from .naming import PRIOR, PROMPT_VERSION_RE, next_number, split_ref
from .plan import Plan

_P_TITLE = re.compile(r"^(P\d{2}) · (试用中|已确认|弃用) · (\d{4}-\d{2}-\d{2})$")
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
_AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a"}

KIND_ASSET = "资产"
KIND_VIDEO = "视频"


@dataclass
class PromptSection:
    version: str
    status: str
    date: str
    start: int
    end: int


@dataclass
class ResolvedRef:
    name: str
    version: str
    role: str
    path: Path
    directory: str
    label: str = ""

    @property
    def token(self) -> str:
        return f"{self.name}@{self.version}"


# ---------- 档案内的版本小节 ----------


def prompt_sections(doc: Document) -> list[PromptSection]:
    headings = doc.headings()
    sections: list[PromptSection] = []
    for position, (start, level, title) in enumerate(headings):
        match = _P_TITLE.match(title)
        if level != 2 or not match:
            continue
        end = len(doc.lines)
        for next_start, next_level, _ in headings[position + 1 :]:
            if next_level <= 2:
                end = next_start
                break
        sections.append(PromptSection(match.group(1), match.group(2), match.group(3), start, end))
    return sections


def find_section(doc: Document, version: str) -> PromptSection:
    for section in prompt_sections(doc):
        if section.version == version:
            return section
    raise StateError(f"{doc.path.name} 里没有提示词版本 {version}，请先用 prompt 命令登记")


def _outputs_header(kind: str) -> list[str]:
    return T.H_ASSET_OUTPUTS if kind == KIND_ASSET else T.H_VIDEO_OUTPUTS


def output_rows(doc: Document, kind: str) -> list[tuple[str, dict[str, str]]]:
    """返回全部产出行，每行附带它所属的提示词版本。"""
    header = _outputs_header(kind)
    result: list[tuple[str, dict[str, str]]] = []
    for section in prompt_sections(doc):
        table = doc.table_in_range(section.start, section.end, header, f"「{section.version}」")
        result.extend((section.version, row) for row in table.as_dicts())
    return result


def add_output(doc: Document, kind: str, prompt_version: str, row: list[object]) -> None:
    section = find_section(doc, prompt_version)
    header = _outputs_header(kind)
    table = doc.table_in_range(section.start, section.end, header, f"「{prompt_version}」")
    table.rows.append([str(cell) for cell in row])
    doc.replace_table(table)


def update_output(doc: Document, kind: str, output_version: str, updates: dict[str, str]) -> str:
    """更新某个产出版本所在的行，返回它所属的提示词版本。"""
    header = _outputs_header(kind)
    for section in prompt_sections(doc):
        table = doc.table_in_range(section.start, section.end, header, f"「{section.version}」")
        for row in table.rows:
            if row[0] == output_version:
                for column, value in updates.items():
                    row[header.index(column)] = value
                doc.replace_table(table)
                return section.version
    raise StateError(f"{doc.path.name} 的产出表里没有 {output_version}，提示词档案与文件对不上")


def refresh_statuses(doc: Document, kind: str) -> None:
    """按产出结论重算每个提示词版本的状态，并改写小节标题。"""
    good = {"已确认", "旧版"} if kind == KIND_ASSET else {"成片"}
    bad = {"废弃"} if kind == KIND_ASSET else {"废片"}
    header = _outputs_header(kind)
    sections = prompt_sections(doc)
    for position, section in enumerate(sections):
        table = doc.table_in_range(section.start, section.end, header, f"「{section.version}」")
        conclusions = [row["结论"] for row in table.as_dicts()]
        has_newer = position < len(sections) - 1
        if any(item in good for item in conclusions):
            status = "已确认"
        elif conclusions and all(item in bad for item in conclusions) and has_newer:
            status = "弃用"
        else:
            status = "试用中"
        title = f"## {section.version} · {status} · {section.date}"
        if doc.lines[section.start] != title:
            doc.lines[section.start] = title
            doc.dirty = True


def effective_version(doc: Document) -> tuple[str, str]:
    """有效版本：最新的已确认版本；没有已确认的，取最新的一个。"""
    sections = prompt_sections(doc)
    if not sections:
        return "无", "无"
    confirmed = [section for section in sections if section.status == "已确认"]
    chosen = confirmed[-1] if confirmed else sections[-1]
    return chosen.version, chosen.status


# ---------- 索引 ----------


def upsert_index(
    plan: Plan, scene: Scene, obj: str, kind: str, type_or_route: str, current_output: str
) -> None:
    scene.require_prompts()
    archive_path = scene.asset_prompt(obj) if kind == KIND_ASSET else scene.video_prompt(obj)
    version, status = effective_version(plan.doc(archive_path))
    index = plan.doc(scene.prompt_index)
    table = _index_table(index)
    row = [obj, kind, type_or_route, version, status, current_output or "无", f"{kind}/{obj}.md"]
    for existing in table.rows:
        if existing[0] == obj and existing[1] == kind:
            existing[:] = row
            break
    else:
        table.rows.append(row)
    index.replace_table(table)


def _index_table(index: Document):
    for table in index.tables_in(0, len(index.lines)):
        if table.header == T.H_INDEX:
            return table
    raise StateError("提示词索引.md 里找不到索引表，表头可能被改动过")


# ---------- 参考输入的校验与留存 ----------


def _asset_rows(plan: Plan, scene: Scene) -> dict[str, dict[str, str]]:
    scene.require_assets()
    rows = plan.doc(scene.asset_ledger).rows(T.SEC_ASSETS, T.H_ASSETS)
    return {row["资产名"]: row for row in rows}


def resolve_ref(scene: Scene, asset_rows: dict[str, dict[str, str]], text: str) -> ResolvedRef:
    """参考输入只能取自先验或已确认目录，并且必须是台账里的当前版本。"""
    name, version, role = split_ref(text)
    row = asset_rows.get(name)
    if row is None:
        raise StateError(f"资产台账里没有「{name}」，不能作为参考输入")

    directory = "先验" if version == PRIOR else "已确认"
    stem = f"{name}_{version}"
    files = find_files(scene.asset_dir(directory), stem)
    if not files:
        for other in ("待确认", "废弃"):
            if find_files(scene.asset_dir(other), stem):
                raise StateError(f"{name}@{version} 在 {other}/ 里，只有先验和已确认的文件能作为输入")
        raise StateError(f"在 资产/{directory}/ 里找不到 {name}@{version} 的文件")
    if len(files) > 1:
        raise StateError(f"资产/{directory}/ 里 {stem} 有多个不同扩展名的文件，无法确定用哪一个")
    if row["当前版本"] != version:
        raise StateError(
            f"{name}@{version} 不是当前版本，台账的当前版本是「{row['当前版本'] or '无'}」。"
            "写新的提示词版本只能用当前版本"
        )
    return ResolvedRef(name, version, role, files[0], directory)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def retain(plan: Plan, scene: Scene, refs: list[ResolvedRef]) -> list[Path]:
    """把参考输入留存到 提示词/参考文件/，已留存且内容相同的不重复复制。"""
    retained: list[Path] = []
    planned: set[Path] = set()
    for ref in refs:
        target = scene.retained / ref.path.name
        retained.append(target)
        if target in planned:
            continue
        planned.add(target)
        if target.exists():
            if _sha256(target) != _sha256(ref.path):
                raise StateError(
                    f"提示词/参考文件/{target.name} 已存在，但内容与 资产/{ref.directory}/ 里的同名文件不同。"
                    "留存的文件不应被修改，请核对后再继续"
                )
            continue
        plan.copy(ref.path, target)
    return retained


# ---------- 新增提示词版本 ----------


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _fenced(text: str) -> list[str]:
    """提示词全文放进代码块。围栏长度比正文里最长的一串波浪线多一位，避免被正文截断。"""
    longest = max((len(run) for run in re.findall(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    body = [("  " + line) if line.strip() else "" for line in text.strip("\n").split("\n")]
    return [f"  {fence}text", *body, f"  {fence}"]


def _next_prompt_version(doc: Document) -> str:
    numbers = [int(PROMPT_VERSION_RE.match(s.version).group(1)) for s in prompt_sections(doc)]
    return f"P{next_number(numbers):02d}"


def _prompt_body(text: str | None, program_steps: str | None) -> list[str]:
    if text is not None:
        return _fenced(text)
    return ["  无，程序处理：" + _one_line(program_steps or "")]


def _read_text_arg(text_file: Path | None, program_steps: str | None, allow_program: bool) -> str | None:
    if text_file is not None and program_steps is not None:
        raise UsageError("--text-file 与 --program-steps 不能同时使用")
    if text_file is None:
        if not allow_program:
            raise UsageError("缺少 --text-file")
        if not (program_steps or "").strip():
            raise UsageError("缺少 --text-file。程序裁切或拼贴没有提示词时改用 --program-steps 说明处理步骤")
        return None
    path = Path(text_file)
    if not path.is_file():
        raise StateError(f"找不到提示词文件：{path}")
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise StateError(f"提示词文件是空的：{path}")
    return text


def add_asset_prompt(
    plan: Plan,
    scene: Scene,
    asset: str,
    text_file: Path | None,
    program_steps: str | None,
    refs: list[str],
    source: str,
    change: str,
    method: str,
) -> dict[str, object]:
    for label, value in (("--source", source), ("--change", change), ("--method", method)):
        if not value.strip():
            raise UsageError(f"{label} 不能为空")
    text = _read_text_arg(text_file, program_steps, allow_program=True)
    for item in refs:
        split_ref(item)

    rows = _asset_rows(plan, scene)
    row = rows.get(asset)
    if row is None:
        raise StateError(f"资产台账里没有「{asset}」，请先用 asset add 登记")
    resolved = [resolve_ref(scene, rows, item) for item in refs]
    for position, ref in enumerate(resolved, start=1):
        ref.label = f"图 {position}"

    archive_path = scene.asset_prompt(asset)
    if plan.doc_exists(archive_path):
        doc = plan.doc(archive_path)
    else:
        doc = plan.new_doc(
            archive_path, T.asset_prompt_header(asset, row["类型文件"], row["用于镜头"], row["规格要点"])
        )
    version = _next_prompt_version(doc)
    retained = retain(plan, scene, resolved)

    ref_rows = [
        [ref.label, ref.token, ref.directory, target.name, ref.role]
        for ref, target in zip(resolved, retained)
    ]
    block = [
        f"## {version} · 试用中 · {Clock.date()}",
        "",
        f"- 来源：{_one_line(source)}",
        f"- 相对上一版的改动：{_one_line(change)}",
        f"- 工具与方式：{_one_line(method)}",
        "- 参考图，按传入顺序：",
        "",
        *render_table(T.H_ASSET_REFS, ref_rows, "  "),
        "",
        "- 提示词全文：",
        "",
        *_prompt_body(text, program_steps),
        "",
        "- 产出：",
        "",
        *render_table(T.H_ASSET_OUTPUTS, [], "  "),
    ]
    doc.append_block(block)
    refresh_statuses(doc, KIND_ASSET)
    upsert_index(plan, scene, asset, KIND_ASSET, row["类型文件"], _current_asset_output(row))
    ledger.add_log(
        plan, scene, "3B", f"新增提示词版本 {asset}@{version}", "试用中",
        "、".join(ref.token for ref in resolved), "按该提示词生成后用 asset submit 登记",
    )
    return {
        "对象": asset,
        "提示词版本": version,
        "档案": archive_path,
        "留存文件": retained,
    }


def _current_asset_output(row: dict[str, str]) -> str:
    current = row.get("当前版本", "")
    return current if current and current != PRIOR else "无"


def _label_for(path: Path, counters: dict[str, int]) -> str:
    suffix = path.suffix.lower()
    if suffix in _IMAGE_EXT:
        kind = "Picture"
    elif suffix in _VIDEO_EXT:
        kind = "Video"
    elif suffix in _AUDIO_EXT:
        kind = "Audio"
    else:
        raise StateError(f"无法从扩展名判断 {path.name} 是图片、视频还是音频")
    counters[kind] = counters.get(kind, 0) + 1
    return f"<{kind} {counters[kind]}>"


def add_video_prompt(
    plan: Plan,
    scene: Scene,
    segment: str,
    route: str,
    text_file: Path,
    refs: list[str],
    controls: list[str],
    source: str,
    change: str,
    config_diff: str,
) -> dict[str, object]:
    for label, value in (("--source", source), ("--change", change), ("--config-diff", config_diff)):
        if not value.strip():
            raise UsageError(f"{label} 不能为空，没有内容时写「无」")
    for item in [*refs, *controls]:
        split_ref(item)
    text = _read_text_arg(text_file, None, allow_program=False)
    archive_path = scene.video_prompt(segment)
    if not plan.doc_exists(archive_path):
        raise StateError(f"找不到 提示词/视频/{segment}.md，请先用 video plan 建立这一段")

    rows = _asset_rows(plan, scene)
    resolved = [resolve_ref(scene, rows, item) for item in refs]
    counters: dict[str, int] = {}
    for ref in resolved:
        ref.label = _label_for(ref.path, counters)
    control_refs = [resolve_ref(scene, rows, item) for item in controls]
    for ref in control_refs:
        if ref.path.suffix.lower() not in _VIDEO_EXT:
            raise StateError(f"控制视频 {ref.token} 不是视频文件")
        ref.label = "控制视频"
    everything = resolved + control_refs

    doc = plan.doc(archive_path)
    version = _next_prompt_version(doc)
    retained = retain(plan, scene, everything)
    # 标签放进反引号，否则 Markdown 预览会把 <Picture 1> 当成 HTML 标签隐藏
    ref_rows = [
        [f"`{ref.label}`" if ref.label.startswith("<") else ref.label, ref.token, ref.directory, target.name, ref.role]
        for ref, target in zip(everything, retained)
    ]
    block = [
        f"## {version} · 试用中 · {Clock.date()}",
        "",
        f"- 来源：{_one_line(source)}",
        f"- 相对上一版的改动：{_one_line(change)}",
        f"- 配置差异：{_one_line(config_diff)}",
        "- 参考输入，按接入顺序：",
        "",
        *render_table(T.H_VIDEO_REFS, ref_rows, "  "),
        "",
        "- 提示词全文：",
        "",
        *_fenced(text or ""),
        "",
        "- 产出：",
        "",
        *render_table(T.H_VIDEO_OUTPUTS, [], "  "),
    ]
    doc.append_block(block)
    refresh_statuses(doc, KIND_VIDEO)
    return {
        "对象": segment,
        "提示词版本": version,
        "档案": archive_path,
        "留存文件": retained,
        "标签": [ref.label for ref in everything],
        "路线": route,
    }
