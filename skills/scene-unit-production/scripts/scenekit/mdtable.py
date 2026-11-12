"""Markdown 文档中表格的读取与改写。

台账都是 Markdown，脚本只读写它负责的表格。定位方式是「标题 + 表头」，
任何一项对不上就报错停下，不猜测也不自动修复。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import StateError
from .fsops import replace_with_retry

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")


def escape_cell(value: object) -> str:
    """单元格内容不能含裸竖线和换行，否则表格结构会被破坏。"""
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return text.replace("|", "\\|").replace("\n", "<br>")


def split_row(line: str) -> list[str]:
    """把一行表格拆成单元格，转义的竖线还原为普通字符。"""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]

    cells: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text) and text[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if char == "|":
            cells.append("".join(current).strip())
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells


def render_row(cells: list[object], indent: str = "") -> str:
    return indent + "| " + " | ".join(escape_cell(cell) for cell in cells) + " |"


def render_table(header: list[str], rows: list[list[object]], indent: str = "") -> list[str]:
    lines = [render_row(header, indent), indent + "| " + " | ".join("---" for _ in header) + " |"]
    lines.extend(render_row(row, indent) for row in rows)
    return lines


@dataclass
class Table:
    header: list[str]
    rows: list[list[str]]
    start: int  # 表头所在行号
    end: int  # 表格最后一行的下一行
    indent: str

    def as_dicts(self) -> list[dict[str, str]]:
        return [dict(zip(self.header, row)) for row in self.rows]


class Document:
    """一份按行保存的 Markdown 文档。所有改动先在内存里完成，save 时一次性落盘。"""

    def __init__(self, path: Path, text: str):
        self.path = Path(path)
        self.lines = text.replace("\r\n", "\n").split("\n")
        self.dirty = False

    @classmethod
    def load(cls, path: Path) -> "Document":
        path = Path(path)
        if not path.is_file():
            raise StateError(f"找不到文件：{path}")
        return cls(path, path.read_text(encoding="utf-8"))

    def text(self) -> str:
        return "\n".join(self.lines)

    def save(self) -> int:
        """先写同目录的临时文件再替换，避免写到一半时留下残缺的台账。返回替换时的重试次数。"""
        temp_path = self.path.with_name(self.path.name + ".tmp")
        temp_path.write_text(self.text(), encoding="utf-8", newline="\n")
        retries = replace_with_retry(temp_path, self.path)
        self.dirty = False
        return retries

    # ---------- 标题与小节 ----------

    def headings(self) -> list[tuple[int, int, str]]:
        """返回 (行号, 级别, 标题文字)。代码块里的 # 不算标题，提示词正文不会被误判。"""
        result: list[tuple[int, int, str]] = []
        fence: tuple[str, int] | None = None
        for index, line in enumerate(self.lines):
            fence_match = _FENCE.match(line)
            if fence_match:
                mark = fence_match.group(1)
                if fence is None:
                    fence = (mark[0], len(mark))
                elif mark[0] == fence[0] and len(mark) >= fence[1]:
                    fence = None
                continue
            if fence is not None:
                continue
            heading_match = _HEADING.match(line)
            if heading_match:
                result.append((index, len(heading_match.group(1)), heading_match.group(2)))
        return result

    def has_section(self, title: str, level: int | None = None) -> bool:
        return any(
            text == title and (level is None or lvl == level) for _, lvl, text in self.headings()
        )

    def section(self, title: str, level: int | None = None) -> tuple[int, int]:
        """返回小节的 (标题行号, 结束行号)。结束行号是下一个同级或更高级标题的行号。"""
        headings = self.headings()
        matches = [
            (pos, item)
            for pos, item in enumerate(headings)
            if item[2] == title and (level is None or item[1] == level)
        ]
        if not matches:
            raise StateError(f"{self.path.name} 里找不到标题「{title}」")
        if len(matches) > 1:
            raise StateError(f"{self.path.name} 里标题「{title}」出现了 {len(matches)} 次，无法确定位置")
        pos, (start, lvl, _) = matches[0]
        end = len(self.lines)
        for next_start, next_level, _ in headings[pos + 1 :]:
            if next_level <= lvl:
                end = next_start
                break
        return start, end

    # ---------- 表格 ----------

    def tables_in(self, start: int, end: int) -> list[Table]:
        tables: list[Table] = []
        fence: tuple[str, int] | None = None
        index = start
        while index < end:
            line = self.lines[index]
            fence_match = _FENCE.match(line)
            if fence_match:
                mark = fence_match.group(1)
                if fence is None:
                    fence = (mark[0], len(mark))
                elif mark[0] == fence[0] and len(mark) >= fence[1]:
                    fence = None
                index += 1
                continue
            stripped = line.strip()
            is_header = (
                fence is None
                and stripped.startswith("|")
                and index + 1 < end
                and _SEPARATOR.match(self.lines[index + 1].strip()) is not None
            )
            if not is_header:
                index += 1
                continue
            indent = line[: len(line) - len(line.lstrip())]
            header = split_row(line)
            rows: list[list[str]] = []
            cursor = index + 2
            while cursor < end and self.lines[cursor].strip().startswith("|"):
                cells = split_row(self.lines[cursor])
                # 行内单元格数量与表头不一致时补齐或截断，保持列对齐
                cells = (cells + [""] * len(header))[: len(header)]
                rows.append(cells)
                cursor += 1
            tables.append(Table(header, rows, index, cursor, indent))
            index = cursor
        return tables

    def table(self, title: str, header: list[str], level: int | None = None) -> Table:
        start, end = self.section(title, level)
        return self.table_in_range(start, end, header, f"「{title}」")

    def table_in_range(self, start: int, end: int, header: list[str], where: str) -> Table:
        for table in self.tables_in(start, end):
            if table.header == header:
                return table
        raise StateError(
            f"{self.path.name} 的{where}下找不到表头为「{' | '.join(header)}」的表格，"
            "表格可能被手工改动过，请先恢复表头"
        )

    def replace_table(self, table: Table) -> None:
        self.lines[table.start : table.end] = render_table(table.header, table.rows, table.indent)
        self.dirty = True

    def rows(self, title: str, header: list[str], level: int | None = None) -> list[dict[str, str]]:
        return self.table(title, header, level).as_dicts()

    def append_row(
        self, title: str, header: list[str], row: list[object], level: int | None = None
    ) -> None:
        table = self.table(title, header, level)
        # 内存里保存原始值，渲染时统一转义一次，避免重复转义
        table.rows.append(["" if cell is None else str(cell) for cell in row])
        self.replace_table(table)

    def update_row(
        self,
        title: str,
        header: list[str],
        key: str,
        updates: dict[str, object],
        level: int | None = None,
        key_column: str | None = None,
    ) -> dict[str, str]:
        """按首列（或指定列）的值找到唯一一行并更新若干列，返回更新前的内容。"""
        table = self.table(title, header, level)
        column = header.index(key_column) if key_column else 0
        matches = [row for row in table.rows if row[column] == key]
        if not matches:
            raise StateError(f"{self.path.name} 的「{title}」表里找不到「{key}」这一行")
        if len(matches) > 1:
            raise StateError(f"{self.path.name} 的「{title}」表里「{key}」出现了多行")
        row = matches[0]
        before = dict(zip(header, row))
        for name, value in updates.items():
            row[header.index(name)] = "" if value is None else str(value)
        self.replace_table(table)
        return before

    # ---------- 行级插入 ----------

    def insert_lines(self, index: int, new_lines: list[str]) -> None:
        self.lines[index:index] = new_lines
        self.dirty = True

    def append_block(self, new_lines: list[str]) -> None:
        """在文档末尾追加一段，保证与前文之间恰好空一行。"""
        while self.lines and self.lines[-1].strip() == "":
            self.lines.pop()
        self.lines.extend(["", *new_lines, ""])
        self.dirty = True

    def append_to_section(self, title: str, new_lines: list[str], level: int | None = None) -> None:
        """在小节末尾（下一个同级标题之前）插入一段。"""
        _, end = self.section(title, level)
        insert_at = end
        while insert_at > 0 and self.lines[insert_at - 1].strip() == "":
            insert_at -= 1
        self.insert_lines(insert_at, ["", *new_lines])
        # 插入位置之后必须留一个空行，再接下一个标题
        tail = insert_at + 1 + len(new_lines)
        if tail >= len(self.lines) or self.lines[tail].strip() != "":
            self.insert_lines(tail, [""])
