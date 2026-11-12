"""配套脚本的测试。只用标准库，在临时目录里运行，不依赖真实项目。

运行：在 scripts 目录下执行 uv run python -m unittest discover -s tests -v
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scenekit import cli, frames  # noqa: E402
from scenekit.layout import Clock  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def call(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def call_json(*argv: str) -> tuple[int, dict]:
    code, out, _ = call(*argv, "--json")
    return code, json.loads(out)


def snapshot(root: Path) -> dict[str, str]:
    """目录下每个文件的内容摘要，用于证明校验失败或预演时没有任何改动。"""
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            result[path.relative_to(root).as_posix() + "/"] = "dir"
    return result


class Base(unittest.TestCase):
    def setUp(self):
        Clock.fixed = datetime(2026, 11, 12, 10, 30)
        self.tmp = Path(tempfile.mkdtemp(prefix="scenekit-"))
        self.request = self.tmp / "需求.txt"
        self.request.write_text("做一场后台化妆间的戏，\n角色无聊地练习各种表情。", encoding="utf-8")
        self.library = self.tmp / "素材库"
        self.library.mkdir()

    def tearDown(self):
        Clock.fixed = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_file(self, name: str, content: bytes = PNG) -> Path:
        path = self.library / name
        path.write_bytes(content + name.encode("utf-8"))
        return path

    def init_scene(self) -> Path:
        code, out, err = call("init", "--root", str(self.tmp), "--id", "01", "--name", "化妆间", "--request-file", str(self.request))
        self.assertEqual(code, 0, err)
        return self.tmp / "场景-01-化妆间"

    def scene_with_assets(self) -> Path:
        scene = self.init_scene()
        self.ok("asset", "init", "--scene", str(scene))
        return scene

    def ok(self, *argv: str) -> str:
        code, out, err = call(*argv)
        self.assertEqual(code, 0, f"{argv}\n{out}\n{err}")
        return out

    def fails(self, expected: int, *argv: str) -> str:
        code, out, err = call(*argv)
        self.assertEqual(code, expected, f"{argv}\n{out}\n{err}")
        return err

    def prompt_file(self, text: str = "Prompt body.\n") -> Path:
        path = self.tmp / f"prompt-{len(list(self.tmp.glob('prompt-*')))}.txt"
        path.write_text(text, encoding="utf-8")
        return path


# ---------- 控制参数与参数合法性 ----------


class ControlAndUsageTests(Base):
    def test_version_alone(self):
        code, out, _ = call("--version")
        self.assertEqual(code, 0)
        self.assertIn("0.1.0", out)

    def test_version_with_command_is_rejected(self):
        self.assertEqual(call("init", "--version")[0], 2)
        self.assertEqual(call("--version", "--help")[0], 2)

    def test_help_for_root_group_and_leaf(self):
        for argv in (["--help"], ["-h"], ["asset", "--help"], ["asset", "submit", "--help"], ["calc", "length", "--help"]):
            code, out, _ = call(*argv)
            self.assertEqual(code, 0, argv)
            self.assertIn("usage", out.lower())

    def test_leaf_help_lists_required_and_side_effects(self):
        _, out, _ = call("asset", "submit", "--help")
        self.assertIn("必填参数：--scene、--name、--file、--prompt", out)
        self.assertIn("--dry-run", out)
        _, out, _ = call("calc", "length", "--help")
        self.assertNotIn("--dry-run", out)

    def test_help_with_business_params_is_rejected_without_side_effects(self):
        before = snapshot(self.tmp)
        code, _, err = call("init", "--root", str(self.tmp), "--help")
        self.assertEqual(code, 2)
        self.assertIn("--help 只能单独使用", err)
        self.assertEqual(snapshot(self.tmp), before)

    def test_help_with_unknown_or_extra_args_is_rejected(self):
        self.assertEqual(call("init", "--bogus", "--help")[0], 2)
        self.assertEqual(call("init", "extra", "--help")[0], 2)
        self.assertEqual(call("check", "--json", "--help")[0], 2)

    def test_unknown_param_typo_and_extra_positional(self):
        self.assertEqual(call("calc", "length", "--duration", "4")[0], 2)
        self.assertEqual(call("calc", "length", "--durations", "4", "extra")[0], 2)
        self.assertEqual(call("nosuch")[0], 2)

    def test_abbreviated_option_is_not_accepted(self):
        self.assertEqual(call("calc", "length", "--dur", "4")[0], 2)

    def test_single_value_option_repeated_is_rejected(self):
        code, _, err = call("calc", "length", "--durations", "4", "--durations", "5")
        self.assertEqual(code, 2)
        self.assertIn("只能出现一次", err)

    def test_list_option_may_repeat(self):
        scene = self.scene_with_assets()
        code, _, err = call(
            "prompt", "asset", "--scene", str(scene), "--asset", "角色-艾拉-常服-脸部定妆",
            "--text-file", str(self.prompt_file()), "--ref", "a@v01=x", "--ref", "b@v01=y",
            "--source", "新写", "--change", "无", "--method", "GPT",
        )
        # 列表参数可以重复，失败原因应是资产名不合规，而不是参数重复
        self.assertEqual(code, 2)
        self.assertNotIn("只能出现一次", err)

    def test_missing_required(self):
        code, _, err = call("init", "--root", str(self.tmp))
        self.assertEqual(code, 2)
        self.assertIn("--id", err)
        self.assertIn("--request-file", err)

    def test_group_without_subcommand(self):
        self.assertEqual(call("asset")[0], 2)
        self.assertEqual(call()[0], 2)

    def test_dry_run_not_offered_on_read_only_commands(self):
        self.assertEqual(call("calc", "length", "--durations", "4", "--dry-run")[0], 2)
        scene = self.init_scene()
        self.assertEqual(call("check", "--scene", str(scene), "--dry-run")[0], 2)
        self.assertEqual(call("status", "--scene", str(scene), "--dry-run")[0], 2)

    def test_json_error_shape(self):
        code, data = call_json("calc", "length", "--durations", "abc")
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"]["type"], "UsageError")

    def test_no_delete_command_exists(self):
        words = {word for path, *_ in cli.COMMANDS for word in path}
        for banned in ("delete", "remove", "rm", "del", "clean", "purge", "prune", "删除", "清理"):
            self.assertNotIn(banned, words)

    def test_no_delete_call_in_source(self):
        source_dir = Path(cli.__file__).resolve().parent
        for path in source_dir.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for call_name in ("unlink(", "rmtree(", "os.remove(", "rmdir(", "shutil.rmtree"):
                self.assertNotIn(call_name, text, f"{path.name} 里出现了 {call_name}")


# ---------- 帧数计算 ----------


class LengthTests(Base):
    def test_three_shots(self):
        code, data = call_json("calc", "length", "--durations", "4,4,4.25")
        self.assertEqual(code, 0)
        self.assertEqual(data["data"]["帧数"], 294)
        self.assertEqual(data["data"]["切点时间"], ["00:04.000", "00:08.000"])
        self.assertEqual(data["data"]["各镜帧范围"][-1]["结束帧"], 293)

    def test_exact_legal_length(self):
        result = frames.compute_length([8.0])
        self.assertEqual(result.length, 192)
        self.assertFalse(result.padded)

    def test_short_is_padded_to_minimum(self):
        result = frames.compute_length([3.0])
        self.assertEqual(result.length, 124)
        self.assertTrue(result.padded)

    def test_too_long_is_rejected(self):
        self.assertEqual(call("calc", "length", "--durations", "8,7.2")[0], 3)

    def test_bad_values(self):
        for value in ("", "0", "-1,2", "a,b"):
            self.assertEqual(call("calc", "length", "--durations", value)[0], 2, value)

    def test_legal_lengths_follow_grid(self):
        self.assertTrue(all((n - 5) % 17 == 0 for n in frames.LEGAL_LENGTHS))
        self.assertEqual(frames.LEGAL_LENGTHS[0], 124)
        self.assertEqual(frames.LEGAL_LENGTHS[-1], 362)

    def test_timestamp_format(self):
        self.assertEqual(frames.format_timestamp(63.5), "01:03.500")


# ---------- 初始化与进度台账 ----------


class LedgerTests(Base):
    def test_init_creates_skeleton(self):
        scene = self.init_scene()
        for rel in ("进度台账.md", "剧本.md", "分镜表.md", "提示词/提示词索引.md", "提示词/资产", "提示词/视频", "提示词/参考文件"):
            self.assertTrue((scene / rel).exists(), rel)
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("> 做一场后台化妆间的戏，", ledger)
        self.assertIn("| 1 | 2026-11-12 10:30 | 1 | 建立场景目录 |", ledger)
        self.assertIn("| 1 剧本与分镜 | 进行中 |", ledger)
        self.assertIn("| 对白语言 | 待定 |", ledger)
        self.assertIn("| 配乐方式 | 待定 |", ledger)
        self.assertEqual((scene / "剧本.md").read_text(encoding="utf-8"), "# 剧本：01 化妆间\n\n状态：待确认\n")

    def test_init_refuses_existing_and_bad_names(self):
        self.init_scene()
        before = snapshot(self.tmp)
        self.fails(3, "init", "--root", str(self.tmp), "--id", "01", "--name", "化妆间", "--request-file", str(self.request))
        self.fails(2, "init", "--root", str(self.tmp), "--id", "0 1", "--name", "x", "--request-file", str(self.request))
        self.fails(2, "init", "--root", str(self.tmp), "--id", "02", "--name", "a/b", "--request-file", str(self.request))
        self.fails(3, "init", "--root", str(self.tmp / "nope"), "--id", "02", "--name", "x", "--request-file", str(self.request))
        self.assertEqual(snapshot(self.tmp), before)

    def test_init_dry_run_changes_nothing(self):
        before = snapshot(self.tmp)
        code, data = call_json("init", "--root", str(self.tmp), "--id", "01", "--name", "化妆间", "--request-file", str(self.request), "--dry-run")
        self.assertEqual(code, 0)
        self.assertTrue(data["dry_run"])
        self.assertTrue(any("进度台账.md" in item for item in data["changes"]))
        self.assertEqual(snapshot(self.tmp), before)

    def test_log_clarify_todo_progress(self):
        scene = str(self.init_scene())
        self.ok("log", "add", "--scene", scene, "--step", "1", "--did", "写分镜表", "--result", "待确认", "--files", "分镜表.md", "--next", "请用户确认")
        self.ok("clarify", "add", "--scene", scene, "--step", "1", "--question", "画幅？", "--answer", "竖屏", "--impact", "分镜按 9:16")
        self.ok("todo", "add", "--scene", scene, "--item", "等用户确认分镜表", "--owner", "用户", "--step", "1")
        self.ok("todo", "done", "--scene", scene, "--number", "1")
        out = self.ok("todo", "done", "--scene", scene, "--number", "1")
        self.assertIn("无变化", out)
        self.ok("progress", "set", "--scene", scene, "--step", "1", "--status", "已确认")
        text = (Path(scene) / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 1 剧本与分镜 | 已确认 | 2026-11-12 |", text)
        self.assertIn("| 1 | 已完成 | 等用户确认分镜表 | 用户 | 1 | 2026-11-12 | 2026-11-12 |", text)
        self.assertIn("| 1 | 2026-11-12 | 1 | 画幅？ | 竖屏 | 分镜按 9:16 |", text)
        self.assertIn("| 2 | 2026-11-12 10:30 | 1 | 写分镜表 |", text)

    def test_progress_same_value_is_no_change(self):
        scene = str(self.init_scene())
        out = self.ok("progress", "set", "--scene", scene, "--step", "1", "--status", "进行中")
        self.assertIn("无变化", out)

    def test_ledger_validation(self):
        scene = str(self.init_scene())
        before = snapshot(self.tmp)
        self.fails(2, "log", "add", "--scene", scene, "--step", "9", "--did", "x", "--result", "y")
        self.fails(2, "todo", "add", "--scene", scene, "--item", "x", "--owner", "别人", "--step", "1")
        self.fails(2, "progress", "set", "--scene", scene, "--step", "1", "--status", "完成")
        self.fails(3, "todo", "done", "--scene", scene, "--number", "7")
        self.fails(3, "log", "add", "--scene", str(self.tmp), "--step", "1", "--did", "x", "--result", "y")
        self.assertEqual(snapshot(self.tmp), before)

    def test_cell_with_pipe_and_newline_is_escaped(self):
        scene = str(self.init_scene())
        self.ok("log", "add", "--scene", scene, "--step", "1", "--did", "a|b", "--result", "第一行\n第二行")
        code, data = call_json("status", "--scene", scene)
        self.assertEqual(code, 0)
        last = data["data"]["最近流水"]["条目"][-1]
        self.assertEqual(last["做了什么"], "a|b")
        self.assertEqual(last["结果"], "第一行<br>第二行")

    def test_doc_set_status(self):
        scene = self.init_scene()
        self.ok("doc", "set-status", "--scene", str(scene), "--doc", "分镜表", "--status", "已确认")
        self.assertIn("状态：已确认，2026-11-12", (scene / "分镜表.md").read_text(encoding="utf-8"))
        self.ok("doc", "set-status", "--scene", str(scene), "--doc", "空间设计", "--status", "待确认")
        self.assertTrue((scene / "空间设计.md").is_file())
        self.fails(2, "doc", "set-status", "--scene", str(scene), "--doc", "台账", "--status", "已确认")

    def test_style_card_lives_in_assets(self):
        scene = self.init_scene()
        self.fails(3, "doc", "set-status", "--scene", str(scene), "--doc", "画风卡", "--status", "待确认")
        self.assertFalse((scene / "资产").exists())
        self.ok("asset", "init", "--scene", str(scene))
        self.ok("doc", "set-status", "--scene", str(scene), "--doc", "画风卡", "--status", "待确认")
        self.ok("doc", "set-status", "--scene", str(scene), "--doc", "画风卡", "--status", "已确认")
        self.assertIn("状态：已确认，2026-11-12", (scene / "资产" / "画风卡.md").read_text(encoding="utf-8"))
        self.assertEqual(call("check", "--scene", str(scene))[0], 0)

    def test_damaged_table_header_is_reported(self):
        scene = self.init_scene()
        ledger = scene / "进度台账.md"
        ledger.write_text(ledger.read_text(encoding="utf-8").replace("| 序号 | 日期时间 |", "| 编号 | 日期时间 |"), encoding="utf-8")
        err = self.fails(3, "log", "add", "--scene", str(scene), "--step", "1", "--did", "x", "--result", "y")
        self.assertIn("表头", err)

    def test_status_bounds(self):
        scene = str(self.init_scene())
        for _ in range(8):
            self.ok("log", "add", "--scene", scene, "--step", "1", "--did", "x", "--result", "y")
        code, data = call_json("status", "--scene", scene, "--logs", "3")
        self.assertEqual(data["data"]["最近流水"]["总数"], 9)
        self.assertEqual(data["data"]["最近流水"]["返回数"], 3)
        self.fails(2, "status", "--scene", scene, "--logs", "51")
        self.fails(2, "status", "--scene", scene, "--limit", "0")


# ---------- 资产流转 ----------


class AssetTests(Base):
    FACE = "角色-艾拉-常服-脸部定妆"
    PLATE = "场景-化妆间-机位A空景"

    def add(self, scene, name, type_file="face-makeup.md", status=None):
        argv = ["asset", "add", "--scene", str(scene), "--name", name, "--type-file", type_file, "--spec", "头肩正面", "--shots", "S01"]
        if status:
            argv += ["--status", status]
        self.ok(*argv)

    def prompt(self, scene, asset, refs=(), text="提示词正文"):
        argv = [
            "prompt", "asset", "--scene", str(scene), "--asset", asset, "--text-file", str(self.prompt_file(text)),
            "--source", "按模板新写", "--change", "无", "--method", "GPT 内置生图，新生成",
        ]
        for ref in refs:
            argv += ["--ref", ref]
        code, data = call_json(*argv)
        self.assertEqual(code, 0, data)
        return data["data"]["提示词版本"]

    def submit(self, scene, asset, prompt_version, name="out.png"):
        code, data = call_json("asset", "submit", "--scene", str(scene), "--name", asset, "--file", str(self.make_file(name)), "--prompt", prompt_version)
        self.assertEqual(code, 0, data)
        return data["data"]["版本"]

    def table_row(self, scene, name):
        text = (scene / "资产" / "资产台账.md").read_text(encoding="utf-8")
        return next(line for line in text.splitlines() if line.startswith(f"| {name} |"))

    def test_asset_init_twice_is_rejected(self):
        scene = self.scene_with_assets()
        for directory in ("先验", "已确认", "待确认", "废弃"):
            self.assertTrue((scene / "资产" / directory).is_dir())
        self.fails(3, "asset", "init", "--scene", str(scene))

    def test_add_validation(self):
        scene = self.scene_with_assets()
        before = snapshot(self.tmp)
        self.fails(2, "asset", "add", "--scene", str(scene), "--name", "人物-艾拉", "--type-file", "face-makeup.md", "--spec", "x", "--shots", "S01")
        self.fails(2, "asset", "add", "--scene", str(scene), "--name", "角色-艾拉_脸", "--type-file", "face-makeup.md", "--spec", "x", "--shots", "S01")
        self.fails(2, "asset", "add", "--scene", str(scene), "--name", "角色-艾拉 脸", "--type-file", "face-makeup.md", "--spec", "x", "--shots", "S01")
        self.fails(2, "asset", "add", "--scene", str(scene), "--name", self.FACE, "--type-file", "nosuch.md", "--spec", "x", "--shots", "S01")
        self.fails(2, "asset", "add", "--scene", str(scene), "--name", self.FACE, "--type-file", "face-makeup.md", "--spec", "x", "--shots", "S01", "--status", "已确认")
        self.assertEqual(snapshot(self.tmp), before)
        self.add(scene, self.FACE)
        self.fails(3, "asset", "add", "--scene", str(scene), "--name", self.FACE, "--type-file", "face-makeup.md", "--spec", "x", "--shots", "S01")

    def test_prior_copies_and_keeps_source(self):
        scene = self.scene_with_assets()
        self.add(scene, self.FACE, status="待用户提供")
        source = self.make_file("定妆.PNG")
        before = source.read_bytes()
        self.ok("asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(source), "--note", "素材库 v2")
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue((scene / "资产" / "先验" / f"{self.FACE}_先验.png").is_file())
        self.assertIn("| 先验 | 先验 |", self.table_row(scene, self.FACE))
        self.fails(3, "asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(source))

    def test_full_cycle_submit_discard_confirm_replace(self):
        scene = self.scene_with_assets()
        self.add(scene, self.FACE, status="待用户提供")
        self.ok("asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(self.make_file("face.png")))
        self.add(scene, self.PLATE, type_file="camera-plate.md")

        p1 = self.prompt(scene, self.PLATE, refs=[f"{self.FACE}@先验=只为测试引用"])
        self.assertEqual(p1, "P01")
        retained = scene / "提示词" / "参考文件" / f"{self.FACE}_先验.png"
        self.assertTrue(retained.is_file())

        v1 = self.submit(scene, self.PLATE, "P01", "a.png")
        self.assertEqual(v1, "v01")
        self.assertTrue((scene / "资产" / "待确认" / f"{self.PLATE}_v01.png").is_file())
        self.assertIn("| 待确认 |", self.table_row(scene, self.PLATE))

        # 待确认的版本没处理前不能再登记新版本
        self.fails(3, "asset", "submit", "--scene", str(scene), "--name", self.PLATE, "--file", str(self.make_file("b.png")), "--prompt", "P01")
        # 待确认的版本不能作为参考输入
        before = snapshot(scene)
        self.fails(3, "prompt", "asset", "--scene", str(scene), "--asset", self.FACE, "--text-file", str(self.prompt_file()),
                   "--ref", f"{self.PLATE}@v01=空间", "--source", "x", "--change", "无", "--method", "GPT")
        self.assertEqual(snapshot(scene), before)

        self.ok("asset", "discard", "--scene", str(scene), "--name", self.PLATE, "--version", "v01", "--reason", "多了一盏灯")
        self.assertTrue((scene / "资产" / "废弃" / f"{self.PLATE}_v01.png").is_file())
        self.assertIn("| 待制作 |", self.table_row(scene, self.PLATE))
        self.fails(3, "prompt", "asset", "--scene", str(scene), "--asset", self.FACE, "--text-file", str(self.prompt_file()),
                   "--ref", f"{self.PLATE}@v01=空间", "--source", "x", "--change", "无", "--method", "GPT")

        p2 = self.prompt(scene, self.PLATE, refs=[f"{self.FACE}@先验=参考"])
        self.assertEqual(p2, "P02")
        v2 = self.submit(scene, self.PLATE, "P02", "c.png")
        self.assertEqual(v2, "v02")
        self.ok("asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v02", "--note", "用户确认")
        self.assertIn("| 已确认 | v02 |", self.table_row(scene, self.PLATE))

        archive = (scene / "提示词" / "资产" / f"{self.PLATE}.md").read_text(encoding="utf-8")
        self.assertIn("## P01 · 弃用 · 2026-11-12", archive)
        self.assertIn("## P02 · 已确认 · 2026-11-12", archive)
        self.assertIn("| v01 | 2026-11-12 | 废弃 |  | 多了一盏灯 |", archive)
        index = (scene / "提示词" / "提示词索引.md").read_text(encoding="utf-8")
        self.assertIn(f"| {self.PLATE} | 资产 | camera-plate.md | P02 | 已确认 | v02 |", index)

        # 新的确认版本取代 v02，v02 没被成片用过，移入废弃
        v3 = self.submit(scene, self.PLATE, "P02", "d.png")
        self.assertEqual(v3, "v03")
        out = self.ok("asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v03")
        self.assertIn("移入 废弃/", out)
        self.assertTrue((scene / "资产" / "废弃" / f"{self.PLATE}_v02.png").is_file())

        self.assertEqual(call("check", "--scene", str(scene))[0], 0, call("check", "--scene", str(scene))[1])

    def test_confirm_and_discard_validation(self):
        scene = self.scene_with_assets()
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        self.prompt(scene, self.PLATE)
        self.submit(scene, self.PLATE, "P01")
        before = snapshot(scene)
        self.fails(2, "asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "1")
        self.fails(3, "asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v09")
        self.fails(2, "asset", "discard", "--scene", str(scene), "--name", self.PLATE, "--version", "v01", "--reason", " ")
        self.fails(3, "asset", "submit", "--scene", str(scene), "--name", self.PLATE, "--file", str(self.make_file("x.png")), "--prompt", "P07")
        self.assertEqual(snapshot(scene), before)

    def test_submit_dry_run_changes_nothing(self):
        scene = self.scene_with_assets()
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        self.prompt(scene, self.PLATE)
        source = self.make_file("x.png")
        before = snapshot(self.tmp)
        code, data = call_json("asset", "submit", "--scene", str(scene), "--name", self.PLATE, "--file", str(source), "--prompt", "P01", "--dry-run")
        self.assertEqual(code, 0)
        self.assertTrue(any("待确认" in item for item in data["changes"]))
        self.assertEqual(snapshot(self.tmp), before)

    def test_discard_confirmed_falls_back_to_prior(self):
        scene = self.scene_with_assets()
        self.add(scene, self.FACE, status="待用户提供")
        self.ok("asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(self.make_file("face.png")))
        self.prompt(scene, self.FACE)
        self.submit(scene, self.FACE, "P01", "new-face.png")
        self.ok("asset", "confirm", "--scene", str(scene), "--name", self.FACE, "--version", "v01")
        self.assertIn("| 已确认 | v01 |", self.table_row(scene, self.FACE))
        self.ok("asset", "discard", "--scene", str(scene), "--name", self.FACE, "--version", "v01", "--reason", "用户改主意")
        self.assertIn("| 先验 | 先验 |", self.table_row(scene, self.FACE))
        self.assertEqual(call("check", "--scene", str(scene))[0], 0)

    def test_three_discards_in_a_row_warn(self):
        scene = self.scene_with_assets()
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        self.prompt(scene, self.PLATE)
        for index in range(3):
            version = self.submit(scene, self.PLATE, "P01", f"r{index}.png")
            out = self.ok("asset", "discard", "--scene", str(scene), "--name", self.PLATE, "--version", version, "--reason", "偏差")
        self.assertIn("连续 3 个版本废弃", out)

    def test_program_steps_instead_of_prompt(self):
        scene = self.scene_with_assets()
        self.add(scene, "角色-艾拉-常服-表情板", type_file="panel-board.md")
        code, data = call_json(
            "prompt", "asset", "--scene", str(scene), "--asset", "角色-艾拉-常服-表情板",
            "--program-steps", "把两个已确认的表情横向拼接", "--source", "新写", "--change", "无", "--method", "程序拼贴",
        )
        self.assertEqual(code, 0, data)
        text = (scene / "提示词" / "资产" / "角色-艾拉-常服-表情板.md").read_text(encoding="utf-8")
        self.assertIn("无，程序处理：把两个已确认的表情横向拼接", text)
        self.fails(2, "prompt", "asset", "--scene", str(scene), "--asset", "角色-艾拉-常服-表情板",
                   "--source", "新写", "--change", "无", "--method", "程序拼贴")
        self.fails(2, "prompt", "asset", "--scene", str(scene), "--asset", "角色-艾拉-常服-表情板",
                   "--text-file", str(self.prompt_file()), "--program-steps", "x", "--source", "新写", "--change", "无", "--method", "x")

    def test_prompt_with_tildes_and_headings_is_fenced_safely(self):
        scene = self.scene_with_assets()
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        tricky = "## not a heading\n~~~\n| not | a table |\n"
        self.prompt(scene, self.PLATE, text=tricky)
        self.prompt(scene, self.PLATE, text="second")
        text = (scene / "提示词" / "资产" / f"{self.PLATE}.md").read_text(encoding="utf-8")
        self.assertIn("  ~~~~text", text)
        self.assertIn("## P02 · 试用中", text)

    def test_retained_file_conflict_is_reported(self):
        scene = self.scene_with_assets()
        self.add(scene, self.FACE, status="待用户提供")
        self.ok("asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(self.make_file("face.png")))
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        self.prompt(scene, self.PLATE, refs=[f"{self.FACE}@先验=参考"])
        (scene / "提示词" / "参考文件" / f"{self.FACE}_先验.png").write_bytes(b"changed")
        err = self.fails(3, "prompt", "asset", "--scene", str(scene), "--asset", self.PLATE, "--text-file", str(self.prompt_file()),
                         "--ref", f"{self.FACE}@先验=参考", "--source", "x", "--change", "无", "--method", "x")
        self.assertIn("内容与", err)


# ---------- 视频流转 ----------


class VideoTests(AssetTests):
    def prepare(self) -> Path:
        scene = self.scene_with_assets()
        self.add(scene, self.FACE, status="待用户提供")
        self.ok("asset", "prior", "--scene", str(scene), "--name", self.FACE, "--file", str(self.make_file("face.png")))
        self.add(scene, self.PLATE, type_file="camera-plate.md")
        self.prompt(scene, self.PLATE)
        self.submit(scene, self.PLATE, "P01", "plate.png")
        self.ok("asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v01")
        return scene

    def video_prompt(self, scene, segment="段-S01-S03"):
        code, data = call_json(
            "prompt", "video", "--scene", str(scene), "--segment", segment, "--text-file", str(self.prompt_file("subject_definitions: ...")),
            "--ref", f"{self.FACE}@先验=脸部身份", "--ref", f"{self.PLATE}@v01=机位A背景",
            "--source", "按步骤 4 的模板新写", "--change", "无", "--config-diff", "无",
        )
        self.assertEqual(code, 0, data)
        return data["data"]

    def submit_video(self, scene, segment, prompt_version, seed, round_number=1):
        video = self.make_file(f"{segment}-{seed}.mp4", b"video")
        code, data = call_json("video", "submit", "--scene", str(scene), "--segment", segment, "--file", str(video),
                               "--prompt", prompt_version, "--seed", str(seed), "--round", str(round_number))
        self.assertEqual(code, 0, data)
        return data["data"]["版本"]

    def test_plan_segment(self):
        scene = self.prepare()
        code, data = call_json("video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4,4.25")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["data"]["段名"], "段-S01-S03")
        self.assertEqual(data["data"]["帧数"], 294)
        self.assertTrue((scene / "提示词" / "视频" / "段-S01-S03.md").is_file())
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 段-S01-S03 | S01、S02、S03 | 4, 4, 4.25 | 294 | 12.25 | 多参考 | 待生成 | 无 |", ledger)
        self.assertIn("### 段-S01-S03", ledger)
        self.assertLess(ledger.index("### 段-S01-S03"), ledger.index("## 流水"))

    def test_plan_validation(self):
        scene = self.prepare()
        before = snapshot(self.tmp)
        self.fails(2, "video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4")
        self.fails(2, "video", "plan", "--scene", str(scene), "--shots", "S03-S01", "--durations", "4,4,4")
        self.fails(2, "video", "plan", "--scene", str(scene), "--shots", "S01-S05", "--durations", "2,2,2,2,2")
        self.fails(2, "video", "plan", "--scene", str(scene), "--shots", "S01", "--durations", "4", "--route", "首帧")
        self.fails(3, "video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "6,6,6")
        self.assertEqual(snapshot(self.tmp), before)
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4,4")
        self.fails(3, "video", "plan", "--scene", str(scene), "--shots", "S03", "--durations", "4")

    def test_split(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4,4")
        self.fails(2, "video", "plan", "--scene", str(scene), "--shots", "S04", "--durations", "4", "--split-from", "段-S01-S03")
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S02", "--durations", "4,4", "--split-from", "段-S01-S03")
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S03", "--durations", "4", "--route", "关键帧固定", "--split-from", "段-S01-S03")
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 已拆分 |", ledger)
        self.assertIn("已拆出 段-S01-S02。已拆出 段-S03", ledger)

    def test_video_cycle_and_old_asset_kept_when_used_by_final(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4,4.25")
        data = self.video_prompt(scene)
        self.assertEqual(data["标签"], ["<Picture 1>", "<Picture 2>"])
        archive = (scene / "提示词" / "视频" / "段-S01-S03.md").read_text(encoding="utf-8")
        self.assertIn("| `<Picture 1>` |", archive)
        self.assertTrue((scene / "提示词" / "参考文件" / f"{self.PLATE}_v01.png").is_file())

        v1 = self.submit_video(scene, "段-S01-S03", "P01", 11)
        v2 = self.submit_video(scene, "段-S01-S03", "P01", 22)
        self.assertEqual((v1, v2), ("v01", "v02"))
        self.assertTrue((scene / "待审片" / "段-S01-S03_v01.mp4").is_file())

        self.fails(2, "video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "废片")
        self.fails(2, "video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "成片", "--reason", "x")
        self.fails(2, "video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "可以")
        self.ok("video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "废片", "--reason", "H2 偏真人", "--hard", "H2 不通过")
        self.ok("video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v02", "--verdict", "成片", "--hard", "全部通过", "--score", "86")
        self.assertTrue((scene / "废片" / "段-S01-S03_v01.mp4").is_file())
        self.assertTrue((scene / "成片" / "段-S01-S03_v02.mp4").is_file())
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 段-S01-S03 | S01、S02、S03 | 4, 4, 4.25 | 294 | 12.25 | 多参考 | 成片 | v02 |", ledger)
        self.assertIn("| v02 | 1 | P01 | 22 | 成片 | 全部通过 | 86 | 成片 |", ledger)
        archive = (scene / "提示词" / "视频" / "段-S01-S03.md").read_text(encoding="utf-8")
        self.assertIn("## P01 · 已确认", archive)

        # 新成片取代旧成片
        v3 = self.submit_video(scene, "段-S01-S03", "P01", 33, 2)
        self.ok("video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", v3, "--verdict", "成片")
        self.assertTrue((scene / "废片" / "段-S01-S03_v02.mp4").is_file())
        self.assertTrue((scene / "成片" / "段-S01-S03_v03.mp4").is_file())

        # 空景 v01 被成片用过：确认新版本后旧版本留在已确认，标为旧版
        self.prompt(scene, self.PLATE)
        self.submit(scene, self.PLATE, "P02", "plate2.png")
        out = self.ok("asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v02")
        self.assertIn("旧版", out)
        self.assertTrue((scene / "资产" / "已确认" / f"{self.PLATE}_v01.png").is_file())

        code, out, err = call("check", "--scene", str(scene))
        self.assertEqual(code, 0, out + err)

    def test_derived_version_from_split(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S03", "--durations", "4,4,4.25")
        self.video_prompt(scene)
        self.submit_video(scene, "段-S01-S03", "P01", 7)
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S02", "--durations", "4,4", "--split-from", "段-S01-S03")
        piece = self.make_file("piece.mp4", b"piece")

        before = snapshot(scene)
        base = ["video", "submit", "--scene", str(scene), "--segment", "段-S01-S02", "--file", str(piece), "--round", "1"]
        self.fails(2, *base, "--prompt", "P01", "--seed", "1", "--derived-from", "段-S01-S03@v01", "--keep-frames", "0-191")
        self.fails(2, *base)
        self.fails(2, *base, "--prompt", "P01")
        self.fails(2, *base, "--derived-from", "段-S01-S03@v01")
        self.fails(2, *base, "--derived-from", "段-S01-S03v01", "--keep-frames", "0-191")
        self.fails(2, *base, "--derived-from", "段-S01-S03@v01", "--keep-frames", "191-0")
        self.fails(3, *base, "--derived-from", "段-S01-S03@v09", "--keep-frames", "0-191")
        self.assertEqual(snapshot(scene), before)

        code, data = call_json(*base, "--derived-from", "段-S01-S03@v01", "--keep-frames", "0-191")
        self.assertEqual(code, 0, data)
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| v01 | 1 | 裁切自 段-S01-S03@v01，第 0-191 帧 | 7 | 待审片 |", ledger)

        self.ok("video", "review", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01", "--verdict", "成片")
        self.fails(3, "video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "成片")
        self.ok("video", "review", "--scene", str(scene), "--segment", "段-S01-S03", "--version", "v01", "--verdict", "废片", "--reason", "S03 表情不到位，S01-S02 已裁出")
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 段-S01-S03 | S01、S02、S03 | 4, 4, 4.25 | 294 | 12.25 | 多参考 | 已拆分 |", ledger)
        self.fails(3, "video", "submit", "--scene", str(scene), "--segment", "段-S01-S02", "--file", str(piece), "--round", "2",
                   "--derived-from", "段-S01-S03@v01", "--keep-frames", "0-191")
        code, out, err = call("check", "--scene", str(scene))
        self.assertEqual(code, 0, out + err)

    def test_change_route(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S04", "--durations", "5")
        before = snapshot(scene)
        self.fails(2, "video", "route", "--scene", str(scene), "--segment", "段-S04", "--route", "首帧", "--reason", "x")
        self.fails(2, "video", "route", "--scene", str(scene), "--segment", "段-S04", "--route", "关键帧固定", "--reason", " ")
        self.fails(3, "video", "route", "--scene", str(scene), "--segment", "段-S09", "--route", "关键帧固定", "--reason", "x")
        self.assertEqual(snapshot(scene), before)
        self.ok("video", "route", "--scene", str(scene), "--segment", "段-S04", "--route", "关键帧固定", "--reason", "三轮 H4 不通过")
        ledger = (scene / "进度台账.md").read_text(encoding="utf-8")
        self.assertIn("| 段-S04 | S04 | 5 | 124 | 5.17 | 关键帧固定 | 转兜底 |", ledger)
        archive = (scene / "提示词" / "视频" / "段-S04.md").read_text(encoding="utf-8")
        self.assertIn("- 路线：关键帧固定", archive)
        out = self.ok("video", "route", "--scene", str(scene), "--segment", "段-S04", "--route", "关键帧固定", "--reason", "x")
        self.assertIn("无变化", out)
        self.assertEqual(call("check", "--scene", str(scene))[0], 0)

    def test_video_prompt_requires_current_version(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01", "--durations", "5")
        self.prompt(scene, self.PLATE)
        self.submit(scene, self.PLATE, "P02", "p2.png")
        self.ok("asset", "confirm", "--scene", str(scene), "--name", self.PLATE, "--version", "v02")
        err = self.fails(3, "prompt", "video", "--scene", str(scene), "--segment", "段-S01", "--text-file", str(self.prompt_file()),
                         "--ref", f"{self.PLATE}@v01=背景", "--source", "x", "--change", "无", "--config-diff", "无")
        self.assertIn("废弃", err)

    def test_check_detects_tampering(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01", "--durations", "5")
        self.video_prompt(scene, "段-S01")
        self.submit_video(scene, "段-S01", "P01", 1)
        self.assertEqual(call("check", "--scene", str(scene))[0], 0)
        (scene / "待审片" / "段-S01_v01.mp4").rename(scene / "成片" / "段-S01_v01.mp4")
        (scene / "资产" / "已确认" / f"{self.PLATE}_v01.png").rename(scene / "资产" / "待确认" / f"{self.PLATE}_v01.png")
        code, data = call_json("check", "--scene", str(scene))
        self.assertEqual(code, 3)
        messages = " ".join(item["问题"] for item in data["data"]["问题"])
        self.assertIn("实际在 成片/", messages)
        self.assertIn("已确认/ 里没有当前版本", messages)

    def test_check_limit_reports_hidden_count(self):
        scene = self.prepare()
        for index in range(5):
            (scene / "资产" / "废弃" / f"乱放{index}.png").write_bytes(b"x")
        code, data = call_json("check", "--scene", str(scene), "--limit", "2")
        self.assertEqual(code, 3)
        self.assertEqual(data["data"]["返回数"], 2)
        self.assertGreaterEqual(data["data"]["总数"], 5)


@unittest.skipUnless(shutil.which("ffmpeg"), "需要 ffmpeg")
class FrameExtractTests(VideoTests):
    def test_extract(self):
        scene = self.prepare()
        self.ok("video", "plan", "--scene", str(scene), "--shots", "S01-S02", "--durations", "2.5,2.5")
        self.video_prompt(scene, "段-S01-S02")
        clip = self.tmp / "clip.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x36:rate=24", "-frames:v", "124", "-pix_fmt", "yuv420p", str(clip)],
            check=True,
        )
        code, data = call_json("video", "submit", "--scene", str(scene), "--segment", "段-S01-S02", "--file", str(clip), "--prompt", "P01", "--seed", "1", "--round", "1")
        self.assertEqual(code, 0, data)

        before = snapshot(scene)
        code, data = call_json("frames", "extract", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01", "--peak", "S02=100", "--dry-run")
        self.assertEqual(code, 0, data)
        self.assertIn("S02-峰值-f100.png", data["data"]["计划导出"])
        self.assertEqual(snapshot(scene), before)

        self.fails(2, "frames", "extract", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01", "--peak", "S02=10")
        self.fails(2, "frames", "extract", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01", "--peak", "S05=10")

        code, data = call_json("frames", "extract", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01", "--peak", "S02=100")
        self.assertEqual(code, 0, data)
        out_dir = scene / "抽帧" / "段-S01-S02_v01"
        self.assertTrue((out_dir / "S01-切入-f003.png").is_file())
        self.assertTrue((out_dir / "S02-切出-f120.png").is_file())
        self.assertTrue((out_dir / "S02-峰值-f100.png").is_file())
        self.assertEqual(data["data"]["missing"], [])

        code, data = call_json("frames", "extract", "--scene", str(scene), "--segment", "段-S01-S02", "--version", "v01")
        self.assertEqual(data["data"]["written"], [])
        self.assertGreater(len(data["data"]["skipped"]), 0)


class ScriptEntryTests(unittest.TestCase):
    def test_runs_from_any_working_directory(self):
        script = Path(__file__).resolve().parents[1] / "scene.py"
        with tempfile.TemporaryDirectory() as other:
            completed = subprocess.run(
                [sys.executable, str(script), "calc", "length", "--durations", "4,4"],
                cwd=other, capture_output=True, text=True, encoding="utf-8",
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("length = 192", completed.stdout)


if __name__ == "__main__":
    unittest.main()
