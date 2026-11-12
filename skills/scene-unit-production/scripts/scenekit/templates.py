"""台账和档案的格式定义。

各文件的标题、表头、枚举值只在这里定义一次，步骤文件不再重复模板。
改格式时改这里，并同步检查 checks.py 和测试。
"""

from __future__ import annotations

# ---------- 进度台账 ----------

PROGRESS_STEPS = {
    "1": "1 剧本与分镜",
    "2": "2 空间设计",
    "3A": "3A 资产梳理",
    "3B": "3B 资产补齐",
    "4": "4 视频生成",
    "5": "5 质检与审片",
}
PROGRESS_STATUSES = ("未开始", "进行中", "已确认", "退回")
TODO_OWNERS = ("用户", "Agent")
TODO_STATUSES = ("未完成", "已完成")

SEC_REQUEST = "原始需求"
SEC_INFO = "基本信息"
SEC_CLARIFY = "补充澄清"
SEC_PROGRESS = "进度"
SEC_TODO = "待办"
SEC_VIDEO = "视频生成与质检"
SEC_SEGMENTS = "分段表"
SEC_LOG = "流水"

H_INFO = ["项目", "内容"]
H_CLARIFY = ["序号", "日期", "所在步骤", "问题或背景", "用户的答复", "影响"]
H_PROGRESS = ["步骤", "状态", "确认日期", "备注"]
H_TODO = ["序号", "状态", "事项", "等谁", "来源步骤", "登记日期", "完成日期"]
H_LOG = ["序号", "日期时间", "步骤", "做了什么", "结果", "涉及的文件或资产", "下一步"]
H_SEGMENTS = ["段名", "镜号", "各镜时长", "帧数", "时长", "路线", "状态", "成片版本", "备注"]
H_VIDEO_VERSIONS = ["版本", "轮次", "提示词版本", "种子", "所在目录", "硬性项", "总分", "结论", "用户意见"]

SEGMENT_STATUSES = ("待生成", "待实跑", "待审片", "成片", "待重跑", "转兜底", "已拆分")
VIDEO_ROUTES = ("多参考", "关键帧固定", "首帧与首尾帧", "姿态与深度控制", "参考视频")
VIDEO_DIRS = ("待审片", "成片", "废片")
VIDEO_CONCLUSIONS = ("待质检", "成片", "废片")

# ---------- 内容文件 ----------

CONTENT_DOCS = ("剧本", "分镜表", "空间设计", "画风卡")
DOC_STATUSES = ("待确认", "已确认")

# ---------- 资产 ----------

ASSET_DIRS = ("先验", "已确认", "待确认", "废弃")
ASSET_STATUSES = ("先验", "待制作", "待确认", "已确认", "预备", "待用户提供")
ASSET_ADD_STATUSES = ("待制作", "预备", "待用户提供")
USER_PROVIDED = "用户提供"

SEC_ASSETS = "资产"
SEC_EXPRESSIONS = "表情清单"
SEC_COVERAGE = "镜头覆盖"

H_ASSETS = ["资产名", "类型文件", "规格要点", "用于镜头", "状态", "当前版本", "备注"]
H_EXPRESSIONS = ["角色与造型", "表情", "幅度", "镜号", "对应资产"]
H_COVERAGE = ["镜号", "景别", "机位空景", "角色资产", "定位图", "其他"]

# ---------- 提示词 ----------

PROMPT_STATUSES = ("试用中", "已确认", "弃用")
ASSET_OUTPUT_CONCLUSIONS = ("待确认", "已确认", "废弃", "旧版")

H_INDEX = ["对象", "类别", "类型文件或路线", "有效版本", "状态", "产出的当前版本", "档案"]
H_ASSET_REFS = ["图序", "资产名@版本", "取用时所在目录", "留存文件", "职责"]
H_ASSET_OUTPUTS = ["资产版本", "日期", "结论", "验收与用户意见", "偏差"]
H_VIDEO_REFS = ["标签", "资产名@版本", "取用时所在目录", "留存文件", "职责"]
H_VIDEO_OUTPUTS = ["视频版本", "种子", "结论"]


def _table(header: list[str], rows: list[list[str]] | None = None) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    for row in rows or []:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def progress_ledger(scene_id: str, name: str, date: str, request: str, scene_dir: str) -> str:
    quoted = "\n".join(f"  > {line}" if line.strip() else "  >" for line in request.strip().split("\n"))
    info_rows = [
        ["场景目录", scene_dir],
        ["是否属于多场景项目", "否"],
        ["素材库路径", "待定"],
        ["输入类型", "待定"],
        ["画幅与宽高", "待定"],
        ["帧率", "24"],
        ["目标总时长", "待定"],
        ["出镜角色与造型", "待定"],
        ["对白", "待定"],
        ["对白语言", "待定"],
        ["配乐方式", "待定"],
        ["画风卡", "待定"],
    ]
    progress_rows = [
        [label, "进行中" if key == "1" else "未开始", "", ""] for key, label in PROGRESS_STEPS.items()
    ]
    return f"""# 进度台账：{scene_id} {name}

维护规则：
- 进入任一步骤前先读本文件。每次停下来等用户或结束工作前更新本文件。
- 「原始需求」只在建立时写入，之后不改。需求有变化写进「补充澄清」。
- 「补充澄清」和「流水」只在末尾追加，不改、不删已有条目。写错了就追加一条更正。
- 「基本信息」「进度」「待办」随变化就地更新。基本信息有改动时，同时在「补充澄清」追加一条说明原因。待办完成后把状态改为已完成并写日期，不删除。
- 「视频生成与质检」里每个视频版本一行，只追加，版本的结论和所在目录变化时更新该行。
- 本文件不写提示词正文。提示词在 `提示词/` 下的档案里，这里只写「对象@提示词版本」。
- 各表格由配套脚本读写。手工修改时保持表头和列数不变。

## {SEC_REQUEST}

- 提出日期：{date}
- 用户原话：

{quoted}

## {SEC_INFO}

{_table(H_INFO, info_rows)}

## {SEC_CLARIFY}

{_table(H_CLARIFY)}

## {SEC_PROGRESS}

{_table(H_PROGRESS, progress_rows)}

## {SEC_TODO}

{_table(H_TODO)}

## {SEC_VIDEO}

### {SEC_SEGMENTS}

{_table(H_SEGMENTS)}

## {SEC_LOG}

{_table(H_LOG)}
"""


def content_doc(kind: str, scene_id: str, name: str) -> str:
    return f"# {kind}：{scene_id} {name}\n\n状态：待确认\n"


def prompt_index(scene_id: str, name: str) -> str:
    return f"""# 提示词索引：{scene_id} {name}

管理规则：
- 所有提示词只放在本目录下。资产的档案在 `资产/`，视频的档案在 `视频/`，每个对象一份文件。进度台账和资产台账不写提示词正文，只写「对象@提示词版本」。
- 一个提示词版本指一套参考输入加一份提示词全文，视频的还包括与固定配置的差异。有任何改动就是新版本，编号 `P01`、`P02`……只换种子不算新版本。
- 档案里已有版本的全文不改写、不删除，新版本追加在后面。
- 提示词用到的每一个文件，包括图片、参考视频、控制视频和音频，都在 `参考文件/` 留存一份。提交生成时使用留存的这一份。
- `参考文件/` 里的文件不移动、不改名、不修改、不删除。它只用于追溯和按原样复跑某个提示词版本。
- 写新的提示词版本时，取图只能来自 `资产/先验/` 和 `资产/已确认/` 的当前版本。
- 本表和各档案由配套脚本读写。手工修改时保持表头和列数不变。

{_table(H_INDEX)}
"""


def asset_ledger(scene_id: str, name: str) -> str:
    return f"""# 资产台账：{scene_id} {name}

资产层级：场景级
素材库路径：待定

## {SEC_ASSETS}

{_table(H_ASSETS)}

## {SEC_EXPRESSIONS}

{_table(H_EXPRESSIONS)}

## {SEC_COVERAGE}

{_table(H_COVERAGE)}
"""


def asset_prompt_header(name: str, type_file: str, usage: str, spec: str) -> str:
    return f"""# 提示词：{name}

- 类型文件：{type_file}
- 用途：{usage}
- 规格要点：{spec}
"""


def video_prompt_header(segment: str, shots: str, route: str, frames: int, seconds: str) -> str:
    return f"""# 提示词：{segment}

- 镜号：{shots}
- 路线：{route}
- 帧数与时长：{frames} 帧，{seconds} 秒
"""
