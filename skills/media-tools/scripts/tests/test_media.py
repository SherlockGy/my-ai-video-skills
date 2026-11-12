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
        self.assertIn("0.1.0", self.ok("--version"))
        for argv in (["--help"], ["image", "--help"], ["image", "crop", "--help"], ["video", "trim", "--help"], ["audio", "cut", "--help"]):
            self.assertIn("usage", self.ok(*argv).lower())

    def test_help_mixed_with_params_is_rejected(self):
        before = snapshot(self.tmp)
        self.assertEqual(call("image", "crop", "--input", "x.png", "--help")[0], 2)
        self.assertEqual(call("image", "crop", "--bogus", "--help")[0], 2)
        self.assertEqual(call("image", "crop", "--json", "--help")[0], 2)
        self.assertEqual(call("--version", "--help")[0], 2)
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
        self.assertEqual(call("audio", "info", "--input", "x.wav", "--dry-run")[0], 2)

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
        self.assertLess(abs(data["data"]["处理后"]["综合响度"] - (-20)), 2.0)
        self.fails(2, "audio", "loudnorm", "--input", str(audio), "--output", str(self.tmp / "m.wav"), "--target", "0")

    def test_dry_run_av_writes_nothing(self):
        video = self.make_video("v.mp4", 30)
        before = snapshot(self.tmp)
        self.ok("video", "trim", "--input", str(video), "--output", str(self.tmp / "t.mp4"), "--start-frame", "0", "--end-frame", "9", "--dry-run")
        self.assertEqual(snapshot(self.tmp), before)


class EntryTests(unittest.TestCase):
    def test_runs_from_any_working_directory(self):
        script = Path(__file__).resolve().parents[1] / "media.py"
        with tempfile.TemporaryDirectory() as other:
            completed = subprocess.run([sys.executable, str(script), "--version"], cwd=other, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("media.py", completed.stdout)


if __name__ == "__main__":
    unittest.main()
