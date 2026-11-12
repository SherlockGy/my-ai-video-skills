"""命名规则：资产名、版本号、提示词版本、段名、镜号。"""

from __future__ import annotations

import re

from .errors import UsageError

ASSET_CATEGORIES = ("画风", "角色", "场景", "镜头", "声音")

# 资产名各段之间用连字符连接。下划线和 @ 留给版本后缀和引用写法，名字里不允许出现。
_FORBIDDEN_IN_NAME = re.compile(r"[\s_@|/\\:*?\"<>\[\]]")
VERSION_RE = re.compile(r"^v(\d{2})$")
PROMPT_VERSION_RE = re.compile(r"^P(\d{2})$")
SEGMENT_RE = re.compile(r"^段-S(\d{2})(?:-S(\d{2}))?$")
SHOTS_RE = re.compile(r"^S(\d{2})(?:-S(\d{2}))?$")
PRIOR = "先验"


def check_asset_name(name: str) -> str:
    parts = name.split("-")
    if len(parts) < 2 or any(part == "" for part in parts):
        raise UsageError(
            f"资产名「{name}」不合规：应为「类别-对象-造型-用途-细分」，各段用连字符连接且不能为空"
        )
    if parts[0] not in ASSET_CATEGORIES:
        raise UsageError(
            f"资产名「{name}」的类别「{parts[0]}」不合规：只能是 {'、'.join(ASSET_CATEGORIES)}"
        )
    bad = _FORBIDDEN_IN_NAME.search(name)
    if bad:
        raise UsageError(f"资产名「{name}」里不能出现「{bad.group(0)}」，也不能有空格")
    return name


def check_version(version: str) -> str:
    if not VERSION_RE.match(version):
        raise UsageError(f"版本号「{version}」不合规：应为 v 加两位数字，例如 v01")
    return version


def check_asset_ref_version(version: str) -> str:
    if version != PRIOR and not VERSION_RE.match(version):
        raise UsageError(f"资产版本「{version}」不合规：应为「先验」或 v 加两位数字")
    return version


def check_prompt_version(version: str) -> str:
    if not PROMPT_VERSION_RE.match(version):
        raise UsageError(f"提示词版本「{version}」不合规：应为 P 加两位数字，例如 P01")
    return version


def check_segment(name: str) -> str:
    match = SEGMENT_RE.match(name)
    if not match:
        raise UsageError(f"段名「{name}」不合规：应为「段-S01-S03」或「段-S04」这样的写法")
    if match.group(2) is not None and int(match.group(2)) <= int(match.group(1)):
        raise UsageError(f"段名「{name}」不合规：结束镜号必须大于起始镜号")
    return name


def parse_shots(text: str) -> list[int]:
    """把 S01-S03 解析为 [1, 2, 3]，S04 解析为 [4]。"""
    match = SHOTS_RE.match(text)
    if not match:
        raise UsageError(f"镜号范围「{text}」不合规：应为「S01-S03」或「S04」这样的写法")
    first = int(match.group(1))
    last = int(match.group(2)) if match.group(2) is not None else first
    if first < 1 or last < first or (match.group(2) is not None and last == first):
        raise UsageError(f"镜号范围「{text}」不合规：结束镜号必须大于起始镜号，镜号从 01 起")
    return list(range(first, last + 1))


def shot_label(number: int) -> str:
    return f"S{number:02d}"


def segment_name(shots: list[int]) -> str:
    if len(shots) == 1:
        return f"段-{shot_label(shots[0])}"
    return f"段-{shot_label(shots[0])}-{shot_label(shots[-1])}"


def segment_shots(name: str) -> list[int]:
    match = SEGMENT_RE.match(name)
    if not match:
        raise UsageError(f"段名「{name}」不合规")
    first = int(match.group(1))
    last = int(match.group(2)) if match.group(2) is not None else first
    return list(range(first, last + 1))


def next_number(existing: list[int], limit: int = 99) -> int:
    number = (max(existing) if existing else 0) + 1
    if number > limit:
        raise UsageError(f"编号已达到上限 {limit}")
    return number


def split_ref(text: str) -> tuple[str, str, str]:
    """把「资产名@版本=职责」拆成三段。"""
    if "=" not in text:
        raise UsageError(f"参考输入「{text}」不合规：应为「资产名@版本=职责」")
    target, role = text.split("=", 1)
    role = role.strip()
    if "@" not in target:
        raise UsageError(f"参考输入「{text}」不合规：缺少「@版本」")
    name, version = target.rsplit("@", 1)
    name, version = name.strip(), version.strip()
    if not role:
        raise UsageError(f"参考输入「{text}」不合规：职责不能为空")
    check_asset_name(name)
    check_asset_ref_version(version)
    return name, version, role
