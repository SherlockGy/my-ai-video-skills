"""执行计划：一条命令要做的全部文件操作和文档改动。

每条命令先把所有校验做完，把要做的事登记进计划，最后统一执行。
这样 --dry-run 只需打印计划，校验失败时也不会留下任何改动。
本模块只提供新建、复制和移动，不提供删除。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from .errors import StateError
from .fsops import replace_with_retry
from .mdtable import Document


@dataclass
class FileOp:
    kind: str  # mkdir、write、copy、move
    target: Path
    source: Path | None = None
    content: str | None = None

    def describe(self, root: Path) -> str:
        target = _relative(self.target, root)
        if self.kind == "mkdir":
            return f"建立目录 {target}"
        if self.kind == "write":
            return f"新建文件 {target}"
        if self.kind == "copy":
            return f"复制 {self.source} 到 {target}"
        return f"移动 {_relative(self.source, root)} 到 {target}"


def _relative(path: Path | None, root: Path) -> str:
    if path is None:
        return ""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


class Plan:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.file_ops: list[FileOp] = []
        self._docs: dict[Path, Document] = {}
        self._new_docs: dict[Path, Document] = {}
        self.notes: list[str] = []

    # ---------- 文档 ----------

    def doc(self, path: Path) -> Document:
        """同一份文档在一条命令里只加载一次，多处改动落在同一个对象上。"""
        path = Path(path)
        if path in self._new_docs:
            return self._new_docs[path]
        if path not in self._docs:
            self._docs[path] = Document.load(path)
        return self._docs[path]

    def new_doc(self, path: Path, text: str) -> Document:
        """登记一份本次要新建的文档，后续步骤可以继续在内存里修改它。"""
        path = Path(path)
        if path.exists() or path in self._new_docs:
            raise StateError(f"文件已存在，不覆盖：{path}")
        document = Document(path, text)
        document.dirty = True
        self._new_docs[path] = document
        return document

    def doc_exists(self, path: Path) -> bool:
        path = Path(path)
        return path in self._new_docs or path.is_file()

    # ---------- 文件 ----------

    def mkdir(self, path: Path) -> None:
        if not Path(path).is_dir():
            self.file_ops.append(FileOp("mkdir", Path(path)))

    def copy(self, source: Path, target: Path) -> None:
        self._require_source(source)
        self._require_free(target)
        self.file_ops.append(FileOp("copy", Path(target), Path(source)))

    def move(self, source: Path, target: Path) -> None:
        self._require_source(source)
        self._require_free(target)
        self.file_ops.append(FileOp("move", Path(target), Path(source)))

    def _require_source(self, source: Path) -> None:
        if not Path(source).is_file():
            raise StateError(f"找不到源文件：{source}")

    def _require_free(self, target: Path) -> None:
        target = Path(target)
        planned = any(op.target == target for op in self.file_ops if op.kind != "mkdir")
        if target.exists() or planned:
            raise StateError(f"目标文件已存在，不覆盖：{target}")

    # ---------- 输出与执行 ----------

    def describe(self) -> list[str]:
        lines = [op.describe(self.root) for op in self.file_ops]
        lines.extend(f"新建文件 {_relative(path, self.root)}" for path in self._new_docs)
        lines.extend(
            f"更新 {_relative(path, self.root)}" for path, doc in self._docs.items() if doc.dirty
        )
        return lines

    def _note_retry(self, retries: int, path: Path) -> None:
        if retries:
            self.notes.append(f"写入 {_relative(path, self.root)} 时文件被其他程序短暂占用，重试 {retries} 次后成功")

    def execute(self) -> None:
        """先动文件，再写文档。中途失败时报告已完成的步骤，便于用 check 命令核对。"""
        done: list[str] = []
        try:
            for op in self.file_ops:
                if op.kind == "mkdir":
                    op.target.mkdir(parents=True, exist_ok=True)
                elif op.kind == "copy":
                    op.target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(op.source, op.target)
                elif op.kind == "move":
                    op.target.parent.mkdir(parents=True, exist_ok=True)
                    self._note_retry(replace_with_retry(op.source, op.target), op.target)
                done.append(op.describe(self.root))

            for path, document in self._new_docs.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                self._note_retry(document.save(), path)
                done.append(f"新建文件 {_relative(path, self.root)}")

            for path, document in self._docs.items():
                if document.dirty:
                    self._note_retry(document.save(), path)
                    done.append(f"更新 {_relative(path, self.root)}")
        except OSError as error:
            finished = "；".join(done) if done else "无"
            raise StateError(
                f"执行中途失败：{error}。已完成的步骤：{finished}。"
                "请运行 check 命令核对台账与目录是否一致"
            ) from error
