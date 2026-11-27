"""media.py 的测试。在临时目录里用程序生成的图片、视频和音频验证，断言到像素和帧数。"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mediakit import cli  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def call(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def call_json(*argv):
    code, out, _ = call(*argv, "--json")
    return code, json.loads(out)


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def pixels(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGBA"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mediakit-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def image(self, name, w, h, seed=0, mode="RGB"):
        rng = np.random.default_rng(seed)
        channels = 4 if mode == "RGBA" else 3
        data = rng.integers(0, 256, size=(h, w, channels), dtype=np.uint8)
        path = self.tmp / name
        Image.fromarray(data, mode).save(path)
        return path

    def ok(self, *argv):
        code, out, err = call(*argv)
        self.assertEqual(code, 0, f"{argv}\n{out}\n{err}")
        return out

    def fails(self, expected, *argv):
        code, out, err = call(*argv)
        self.assertEqual(code, expected, f"{argv}\n{out}\n{err}")
        return err


class ControlTests(Base):
    def test_version_and_help(self):
        self.assertIn("0.3.0", self.ok("--version"))
        for argv in (
            ["--help"], ["image", "--help"], ["image", "crop", "--help"], ["image", "inspect", "--help"],
            ["image", "check-seq", "--help"], ["image", "chroma-key", "--help"], ["image", "split-sprites", "--help"],
            ["video", "trim", "--help"], ["video", "review-clip", "--help"], ["video", "frames", "--help"],
            ["video", "audit", "--help"], ["video", "mux", "--help"], ["video", "diff", "--help"], ["video", "deliver", "--help"],
            ["audio", "cut", "--help"], ["audio", "analyze", "--help"], ["audio", "trim-silence", "--help"],
            ["audio", "diff", "--help"], ["audio", "envelope", "--help"],
        ):
            self.assertIn("usage", self.ok(*argv).lower())

    def test_catalog_lists_all_commands(self):
        code, data = call_json("--catalog")
        self.assertEqual(code, 0, data)
        names = {item["命令"] for item in data["data"]["命令"]}
        for expected in (
            "image inspect", "image check-seq", "image chroma-key", "image split-sprites",
            "video review-clip", "video frames", "video audit", "video mux", "video diff", "video deliver",
            "audio analyze", "audio trim-silence", "audio diff", "audio envelope",
        ):
            self.assertIn(expected, names)
        self.fails(2, "--catalog", "--help")
        self.fails(2, "--version", "--catalog")

    def test_help_mixed_with_params_is_rejected(self):
        before = snapshot(self.tmp)
        self.assertEqual(call("image", "crop", "--input", "x.png", "--help")[0], 2)
        self.assertEqual(call("image", "crop", "--bogus", "--help")[0], 2)
        self.assertEqual(call("image", "crop", "--json", "--help")[0], 2)
        self.assertEqual(call("--version", "--help")[0], 2)
        self.assertEqual(call("video", "review-clip", "--burn-tc", "--help")[0], 2)
        self.assertEqual(snapshot(self.tmp), before)

    def test_usage_errors(self):
        src = self.image("a.png", 20, 10)
        out = str(self.tmp / "o.png")
        self.fails(2, "image", "crop", "--input", str(src), "--output", out, "--box", "0,0,1,1", "--box", "0,0,2,2")
        self.fails(2, "image", "crop", "--input", str(src), "--output", out, "--bo", "0,0,1,1")
        self.fails(2, "image", "crop", "--input", str(src), "--output", out, "extra", "--box", "0,0,1,1")
        self.fails(2, "image", "crop", "--input", str(src), "--output", out)
        self.fails(2, "image", "crop", "--input", str(src), "--output", out, "--box", "0,0,1,1", "--ratio", "1:1")
        self.fails(2, "image")
        self.fails(2)

    def test_read_only_commands_reject_dry_run(self):
        self.assertEqual(call("video", "info", "--input", "x.mp4", "--dry-run")[0], 2)
        self.assertEqual(call("video", "diff", "--a", "a.mp4", "--b", "b.mp4", "--dry-run")[0], 2)
        self.assertEqual(call("audio", "info", "--input", "x.wav", "--dry-run")[0], 2)
        self.assertEqual(call("audio", "analyze", "--input", "x.wav", "--dry-run")[0], 2)
        self.assertEqual(call("audio", "diff", "--a", "a.wav", "--b", "b.wav", "--dry-run")[0], 2)
        self.assertEqual(call("image", "inspect", "--input", "x.png", "--dry-run")[0], 2)
        self.assertEqual(call("image", "check-seq", "--in-dir", str(self.tmp), "--dry-run")[0], 2)

    def test_no_delete_command_and_no_unrestricted_delete_call(self):
        words = {word for path, *_ in cli.COMMANDS for word in path}
        for banned in ("delete", "remove", "rm", "del", "clean", "purge"):
            self.assertNotIn(banned, words)
        source_dir = Path(cli.__file__).resolve().parent
        for path in source_dir.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for call_name in ("rmtree(", "os.remove(", "rmdir("):
                self.assertNotIn(call_name, text, path.name)
            # 唯一允许的删除是 outputs.py 里清理本次调用自己创建的临时文件
            if path.name != "outputs.py":
                self.assertNotIn("unlink(", text, path.name)


class ImageTests(Base):
    def test_crop_box_is_pixel_exact(self):
        src = self.image("a.png", 64, 48, seed=1)
        out = self.tmp / "c.png"
        self.ok("image", "crop", "--input", str(src), "--output", str(out), "--box", "10,5,20,30")
        self.assertTrue(np.array_equal(pixels(out), pixels(src)[5:35, 10:30]))

    def test_crop_grid_and_ratio(self):
        src = self.image("a.png", 100, 50, seed=2)
        out = self.tmp / "g.png"
        code, data = call_json("image", "crop", "--input", str(src), "--output", str(out), "--grid", "1,2", "--cell", "1,2", "--gap", "10")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["data"]["裁切范围"], "55,0,45,50")
        self.assertTrue(np.array_equal(pixels(out), pixels(src)[0:50, 55:100]))
        out2 = self.tmp / "r.png"
        code, data = call_json("image", "crop", "--input", str(src), "--output", str(out2), "--ratio", "1:1")
        self.assertEqual(data["data"]["裁切范围"], "25,0,50,50")

    def test_crop_validation_has_no_side_effects(self):
        src = self.image("a.png", 20, 10)
        before = snapshot(self.tmp)
        self.fails(3, "image", "crop", "--input", str(src), "--output", str(self.tmp / "o.png"), "--box", "15,0,10,5")
        self.fails(2, "image", "crop", "--input", str(src), "--output", str(self.tmp / "o.png"), "--grid", "2,2", "--cell", "3,1")
        self.fails(2, "image", "crop", "--input", str(src), "--output", str(self.tmp / "o.png"), "--box", "0,0,5,5", "--gap", "2")
        self.fails(2, "image", "crop", "--input", str(src), "--output", str(self.tmp / "o.txt"), "--box", "0,0,5,5")
        self.fails(3, "image", "crop", "--input", str(self.tmp / "none.png"), "--output", str(self.tmp / "o.png"), "--box", "0,0,5,5")
        self.fails(3, "image", "crop", "--input", str(src), "--output", str(src), "--box", "0,0,5,5")
        self.assertEqual(snapshot(self.tmp), before)

    def test_dry_run_writes_nothing(self):
        src = self.image("a.png", 20, 10)
        before = snapshot(self.tmp)
        out = self.ok("image", "crop", "--input", str(src), "--output", str(self.tmp / "o.png"), "--box", "0,0,5,5", "--dry-run")
        self.assertIn("预演", out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_split_and_grid_round_trip(self):
        cells = [self.image(f"c{i}.png", 30, 20, seed=i) for i in range(4)]
        board = self.tmp / "board.png"
        self.ok("image", "grid", "--input", str(cells[0]), "--input", str(cells[1]), "--input", str(cells[2]),
                "--input", str(cells[3]), "--output", str(board), "--cols", "2", "--gap", "8")
        self.assertEqual(Image.open(board).size, (68, 48))
        outdir = self.tmp / "parts"
        outdir.mkdir()
        self.ok("image", "split", "--input", str(board), "--out-dir", str(outdir), "--prefix", "p", "--grid", "2,2", "--gap", "8")
        for index, (r, c) in enumerate([(1, 1), (1, 2), (2, 1), (2, 2)]):
            part = pixels(outdir / f"p-r{r}c{c}.png")
            self.assertTrue(np.array_equal(part[..., :3], pixels(cells[index])[..., :3]))
        self.fails(3, "image", "split", "--input", str(board), "--out-dir", str(outdir), "--prefix", "p", "--grid", "2,2", "--gap", "8")

    def test_grid_scales_different_sizes_and_reports(self):
        a = self.image("a.png", 40, 40)
        b = self.image("b.png", 80, 40)
        code, data = call_json("image", "grid", "--input", str(a), "--input", str(b), "--output", str(self.tmp / "g.png"), "--cols", "2")
        self.assertEqual(code, 0)
        self.assertEqual(data["data"]["缩放过的图"], [2])
        self.fails(2, "image", "grid", "--input", str(a), "--output", str(self.tmp / "h.png"), "--cols", "2")
        self.fails(2, "image", "grid", "--input", str(a), "--input", str(b), "--output", str(self.tmp / "h.png"), "--cols", "2", "--bg", "grey")

    def test_side(self):
        a = self.image("a.png", 40, 80)
        b = self.image("b.png", 30, 30)
        out = self.tmp / "s.png"
        self.ok("image", "side", "--input", str(a), "--input", str(b), "--output", str(out), "--height", "60", "--gap", "4")
        self.assertEqual(Image.open(out).size, (30 + 60 + 4 * 3, 60 + 8))
        self.fails(2, "image", "side", "--input", str(a), "--input", str(b), "--output", str(self.tmp / "t.png"), "--label", "only-one")

    def test_side_with_ascii_labels(self):
        a = self.image("a.png", 40, 80)
        b = self.image("b.png", 30, 30)
        self.ok("image", "side", "--input", str(a), "--input", str(b), "--output", str(self.tmp / "s.png"),
                "--label", "ref", "--label", "frame")

    def test_side_label_color_follows_background(self):
        a = self.image("a.png", 40, 80)
        b = self.image("b.png", 30, 30)
        for bg, ink in (("#FFFFFF", 0), ("#202020", 255)):
            out = self.tmp / f"s{bg[1:]}.png"
            self.ok("image", "side", "--input", str(a), "--input", str(b), "--output", str(out), "--height", "200",
                    "--bg", bg, "--label", "ABC", "--label", "XYZ")
            band = pixels(out)[:20, :, :3]  # 标签所在的顶部条带
            self.assertTrue((band == ink).all(axis=-1).any(), f"底色 {bg} 上应有颜色为 {ink} 的标签文字")

    def test_split_leaves_nothing_when_a_cell_fails(self):
        src = self.tmp / "cmyk.jpg"
        Image.new("CMYK", (20, 20), (0, 50, 100, 0)).save(src)
        outdir = self.tmp / "parts"
        outdir.mkdir()
        self.fails(3, "image", "split", "--input", str(src), "--out-dir", str(outdir), "--prefix", "p", "--grid", "2,2")
        self.assertEqual(list(outdir.iterdir()), [])

    def test_diff_metrics_region_and_heatmap(self):
        a = self.image("a.png", 50, 40, seed=3)
        data = np.asarray(Image.open(a)).copy()
        data[10:20, 10:20] = 0
        b = self.tmp / "b.png"
        Image.fromarray(data).save(b)
        code, result = call_json("image", "diff", "--a", str(a), "--b", str(b), "--region", "10,10,10,10", "--heatmap", str(self.tmp / "h.png"))
        self.assertEqual(code, 0, result)
        self.assertTrue(result["data"]["区域外一致"])
        self.assertGreater(result["data"]["区域内"]["超出容差的像素数"], 0)
        self.assertTrue((self.tmp / "h.png").is_file())
        code, result = call_json("image", "diff", "--a", str(a), "--b", str(b), "--region", "0,0,5,5")
        self.assertFalse(result["data"]["区域外一致"])
        code, result = call_json("image", "diff", "--a", str(a), "--b", str(a))
        self.assertEqual(result["data"]["全图"]["PSNR"], "无穷大（完全相同）")
        c = self.image("c.png", 10, 10)
        self.fails(3, "image", "diff", "--a", str(a), "--b", str(c))
        self.fails(2, "image", "diff", "--a", str(a), "--b", str(b), "--tolerance", "300")

    def test_replace_is_exact_and_verified(self):
        base = self.image("base.png", 60, 40, seed=4)
        src = self.image("src.png", 60, 40, seed=5)
        out = self.tmp / "r.png"
        code, data = call_json("image", "replace", "--base", str(base), "--source", str(src), "--output", str(out), "--box", "10,10,20,15", "--from", "0,0")
        self.assertEqual(code, 0, data)
        result, b, s = pixels(out), pixels(base), pixels(src)
        self.assertTrue(np.array_equal(result[10:25, 10:30], s[0:15, 0:20]))
        mask = np.ones(result.shape[:2], bool)
        mask[10:25, 10:30] = False
        self.assertTrue(np.array_equal(result[mask], b[mask]))
        self.fails(2, "image", "replace", "--base", str(base), "--source", str(src), "--output", str(self.tmp / "r.jpg"), "--box", "0,0,5,5")
        self.fails(3, "image", "replace", "--base", str(base), "--source", str(src), "--output", str(self.tmp / "r2.png"), "--box", "0,0,5,5", "--from", "58,0")

    def test_composite_alpha_mask_and_opacity(self):
        base = self.tmp / "base.png"
        Image.new("RGB", (40, 30), (0, 0, 0)).save(base)
        overlay = self.tmp / "ov.png"
        ov = np.zeros((10, 10, 4), np.uint8)
        ov[..., 0] = 200
        ov[..., 3] = 255
        ov[:, 5:, 3] = 0  # 右半边完全透明
        Image.fromarray(ov, "RGBA").save(overlay)
        out = self.tmp / "o.png"
        code, data = call_json("image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(out), "--at", "5,5", "--opacity", "0.5")
        self.assertEqual(code, 0, data)
        result = pixels(out)
        self.assertEqual(int(result[6, 6, 0]), 100)   # 不透明部分按 0.5 混合
        self.assertEqual(int(result[6, 12, 0]), 0)    # 透明部分保留底图
        self.assertEqual(int(result[0, 0, 0]), 0)
        mask = self.tmp / "m.png"
        Image.new("L", (10, 10), 0).save(mask)
        out2 = self.tmp / "o2.png"
        self.ok("image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(out2), "--at", "5,5", "--mask", str(mask))
        self.assertTrue(np.array_equal(pixels(out2), pixels(base)))
        self.fails(3, "image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(self.tmp / "o3.png"), "--at", "35,5")
        self.fails(2, "image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(self.tmp / "o3.png"), "--at", "5,5", "--opacity", "0")
        bad_mask = self.tmp / "bm.png"
        Image.new("L", (5, 5), 255).save(bad_mask)
        self.fails(3, "image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(self.tmp / "o3.png"), "--at", "5,5", "--mask", str(bad_mask))

    def test_negative_spacing_is_rejected(self):
        src = self.image("a.png", 40, 40)
        before = snapshot(self.tmp)
        self.fails(2, "image", "crop", "--input", str(src), "--output", str(self.tmp / "c.png"), "--grid", "2,2", "--cell", "1,1", "--margin", "-4")
        self.fails(2, "image", "split", "--input", str(src), "--out-dir", str(self.tmp), "--prefix", "p", "--grid", "2,2", "--gap", "-2")
        self.fails(2, "image", "grid", "--input", str(src), "--input", str(src), "--output", str(self.tmp / "g.png"), "--cols", "2", "--gap", "-1")
        self.fails(2, "image", "side", "--input", str(src), "--input", str(src), "--output", str(self.tmp / "s.png"), "--gap", "-1")
        self.assertEqual(snapshot(self.tmp), before)

    def test_composite_over_semi_transparent_base(self):
        base = self.tmp / "base.png"
        Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(base)  # 完全透明的底图
        overlay = self.tmp / "ov.png"
        Image.new("RGBA", (10, 10), (200, 100, 50, 255)).save(overlay)
        out = self.tmp / "o.png"
        self.ok("image", "composite", "--base", str(base), "--overlay", str(overlay), "--output", str(out), "--at", "0,0", "--opacity", "0.5")
        result = pixels(out)
        # 透明底上盖半透明图：颜色是叠加图原色，不被底图的黑色拉暗，透明度为一半
        self.assertEqual(tuple(int(v) for v in result[5, 5]), (200, 100, 50, 128))
        self.assertEqual(tuple(int(v) for v in result[15, 15]), (0, 0, 0, 0))

    def test_palette_base_keeps_colors(self):
        base = self.tmp / "pal.png"
        Image.fromarray(np.full((20, 20, 3), (10, 200, 30), np.uint8), "RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=4).save(base)
        src = self.tmp / "src.png"
        Image.new("RGB", (20, 20), (250, 5, 5)).save(src)
        out = self.tmp / "r.png"
        code, data = call_json("image", "replace", "--base", str(base), "--source", str(src), "--output", str(out), "--box", "0,0,5,5")
        self.assertEqual(code, 0, data)
        result = pixels(out)
        self.assertEqual(tuple(int(v) for v in result[2, 2][:3]), (250, 5, 5))
        self.assertEqual(tuple(int(v) for v in result[10, 10][:3]), tuple(int(v) for v in pixels(base)[10, 10][:3]))

    def test_unsavable_mode_reports_error_instead_of_crashing(self):
        src = self.tmp / "cmyk.jpg"
        Image.new("CMYK", (20, 20), (0, 50, 100, 0)).save(src)
        err = self.fails(3, "image", "crop", "--input", str(src), "--output", str(self.tmp / "c.png"), "--box", "0,0,10,10")
        self.assertIn("无法保存", err)
        self.assertFalse((self.tmp / "c.png").exists())

    def test_fit_modes(self):
        src = self.image("a.png", 100, 50)
        for mode in ("contain", "cover", "stretch"):
            out = self.tmp / f"{mode}.png"
            code, data = call_json("image", "fit", "--input", str(src), "--output", str(out), "--size", "64x64", "--mode", mode)
            self.assertEqual(code, 0, data)
            self.assertEqual(Image.open(out).size, (64, 64))
        code, data = call_json("image", "fit", "--input", str(src), "--output", str(self.tmp / "x.png"), "--size", "50x50", "--mode", "stretch")
        self.assertTrue(any("32" in note for note in data["data"]["说明"]))
        self.fails(2, "image", "fit", "--input", str(src), "--output", str(self.tmp / "y.png"), "--size", "64x64", "--mode", "zoom")
        self.fails(2, "image", "fit", "--input", str(src), "--output", str(self.tmp / "y.png"), "--size", "64*64")

    def test_inspect_alpha_and_solid_background_bbox(self):
        # 透明底图：主体在 (10, 8, 24, 16)
        arr = np.zeros((40, 64, 4), dtype=np.uint8)
        arr[8:24, 10:34] = (30, 144, 255, 255)
        p_alpha = self.tmp / "logo.png"
        Image.fromarray(arr, "RGBA").save(p_alpha)
        code, data = call_json("image", "inspect", "--input", str(p_alpha))
        self.assertEqual(code, 0, data)
        self.assertTrue(data["data"]["含透明通道"])
        self.assertEqual(data["data"]["主体范围"], "10,8,24,16")
        self.assertEqual(data["data"]["四周留白"], {"上": 8, "右": 30, "下": 16, "左": 10})
        self.assertEqual(data["data"]["主色"][0]["hex"], "#1E90FF")

        # 纯白底图：四角白底，中间红色色块
        solid = np.full((64, 64, 3), 255, dtype=np.uint8)
        solid[12:44, 16:48] = (220, 20, 40)
        p_solid = self.tmp / "card.png"
        Image.fromarray(solid, "RGB").save(p_solid)
        code, data = call_json("image", "inspect", "--input", str(p_solid))
        self.assertEqual(code, 0, data)
        self.assertTrue(data["data"]["是否32倍数"])
        self.assertEqual(data["data"]["主体范围"], "16,12,32,32")
        self.fails(2, "image", "inspect", "--input", str(p_solid), "--top-colors", "0")

    def test_check_seq_integrity_missing_truncated_size_and_black(self):
        seq = self.tmp / "seq"
        seq.mkdir()
        for i in range(1, 6):
            color = (0, 0, 0) if i == 4 else (40 * i, 80, 120)
            Image.new("RGB", (64, 36), color).save(seq / f"frame_{i:04d}.png")
        code, data = call_json("image", "check-seq", "--in-dir", str(seq), "--expected-count", "5", "--start-index", "1", "--check-black")
        self.assertEqual(code, 0, data)
        self.assertTrue(data["data"]["完整通过"])
        self.assertEqual(data["data"]["序列模板"], "frame_%04d.png")
        self.assertEqual(data["data"]["分辨率"], "64x36")
        self.assertEqual(data["data"]["疑似黑帧数"], 1)
        self.assertEqual(data["data"]["疑似黑帧"][0]["编号"], 4)

        # 构造缺帧（跳 2）+ 截断 PNG（去掉 IEND 尾字节）+ 分辨率不一
        bad_seq = self.tmp / "bad_seq"
        bad_seq.mkdir()
        Image.new("RGB", (64, 36), (100, 100, 100)).save(bad_seq / "f0001.png")
        # 帧 2 缺失；帧 3 截断 PNG 尾部
        p3 = bad_seq / "f0003.png"
        Image.new("RGB", (64, 36), (120, 120, 120)).save(p3)
        p3.write_bytes(p3.read_bytes()[:-10])
        # 帧 4 分辨率不同
        Image.new("RGB", (32, 36), (150, 150, 150)).save(bad_seq / "f0004.png")
        code_b, data_b = call_json("image", "check-seq", "--in-dir", str(bad_seq), "--start-index", "1", "--expected-count", "4")
        self.assertEqual(code_b, 0, data_b)
        self.assertFalse(data_b["data"]["完整通过"])
        self.assertEqual(data_b["data"]["缺失区间"], ["2"])
        self.assertEqual(data_b["data"]["损坏帧数"], 1)
        self.assertIn("IEND", data_b["data"]["损坏帧"][0]["原因"])
        self.assertEqual(data_b["data"]["尺寸不一致帧数"], 1)
        # 异常大跨度编号（如混入日期命名）必须 O(1) 内存毫秒级完成且准确统计缺帧数
        gap_seq = self.tmp / "gap_seq"
        gap_seq.mkdir()
        Image.new("RGB", (64, 36), (100, 100, 100)).save(gap_seq / "img_0001.png")
        Image.new("RGB", (64, 36), (100, 100, 100)).save(gap_seq / "img_20261127.png")
        code_g, data_g = call_json("image", "check-seq", "--in-dir", str(gap_seq))
        self.assertEqual(code_g, 0, data_g)
        self.assertFalse(data_g["data"]["完整通过"])
        self.assertEqual(data_g["data"]["缺失帧数"], 20261125)
        self.assertEqual(data_g["data"]["缺失区间"], ["2-20261126"])
        self.fails(2, "image", "check-seq", "--in-dir", str(seq), "--expected-count", "0")

    def test_chroma_key_and_split_sprites_pipeline(self):
        # 构造绿底 3 精灵拼版（其中左上精灵内部含一块封闭绿色衣领，验证漫水抠像不误伤内部绿）
        canvas = np.zeros((140, 200, 3), dtype=np.uint8)
        canvas[:, :] = (0, 240, 0)  # 纯绿背景
        # 第 1 行左：红框包绿心（测试边界漫水保内部）
        canvas[12:58, 12:68] = (210, 40, 40)
        canvas[26:44, 28:52] = (20, 150, 30)  # 内部绿，不与外缘相连且 k=120 < 190
        # 第 1 行右：蓝色方块
        canvas[15:55, 120:176] = (30, 80, 220)
        # 第 2 行中：黄色方块
        canvas[82:126, 70:130] = (230, 190, 30)
        raw_path = self.tmp / "green_sheet.png"
        Image.fromarray(canvas, "RGB").save(raw_path)

        # dry-run 零写入
        before = snapshot(self.tmp)
        self.ok("image", "chroma-key", "--input", str(raw_path), "--output", str(self.tmp / "keyed.png"), "--key", "green", "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)

        keyed = self.tmp / "keyed.png"
        code, data = call_json("image", "chroma-key", "--input", str(raw_path), "--output", str(keyed), "--key", "green")
        self.assertEqual(code, 0, data)
        rgba = pixels(keyed)
        self.assertEqual(int(rgba[0, 0, 3]), 0)       # 绿底已透明
        self.assertEqual(int(rgba[35, 40, 3]), 255)   # 内部绿衣领仍完全不透明
        self.assertEqual(int(rgba[35, 145, 3]), 255)  # 蓝块不透明

        # 验证 --keep-interior 保护封闭高纯度亮绿（k=230 > 190），不加时则穿透封闭绿幕孔洞
        canvas_hole = canvas.copy()
        canvas_hole[26:44, 28:52] = (0, 235, 0)  # 高纯度封闭绿孔
        hole_path = self.tmp / "green_hole.png"
        Image.fromarray(canvas_hole, "RGB").save(hole_path)
        hole_punch = self.tmp / "hole_punch.png"
        hole_keep = self.tmp / "hole_keep.png"
        self.ok("image", "chroma-key", "--input", str(hole_path), "--output", str(hole_punch), "--key", "green")
        self.ok("image", "chroma-key", "--input", str(hole_path), "--output", str(hole_keep), "--key", "green", "--keep-interior")
        self.assertEqual(int(pixels(hole_punch)[35, 40, 3]), 0)
        self.assertEqual(int(pixels(hole_keep)[35, 40, 3]), 255)

        # 同步测自定义纯色抠像 + --trim-pad 紧致裁边 + 半透明边缘去白边反混
        white_card = np.full((80, 80, 3), 255, dtype=np.uint8)
        white_card[20:50, 25:55] = (40, 60, 180)
        white_card[19, 25:55] = (230, 230, 230)  # 半透明浅灰抗锯齿过渡边（dist=25 在 18..48 内）
        wc_path = self.tmp / "white.png"
        Image.fromarray(white_card, "RGB").save(wc_path)
        wc_out = self.tmp / "white_keyed.png"
        code_w, data_w = call_json("image", "chroma-key", "--input", str(wc_path), "--output", str(wc_out), "--key", "#FFFFFF", "--trim-pad", "4")
        self.assertEqual(code_w, 0, data_w)
        self.assertEqual(Image.open(wc_out).size, (38, 39))  # 30x31 + 4*2

        # 拆出 3 个精灵（按行主序：左上、右上、下中）；--prefix 与 --names 必须二选一
        sp_dir = self.tmp / "sprites"
        sp_dir.mkdir()
        self.ok("image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir), "--prefix", "item", "--dry-run")
        self.assertEqual(list(sp_dir.iterdir()), [])
        self.fails(2, "image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir), "--prefix", "item", "--names", "a,b,c")
        self.fails(2, "image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir))
        # 名称数量不匹配必须报错且零写入
        self.fails(3, "image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir), "--names", "only1,only2")
        self.assertEqual(list(sp_dir.iterdir()), [])
        code_s, data_s = call_json(
            "image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir),
            "--names", "redbox,bluebox,yellowbox", "--pad", "4",
        )
        self.assertEqual(code_s, 0, data_s)
        self.assertEqual(data_s["data"]["拆出数量"], 3)
        for nm in ("redbox.png", "bluebox.png", "yellowbox.png"):
            self.assertTrue((sp_dir / nm).is_file())
        # --prefix 序号命名模式单独校验
        sp_dir2 = self.tmp / "sprites2"
        sp_dir2.mkdir()
        code_p, _ = call_json("image", "split-sprites", "--input", str(keyed), "--out-dir", str(sp_dir2), "--prefix", "sp")
        self.assertEqual(code_p, 0)
        self.assertTrue((sp_dir2 / "sp-01.png").is_file() and (sp_dir2 / "sp-03.png").is_file())
        # 非透明原图直接拆图必须报错
        self.fails(3, "image", "split-sprites", "--input", str(raw_path), "--out-dir", str(sp_dir), "--prefix", "bad")
        self.fails(2, "image", "chroma-key", "--input", str(raw_path), "--output", str(self.tmp / "bad.jpg"), "--key", "green")


@unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 和 ffprobe")
class AvTests(Base):
    def make_video(self, name, frames, size="64x36", audio=True):
        path = self.tmp / name
        args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=24"]
        if audio:
            args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-shortest"]
        args += ["-frames:v", str(frames), "-pix_fmt", "yuv420p", str(path)]
        subprocess.run(args, check=True)
        return path

    def make_audio(self, name, seconds):
        path = self.tmp / name
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}", str(path)], check=True)
        return path

    def test_video_info(self):
        video = self.make_video("v.mp4", 48)
        code, data = call_json("video", "info", "--input", str(video))
        self.assertEqual(code, 0, data)
        self.assertEqual(data["data"]["帧数"], 48)
        self.assertEqual(data["data"]["帧率分数"], "24")

    def test_trim_exact_frames(self):
        video = self.make_video("v.mp4", 60)
        out = self.tmp / "t.mp4"
        code, data = call_json("video", "trim", "--input", str(video), "--output", str(out), "--start-frame", "10", "--end-frame", "33")
        self.assertEqual(code, 0, data)
        code, info = call_json("video", "info", "--input", str(out))
        self.assertEqual(info["data"]["帧数"], 24)
        self.assertIsNotNone(info["data"]["音轨"])
        self.fails(3, "video", "trim", "--input", str(video), "--output", str(self.tmp / "u.mp4"), "--start-frame", "0", "--end-frame", "60")
        self.fails(2, "video", "trim", "--input", str(video), "--output", str(self.tmp / "u.mp4"), "--start-frame", "5", "--end-frame", "4")

    def test_concat(self):
        a = self.make_video("a.mp4", 24)
        b = self.make_video("b.mp4", 30)
        out = self.tmp / "c.mp4"
        code, data = call_json("video", "concat", "--input", str(a), "--input", str(b), "--output", str(out))
        self.assertEqual(code, 0, data)
        self.assertEqual(data["data"]["合计帧数"], 54)
        c = self.make_video("c2.mp4", 24, size="32x32")
        self.fails(3, "video", "concat", "--input", str(a), "--input", str(c), "--output", str(self.tmp / "d.mp4"))
        silent = self.make_video("s.mp4", 24, audio=False)
        self.fails(3, "video", "concat", "--input", str(a), "--input", str(silent), "--output", str(self.tmp / "d.mp4"))

    def make_cut_video(self, name, size="96x160"):
        """红色 24 帧、测试图 30 帧、蓝色 20 帧，硬切在第 24 帧和第 54 帧。"""
        path = self.tmp / name
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error",
                        "-f", "lavfi", "-i", f"color=red:size={size}:rate=24:duration=1",
                        "-f", "lavfi", "-i", f"testsrc=size={size}:rate=24:duration=1.25",
                        "-f", "lavfi", "-i", f"color=blue:size={size}:rate=24:duration=0.8333",
                        "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
                        "-frames:v", "74", "-pix_fmt", "yuv420p", str(path)], check=True)
        return path

    def test_cuts_detects_hard_cuts_and_writes_sheet(self):
        video = self.make_cut_video("cuts.mp4")
        sheet = self.tmp / "sheet.png"
        code, data = call_json("video", "cuts", "--input", str(video), "--sheet", str(sheet))
        self.assertEqual(code, 0, data)
        shots = data["data"]["镜头"]
        self.assertEqual([s["起始帧"] for s in shots], [0, 24, 54])
        self.assertEqual([s["结束帧"] for s in shots], [23, 53, 73])
        # 竖屏每行 2 个镜头：3 个镜头排 2 行，缩略图高 320
        image = Image.open(sheet)
        self.assertEqual(image.size[1], 2 * (320 + 26 + 16) + 8)
        self.fails(3, "video", "cuts", "--input", str(video), "--sheet", str(sheet))

    def test_cuts_min_shot_and_validation(self):
        video = self.make_cut_video("cuts.mp4")
        code, data = call_json("video", "cuts", "--input", str(video), "--min-shot", "1.5")
        self.assertEqual(code, 0, data)
        self.assertEqual([s["起始帧"] for s in data["data"]["镜头"]], [0, 54])
        self.fails(2, "video", "cuts", "--input", str(video), "--threshold", "1")
        self.fails(2, "video", "cuts", "--input", str(video), "--min-shot", "0")
        before = snapshot(self.tmp)
        self.ok("video", "cuts", "--input", str(video), "--sheet", str(self.tmp / "s2.png"), "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)

    def test_concat_aligns_audio_to_each_segment(self):
        # 第 1 段画面 2 秒、声音只有 1 秒；拼接后声音必须与总画面等长，第 2 段的声音不能前移
        short = self.tmp / "short.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x36:rate=24",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
                        "-frames:v", "48", "-pix_fmt", "yuv420p", str(short)], check=True)
        normal = self.make_video("n.mp4", 24)
        out = self.tmp / "aligned.mp4"
        code, data = call_json("video", "concat", "--input", str(short), "--input", str(normal), "--output", str(out))
        self.assertEqual(code, 0, data)
        self.assertEqual(len(data["data"]["按画面长度对齐声音的段"]), 1)
        code, info = call_json("video", "info", "--input", str(out))
        self.assertEqual(info["data"]["帧数"], 72)
        self.assertAlmostEqual(info["data"]["音轨"]["时长"], 3.0, delta=0.1)

    def test_audio_cut_info_loudnorm(self):
        audio = self.make_audio("a.wav", 4)
        out = self.tmp / "c.wav"
        code, data = call_json("audio", "cut", "--input", str(audio), "--output", str(out), "--start", "1", "--duration", "1.5")
        self.assertEqual(code, 0, data)
        code, info = call_json("audio", "info", "--input", str(out))
        self.assertAlmostEqual(info["data"]["时长"], 1.5, delta=0.05)
        self.fails(3, "audio", "cut", "--input", str(audio), "--output", str(self.tmp / "d.wav"), "--start", "3", "--duration", "2")
        code, data = call_json("audio", "loudnorm", "--input", str(audio), "--output", str(self.tmp / "n.wav"), "--target", "-20")
        self.assertEqual(code, 0, data)
        self.assertIn(data["data"]["FFmpeg实际模式"], ("linear", "dynamic"))
        self.assertLess(abs(data["data"]["处理后"]["综合响度"] - (-20)), 2.0)

        # 1. 有正常动态起伏且真峰值余量充足的音频：第二遍必须真实走 linear 模式并如实报「二遍线性」
        sr = 48000
        t5 = np.arange(sr * 5, dtype=np.float32) / sr
        dyn = np.where(t5 < 2.5, 0.12, 0.25).astype(np.float32) * np.sin(2 * np.pi * 440 * t5).astype(np.float32)
        dyn_in = self.tmp / "dyn_linear.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(dyn_in)],
            input=dyn.tobytes(), check=True,
        )
        code_lin, data_lin = call_json("audio", "loudnorm", "--input", str(dyn_in), "--output", str(self.tmp / "dyn_out.wav"), "--target", "-16")
        self.assertEqual(code_lin, 0, data_lin)
        self.assertEqual(data_lin["data"]["FFmpeg实际模式"], "linear")
        self.assertEqual(data_lin["data"]["模式"], "二遍线性")

        # 2. 高波峰低均响音频在目标 -16 LUFS 下触顶真峰值限制，FFmpeg 回退动态模式时必须如实报告，不得误报「二遍线性」
        t = np.arange(sr * 4, dtype=np.float32) / sr
        crest = (0.03 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        crest[sr : sr + 480] = (0.95 * np.sin(2 * np.pi * 440 * t[:480])).astype(np.float32)
        crest_in = self.tmp / "high_crest.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(crest_in)],
            input=crest.tobytes(), check=True,
        )
        code_fb, data_fb = call_json("audio", "loudnorm", "--input", str(crest_in), "--output", str(self.tmp / "crest_out.wav"), "--target", "-16")
        self.assertEqual(code_fb, 0, data_fb)
        self.assertEqual(data_fb["data"]["FFmpeg实际模式"], "dynamic")
        self.assertIn("回退", data_fb["data"]["模式"])
        self.fails(2, "audio", "loudnorm", "--input", str(audio), "--output", str(self.tmp / "m.wav"), "--target", "0")

    def test_dry_run_av_writes_nothing(self):
        video = self.make_video("v.mp4", 30)
        before = snapshot(self.tmp)
        self.ok("video", "trim", "--input", str(video), "--output", str(self.tmp / "t.mp4"), "--start-frame", "0", "--end-frame", "9", "--dry-run")
        self.ok("video", "review-clip", "--input", str(video), "--output", str(self.tmp / "rc.mp4"), "--start", "0", "--duration", "0.5", "--dry-run")
        self.ok("video", "audit", "--input", str(video), "--sheet", str(self.tmp / "au.png"), "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)

    def test_review_clip_single_batch_and_burn_tc(self):
        video = self.make_video("long.mp4", 96, size="320x180", audio=True)  # 4 秒 24fps
        out1 = self.tmp / "clip1.mp4"
        code, data = call_json(
            "video", "review-clip", "--input", str(video), "--output", str(out1),
            "--start", "0.5", "--duration", "1.5", "--height", "180", "--burn-tc",
        )
        self.assertEqual(code, 0, data)
        self.assertTrue(out1.is_file())
        self.assertTrue(data["data"]["烧录时码"])

        # 批量多段切片
        bdir = self.tmp / "clips"
        bdir.mkdir()
        code, bdata = call_json(
            "video", "review-clip", "--input", str(video), "--spans", "0.2:1.0,2.0:1.2",
            "--out-dir", str(bdir), "--prefix", "chk", "--height", "180",
        )
        self.assertEqual(code, 0, bdata)
        self.assertTrue((bdir / "chk-01.mp4").is_file())
        self.assertTrue((bdir / "chk-02.mp4").is_file())
        # 越界拒绝且混用模式拒绝
        self.fails(3, "video", "review-clip", "--input", str(video), "--output", str(self.tmp / "bad.mp4"), "--start", "3.5", "--duration", "2.0")
        self.fails(2, "video", "review-clip", "--input", str(video), "--output", str(self.tmp / "bad2.mp4"), "--start", "0", "--duration", "1", "--spans", "0:1")

    def test_frames_extract_and_cut_jump_compare(self):
        video = self.make_cut_video("cutjump.mp4", size="160x120")  # 硬切在第 24 帧（1.0s）和第 54 帧（2.25s）
        # 按帧号切点对照：帧 23（红）-> 帧 24（测试图）应检出显著差异并写出 3 格对照图及变化集中区
        cmp_png = self.tmp / "cmp.png"
        code, data = call_json("video", "frames", "--input", str(video), "--cut-frame", "24", "--output", str(cmp_png), "--height", "120")
        self.assertEqual(code, 0, data)
        self.assertGreater(data["data"]["逐像素对比"]["平均误差"], 20.0)
        self.assertIsNotNone(data["data"]["变化集中区"])
        self.assertTrue(cmp_png.is_file())
        # --cut-at 实测真实 PTS 严格跨越 1.0s 硬切点
        code_at, data_at = call_json("video", "frames", "--input", str(video), "--cut-at", "1.0")
        self.assertEqual(code_at, 0, data_at)
        self.assertLess(data_at["data"]["前帧秒"], 1.0)
        self.assertGreaterEqual(data_at["data"]["后帧秒"], 1.0 - 1e-4)
        self.assertGreater(data_at["data"]["逐像素对比"]["平均误差"], 20.0)
        # 同镜头内部相邻帧（帧 10 -> 帧 11 全红）应几乎无差异
        code_same, same = call_json("video", "frames", "--input", str(video), "--cut-frame", "11")
        self.assertEqual(code_same, 0, same)
        self.assertLess(same["data"]["逐像素对比"]["平均误差"], 2.0)
        # 按秒抽多帧拼图与分目录保存
        strip_png = self.tmp / "strip.png"
        fdir = self.tmp / "fdir"
        fdir.mkdir()
        code2, d2 = call_json("video", "frames", "--input", str(video), "--at", "0.2,1.5,2.5", "--output", str(strip_png), "--out-dir", str(fdir), "--prefix", "fr")
        self.assertEqual(code2, 0, d2)
        self.assertTrue(strip_png.is_file())
        self.assertEqual(len(list(fdir.glob("*.png"))), 3)
        self.fails(2, "video", "frames", "--input", str(video), "--at", "0.2", "--frames", "1", "--output", str(self.tmp / "x.png"))

    def test_audit_sliding_bitrate_compat_and_dead_vs_quiet(self):
        # 1. 构造跨整秒边界（2.5s~3.5s）的高熵噪点码率暴涨 + 前 2.5s 整屏真死帧
        spike_mp4 = self.tmp / "spike.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x204060:size=640x360:rate=24:duration=2.5",
            "-f", "lavfi", "-i", "nullsrc=size=640x360:rate=24:duration=1.0,geq=random(1)*255:128:128",
            "-f", "lavfi", "-i", "color=c=0x204060:size=640x360:rate=24:duration=1.5",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
            "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(spike_mp4),
        ], check=True)
        sheet = self.tmp / "audit_sheet.png"
        code, data = call_json(
            "video", "audit", "--input", str(spike_mp4),
            "--static-sec", "1.8", "--bitrate-limit", "2.0", "--sheet", str(sheet),
        )
        self.assertEqual(code, 0, data)
        self.assertGreaterEqual(len(data["data"]["动态与画面"]["真死帧区间"]), 1)
        self.assertGreaterEqual(len(data["data"]["码率与GOP"]["码率暴涨区间"]), 1)
        self.assertGreater(data["data"]["码率与GOP"]["峰值码率_Mbps"], 2.0)
        # 未加 faststart 的 MP4 应触发播放兼容告警
        self.assertFalse(data["data"]["视频规格"]["faststart"])
        self.assertTrue(any("faststart" in w for w in data["data"]["播放兼容问题"]))
        self.assertTrue(sheet.is_file())

        # 2. 构造大面积净白底 + 局部持续闪烁方块（模拟代码视频光标/微动），不得误报真死帧
        quiet_mp4 = self.tmp / "quiet.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=white:size=320x180:rate=24:duration=3.5",
            "-vf", "drawbox=x=120:y=70:w=24:h=24:color=blue:t=fill:enable='lt(mod(t,0.5),0.25)'",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(quiet_mp4),
        ], check=True)
        code_q, data_q = call_json("video", "audit", "--input", str(quiet_mp4), "--static-sec", "1.5")
        self.assertEqual(code_q, 0, data_q)
        self.assertEqual(len(data_q["data"]["动态与画面"]["真死帧区间"]), 0)
        self.assertTrue(data_q["data"]["视频规格"]["faststart"])
        self.fails(2, "video", "audit", "--input", str(spike_mp4), "--roi", "0.8,0,0.5,1")

    def test_video_mux_strict_align_and_mkv_verification(self):
        vid = self.make_video("nov.mp4", 48, audio=False)  # 2.0s
        aud_ok = self.make_audio("a2.wav", 2.0)
        aud_long = self.make_audio("a4.wav", 4.0)
        aud_short = self.make_audio("a08.wav", 0.8)
        out_ok = self.tmp / "mux_ok.mp4"
        code, data = call_json("video", "mux", "--video", str(vid), "--audio", str(aud_ok), "--output", str(out_ok))
        self.assertEqual(code, 0, data)
        self.assertTrue(out_ok.is_file())
        # strict 模式下超差必须拒写；trim-audio 遇短音频必须前置拒写；pad-audio 遇长音频必须前置拒写
        self.fails(3, "video", "mux", "--video", str(vid), "--audio", str(aud_long), "--output", str(self.tmp / "mux_fail.mp4"))
        self.fails(3, "video", "mux", "--video", str(vid), "--audio", str(aud_short), "--output", str(self.tmp / "mux_fail2.mp4"), "--align", "trim-audio")
        self.fails(3, "video", "mux", "--video", str(vid), "--audio", str(aud_long), "--output", str(self.tmp / "mux_fail3.mp4"), "--align", "pad-audio")
        self.assertFalse((self.tmp / "mux_fail.mp4").exists())
        # auto 模式封装到 MKV（容器无流级 duration），仍须真实核验并对齐
        out_mkv = self.tmp / "mux_auto.mkv"
        code2, d2 = call_json("video", "mux", "--video", str(vid), "--audio", str(aud_short), "--output", str(out_mkv), "--align", "auto")
        self.assertEqual(code2, 0, d2)
        self.assertLessEqual(d2["data"]["封装后时长差_秒"], 0.25)

    def test_audio_analyze_silence_drop_and_hard_clip(self):
        # 构造 1 秒静音 + 2 秒柔弱高频 + 3 秒强低频 80Hz 鼓点跃升（含一段真实 30 样本硬削波平顶）
        sr = 24000
        t1 = np.zeros(sr * 1, dtype=np.float32)
        t2_ax = np.arange(sr * 2, dtype=np.float32) / sr
        t2 = (0.04 * np.sin(2 * np.pi * 1200 * t2_ax)).astype(np.float32)
        t3_ax = np.arange(sr * 3, dtype=np.float32) / sr
        t3 = (0.65 * np.sin(2 * np.pi * 80 * t3_ax) + 0.15 * np.sin(2 * np.pi * 440 * t3_ax)).astype(np.float32)
        t3[12000:12030] = 1.0  # 故意植入连续 30 样本硬削波平顶
        wave = np.concatenate([t1, t2, t3])
        wav_path = self.tmp / "mix.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(wav_path)],
            input=wave.tobytes(), check=True,
        )
        code, data = call_json("audio", "analyze", "--input", str(wav_path))
        self.assertEqual(code, 0, data)
        # 应检出开头 1 秒静音、3.0s 附近低频鼓点起振沿以及 1 处真实硬削波失真
        self.assertGreaterEqual(len(data["data"]["静音停顿区间"]), 1)
        self.assertLess(data["data"]["静音停顿区间"][0]["起秒"], 0.1)
        self.assertGreaterEqual(len(data["data"]["鼓点能量突增候选"]), 1)
        self.assertAlmostEqual(data["data"]["鼓点能量突增候选"][0]["秒"], 3.0, delta=0.35)
        self.assertGreaterEqual(data["data"]["硬削波段数"], 1)

    def test_audio_trim_silence_single_and_batch(self):
        sr = 48000
        # 0.6s 静音 + 1.0s 440Hz + 0.7s 静音 = 2.3s，去静音后应接近 1.056s（左右各留 28ms）
        ax = np.arange(sr, dtype=np.float32) / sr
        tone = (0.3 * np.sin(2 * np.pi * 440 * ax)).astype(np.float32)
        wave = np.concatenate([np.zeros(int(sr * 0.6), np.float32), tone, np.zeros(int(sr * 0.7), np.float32)])
        in_dir = self.tmp / "raw_tts"
        out_dir = self.tmp / "clean_tts"
        in_dir.mkdir()
        out_dir.mkdir()
        src = in_dir / "line1.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(src)],
            input=wave.tobytes(), check=True,
        )
        out_single = self.tmp / "trimmed.wav"
        code, data = call_json("audio", "trim-silence", "--input", str(src), "--output", str(out_single))
        self.assertEqual(code, 0, data)
        self.assertAlmostEqual(data["data"]["结果"][0]["净时长秒"], 1.056, delta=0.06)
        self.assertGreater(data["data"]["结果"][0]["裁去开头毫秒"], 500)
        self.assertGreater(data["data"]["结果"][0]["裁去结尾毫秒"], 600)
        # 批量目录模式
        code_b, data_b = call_json("audio", "trim-silence", "--in-dir", str(in_dir), "--out-dir", str(out_dir))
        self.assertEqual(code_b, 0, data_b)
        self.assertTrue((out_dir / "line1.wav").is_file())
        # 纯静音文件必须报错拒写
        silent = self.tmp / "zero.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(silent)],
            input=np.zeros(sr, np.float32).tobytes(), check=True,
        )
        self.fails(3, "audio", "trim-silence", "--input", str(silent), "--output", str(self.tmp / "zero_out.wav"))

    def test_video_diff_identical_and_localized_change(self):
        # 构造 48 帧参考视频 A，与仅在第 24..35 帧被改为纯绿的视频 B
        va = self.tmp / "va.mp4"
        vb = self.tmp / "vb.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x224466:size=160x90:rate=24:duration=2.0",
            "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(va),
        ], check=True)
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x224466:size=160x90:rate=24:duration=1.0",
            "-f", "lavfi", "-i", "color=c=0x22cc44:size=160x90:rate=24:duration=0.5",
            "-f", "lavfi", "-i", "color=c=0x224466:size=160x90:rate=24:duration=0.5",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
            "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(vb),
        ], check=True)
        code_same, d_same = call_json("video", "diff", "--a", str(va), "--b", str(va), "--width", "160")
        self.assertEqual(code_same, 0, d_same)
        self.assertTrue(d_same["data"]["完全一致"])
        self.assertEqual(d_same["data"]["变化帧数"], 0)

        code_ch, d_ch = call_json("video", "diff", "--a", str(va), "--b", str(vb), "--width", "160")
        self.assertEqual(code_ch, 0, d_ch)
        self.assertFalse(d_ch["data"]["完全一致"])
        self.assertEqual(len(d_ch["data"]["变化区间"]), 1)
        span = d_ch["data"]["变化区间"][0]
        self.assertEqual(span["起帧"], 24)
        self.assertEqual(span["止帧"], 35)

        # 等亮度纯换色（红 220,40,40 vs 等亮度绿 40,145,40，Y 均约 98）：RGB 对比必须检出，不可漏报
        vc_red = self.tmp / "vc_red.mp4"
        vc_grn = self.tmp / "vc_grn.mp4"
        for p, hex_c in ((vc_red, "0xdc2828"), (vc_grn, "0x289128")):
            subprocess.run([
                "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c={hex_c}:size=160x90:rate=24:duration=0.5",
                "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(p),
            ], check=True)
        code_iso, d_iso = call_json("video", "diff", "--a", str(vc_red), "--b", str(vc_grn), "--width", "160")
        self.assertEqual(code_iso, 0, d_iso)
        self.assertFalse(d_iso["data"]["完全一致"])
        self.assertEqual(d_iso["data"]["变化帧数"], 12)
        self.fails(2, "video", "diff", "--a", str(va), "--b", str(vb), "--width", "32")

    def test_video_deliver_reencode_2pass_and_seq_dir(self):
        # 1. 视频重编（web-1080p 与 2pass），校验 faststart/yuv420p/GOP/dry-run
        src = self.make_video("raw.mp4", 48, size="160x90", audio=True)
        before = snapshot(self.tmp)
        self.ok("video", "deliver", "--input", str(src), "--output", str(self.tmp / "dry.mp4"), "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)

        out_web = self.tmp / "web.mp4"
        code, data = call_json("video", "deliver", "--input", str(src), "--output", str(out_web), "--preset", "web-1080p", "--maxrate", "4.0", "--speed", "fast")
        self.assertEqual(code, 0, data)
        self.assertTrue(data["data"]["输出核验"]["faststart"])
        self.assertEqual(data["data"]["输出核验"]["像素格式"], "yuv420p")
        self.assertLessEqual(data["data"]["输出核验"]["最大关键帧间隔_秒"], 1.2)

        out_2p = self.tmp / "twopass.mp4"
        code2, data2 = call_json("video", "deliver", "--input", str(src), "--output", str(out_2p), "--preset", "2pass", "--bitrate", "1.5", "--speed", "fast")
        self.assertEqual(code2, 0, data2)
        self.assertTrue(data2["data"]["输出核验"]["faststart"])

        # 2. 序列帧直压（带完整校验拦停）
        seq = self.tmp / "frames"
        seq.mkdir()
        for i in range(1, 25):
            Image.new("RGB", (128, 72), (i * 8, 90, 160)).save(seq / f"frame_{i:04d}.png")
        aud = self.make_audio("bgm.wav", 1.0)
        out_seq = self.tmp / "from_seq.mp4"
        code3, data3 = call_json("video", "deliver", "--seq-dir", str(seq), "--fps", "24", "--audio", str(aud), "--output", str(out_seq), "--speed", "fast")
        self.assertEqual(code3, 0, data3)
        code_i, info = call_json("video", "info", "--input", str(out_seq))
        self.assertEqual(info["data"]["帧数"], 24)
        self.assertIsNotNone(info["data"]["音轨"])

        # 序列帧配音时长严重不匹配必须前置拒压且零输出
        aud_long = self.make_audio("bgm_long.wav", 3.0)
        self.fails(3, "video", "deliver", "--seq-dir", str(seq), "--fps", "24", "--audio", str(aud_long), "--output", str(self.tmp / "no_av.mp4"))
        self.assertFalse((self.tmp / "no_av.mp4").exists())
        # 缺帧序列必须拒压且零输出
        bad_seq = self.tmp / "bad_frames"
        bad_seq.mkdir()
        Image.new("RGB", (128, 72), (20, 40, 60)).save(bad_seq / "frame_0001.png")
        Image.new("RGB", (128, 72), (20, 40, 60)).save(bad_seq / "frame_0003.png")
        self.fails(3, "video", "deliver", "--seq-dir", str(bad_seq), "--fps", "24", "--output", str(self.tmp / "no.mp4"))
        self.assertFalse((self.tmp / "no.mp4").exists())
        # 参数非法组合拒绝
        self.fails(2, "video", "deliver", "--input", str(src), "--seq-dir", str(seq), "--fps", "24", "--output", str(self.tmp / "bad.mp4"))
        self.fails(2, "video", "deliver", "--input", str(src), "--output", str(self.tmp / "bad.mp4"), "--preset", "prores")
        self.fails(2, "video", "deliver", "--input", str(src), "--output", str(self.tmp / "bad.mov"), "--preset", "prores", "--audio-bitrate", "192")
        self.fails(2, "video", "deliver", "--input", str(src), "--output", str(self.tmp / "bad2.mp4"), "--preset", "2pass", "--crf", "18")
        self.fails(2, "video", "deliver", "--input", str(src), "--output", str(self.tmp / "bad3.mp4"), "--preset", "2pass", "--bitrate", "10", "--maxrate", "5")

    def test_audio_diff_and_envelope_json_npy(self):
        sr = 48000
        t = np.arange(sr * 2, dtype=np.float32) / sr
        a_wave = (0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        b_wave = a_wave.copy()
        # 仅在 1.0s~1.5s 叠加 60Hz 低音重拍
        b_wave[sr : int(sr * 1.5)] += (0.5 * np.sin(2 * np.pi * 60 * t[sr : int(sr * 1.5)])).astype(np.float32)
        pa = self.tmp / "a.wav"
        pb = self.tmp / "b.wav"
        for p, wv in ((pa, a_wave), (pb, b_wave)):
            subprocess.run(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(p)],
                input=wv.tobytes(), check=True,
            )
        code_same, d_same = call_json("audio", "diff", "--a", str(pa), "--b", str(pa))
        self.assertEqual(code_same, 0, d_same)
        self.assertTrue(d_same["data"]["完全一致"])

        code_d, d_diff = call_json("audio", "diff", "--a", str(pa), "--b", str(pb), "--window", "0.25")
        self.assertEqual(code_d, 0, d_diff)
        self.assertFalse(d_diff["data"]["完全一致"])
        self.assertGreaterEqual(len(d_diff["data"]["显著差异区间"]), 1)
        self.assertAlmostEqual(d_diff["data"]["显著差异区间"][0]["起秒"], 1.0, delta=0.26)

        # 短于单个窗口（0.15s < window 0.5s）的音频差异也不得被尾部截断漏检
        sa = self.tmp / "short_a.wav"
        sb = self.tmp / "short_b.wav"
        for p, wv in ((sa, a_wave[: int(sr * 0.15)]), (sb, a_wave[: int(sr * 0.15)] * 0.2)):
            subprocess.run(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-c:a", "pcm_s16le", str(p)],
                input=wv.tobytes(), check=True,
            )
        code_sh, d_sh = call_json("audio", "diff", "--a", str(sa), "--b", str(sb), "--window", "0.5")
        self.assertEqual(code_sh, 0, d_sh)
        self.assertGreaterEqual(d_sh["data"]["显著差异窗数"], 1)

        # audio envelope：.json 与 .npy 均验证帧数与 4 通道低频响应，且 dry-run 零写入
        before = snapshot(self.tmp)
        self.ok("audio", "envelope", "--input", str(pb), "--output", str(self.tmp / "dry.json"), "--fps", "30", "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)

        env_json = self.tmp / "env.json"
        code_j, dj = call_json("audio", "envelope", "--input", str(pb), "--output", str(env_json), "--fps", "30", "--frames", "60")
        self.assertEqual(code_j, 0, dj)
        parsed = json.loads(env_json.read_text(encoding="utf-8"))
        self.assertEqual(parsed["frames"], 60)
        self.assertEqual(len(parsed["envelopes"]), 60)
        self.assertEqual(len(parsed["envelopes"][0]), 4)
        # 1.0~1.5s（第 32..44 帧）的 sub 通道均值应显著高于前 0.5s（第 2..14 帧）
        sub_early = np.mean([row[0] for row in parsed["envelopes"][2:14]])
        sub_bass = np.mean([row[0] for row in parsed["envelopes"][32:44]])
        self.assertGreater(sub_bass, sub_early * 3.0)

        env_npy = self.tmp / "env.npy"
        code_n, dn = call_json("audio", "envelope", "--input", str(pb), "--output", str(env_npy), "--fps", "24")
        self.assertEqual(code_n, 0, dn)
        arr = np.load(env_npy)
        self.assertEqual(arr.shape, (48, 4))
        self.fails(2, "audio", "envelope", "--input", str(pb), "--output", str(self.tmp / "bad.txt"))
        self.fails(2, "audio", "envelope", "--input", str(pb), "--output", str(self.tmp / "bad2.json"), "--fps", "0")


class EntryTests(unittest.TestCase):
    def test_runs_from_any_working_directory(self):
        script = Path(__file__).resolve().parents[1] / "media.py"
        with tempfile.TemporaryDirectory() as other:
            completed = subprocess.run([sys.executable, str(script), "--version"], cwd=other, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("media.py", completed.stdout)


if __name__ == "__main__":
    unittest.main()
