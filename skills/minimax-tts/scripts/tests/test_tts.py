"""tts.py 的测试。用假的接口函数代替网络请求，不消耗额度，也不读取真实密钥。

运行：uv run python -m unittest discover -s tests（在 scripts 目录下）
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tts  # noqa: E402

AUDIO = b"RIFF-fake-audio"


class FakeApi:
    """记录每次请求，按预设返回结果。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, key, body, timeout=120):
        self.calls.append({"url": url, "key": key, "body": body})
        return self.responses.pop(0)


def ok_response(seconds=1.5, chars=6):
    return {
        "data": {"audio": AUDIO.hex(), "status": 2},
        "extra_info": {"audio_length": int(seconds * 1000), "usage_characters": chars, "audio_sample_rate": 44100},
        "trace_id": "trace-ok",
        "base_resp": {"status_code": 0, "status_msg": "success"},
    }


def error_response(code, msg="error"):
    return {"trace_id": "trace-err", "base_resp": {"status_code": code, "status_msg": msg}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tts-test-"))
        self._orig = (tts.http_post, tts.read_setting, tts.SLEEP)
        self.settings = {"MINIMAX_API_KEY": "test-key-123"}
        tts.read_setting = lambda name: self.settings.get(name)
        self.sleeps = []
        tts.SLEEP = self.sleeps.append

    def tearDown(self):
        tts.http_post, tts.read_setting, tts.SLEEP = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def api(self, *responses):
        fake = FakeApi(responses)
        tts.http_post = fake
        return fake

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = tts.run(list(argv), out=out, err=err)
        return code, out.getvalue(), err.getvalue()


class SpeakTests(Base):
    def test_speak_writes_audio_with_default_voice(self):
        fake = self.api(ok_response())
        out = self.tmp / "a.wav"
        code, stdout, stderr = self.run_cli("speak", "--text", "你好，欢迎。", "--output", str(out))
        self.assertEqual(code, 0, stderr)
        self.assertEqual(out.read_bytes(), AUDIO)
        body = fake.calls[0]["body"]
        self.assertEqual(fake.calls[0]["url"], "https://api.minimax.cn/v1/t2a_v2")
        self.assertEqual(body["voice_setting"]["voice_id"], "Chinese (Mandarin)_Gentle_Senior")
        self.assertEqual(body["model"], "speech-2.8-hd")
        self.assertEqual(body["audio_setting"]["format"], "wav")
        self.assertNotIn("emotion", body["voice_setting"])
        self.assertNotIn("pronunciation_dict", body)
        self.assertIn("1.5 秒", stdout)
        self.assertIn("字/秒", stdout)

    def test_every_voice_option_reaches_request(self):
        fake = self.api(ok_response())
        out = self.tmp / "b.mp3"
        code, _, err = self.run_cli(
            "speak", "--text", "测试", "--output", str(out), "--voice", "Chinese (Mandarin)_Sweet_Lady",
            "--model", "speech-2.6-hd", "--speed", "0.9", "--vol", "2", "--pitch", "-3",
            "--emotion", "whisper", "--language", "Chinese", "--sample-rate", "32000",
        )
        self.assertEqual(code, 0, err)
        body = fake.calls[0]["body"]
        self.assertEqual(
            body["voice_setting"],
            {"voice_id": "Chinese (Mandarin)_Sweet_Lady", "speed": 0.9, "vol": 2.0, "pitch": -3, "emotion": "whisper"},
        )
        self.assertEqual(body["model"], "speech-2.6-hd")
        self.assertEqual(body["language_boost"], "Chinese")
        self.assertEqual(body["audio_setting"], {"sample_rate": 32000, "format": "mp3", "channel": 1})

    def test_speak_tone_and_tone_file_merge_with_dedup(self):
        fake = self.api(ok_response(2.0, 12))
        tone_file = self.tmp / "tones.txt"
        tone_file.write_text("# 发音词典\n着床/(zhuo2)(chuang2)\n\n长长/(chang2)(chang2)\n", encoding="utf-8")
        out = self.tmp / "tone.wav"
        code, stdout, err = self.run_cli(
            "speak", "--text", "着床<#0.4#>长长长大。", "--output", str(out),
            "--tone-file", str(tone_file),
            "--tone", "长长/(chang2)(chang2)",
            "--tone", "长大/(zhang3)(da4)",
            "--json",
        )
        self.assertEqual(code, 0, err)
        body = fake.calls[0]["body"]
        self.assertEqual(
            body["pronunciation_dict"],
            {"tone": ["着床/(zhuo2)(chuang2)", "长长/(chang2)(chang2)", "长大/(zhang3)(da4)"]},
        )
        data = json.loads(stdout)["data"]
        # 停顿标记 <#0.4#> 不计入字数：6 个汉字 / 2.0 秒 = 3.0 字/秒
        self.assertEqual(data["字数"], 6)
        self.assertEqual(data["字每秒"], 3.0)

    def test_speak_tone_and_pause_validation_errors(self):
        fake = self.api()
        out = str(self.tmp / "bad.wav")
        empty_tone = self.tmp / "empty_tone.txt"
        empty_tone.write_text("# only comment\n\n", encoding="utf-8")
        bad_tone_file = self.tmp / "bad_tone.txt"
        bad_tone_file.write_text("没有斜杠\n", encoding="utf-8")
        cases = [
            ("speak", "--text", "测试", "--output", out, "--tone", "没有斜杠"),
            ("speak", "--text", "测试", "--output", out, "--tone", "/(zhuo2)"),
            ("speak", "--text", "测试", "--output", out, "--tone", "着床/"),
            ("speak", "--text", "测试", "--output", out, "--tone-file", str(empty_tone)),
            ("speak", "--text", "测试", "--output", out, "--tone-file", str(bad_tone_file)),
            ("speak", "--text", "测试<#0#>停顿", "--output", out),
            ("speak", "--text", "测试<#100#>停顿", "--output", out),
            ("speak", "--text", "测试<#0.123#>停顿", "--output", out),
            ("speak", "--text", "测试<#0.4#><#0.5#>连续", "--output", out),
            ("speak", "--text", "<#0.4#>", "--output", out),
        ]
        for argv in cases:
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 2, f"{argv} {err}")
        # 不存在的 tone-file 报状态错误 3
        code, _, _ = self.run_cli("speak", "--text", "测试", "--output", out, "--tone-file", str(self.tmp / "none.txt"))
        self.assertEqual(code, 3)
        self.assertEqual(fake.calls, [])

    def test_text_file(self):
        self.api(ok_response())
        source = self.tmp / "t.txt"
        source.write_text("一段旁白。\n第二行。", encoding="utf-8")
        code, _, err = self.run_cli("speak", "--text-file", str(source), "--output", str(self.tmp / "c.wav"))
        self.assertEqual(code, 0, err)

    def test_api_base_setting(self):
        self.settings["MINIMAX_API_BASE"] = "https://api-bj.minimaxi.com/"
        fake = self.api(ok_response())
        self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "d.wav"))
        self.assertEqual(fake.calls[0]["url"], "https://api-bj.minimaxi.com/v1/t2a_v2")

    def test_missing_key_reports_how_to_configure(self):
        self.settings.clear()
        fake = self.api()
        code, _, err = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "e.wav"))
        self.assertEqual(code, 4)
        for hint in ("MINIMAX_API_KEY", "setx", "export", "接口密钥", "platform.minimax.cn"):
            self.assertIn(hint, err)
        self.assertEqual(fake.calls, [])
        self.assertFalse((self.tmp / "e.wav").exists())

    def test_key_is_never_printed(self):
        self.api(error_response(1004, "token not match"))
        code, out, err = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "f.wav"))
        self.assertEqual(code, 3)
        self.assertIn("1004", err)
        self.assertIn("MINIMAX_API_KEY", err)
        self.assertNotIn("test-key-123", out + err)

    def test_rate_limit_retry_then_success(self):
        fake = self.api(error_response(1002), error_response(1002), ok_response())
        code, out, err = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "g.wav"))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(self.sleeps, [8, 14])
        self.assertIn("重试了 2 次", out)

    def test_rate_limit_gives_up_after_max_attempts(self):
        self.api(*[error_response(1002)] * 5)
        code, _, err = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "h.wav"))
        self.assertEqual(code, 3)
        self.assertEqual(len(self.sleeps), 4)
        self.assertFalse((self.tmp / "h.wav").exists())

    def test_other_errors_have_hints(self):
        for code_value, hint in ((1008, "余额不足"), (2054, "voices"), (2049, "密钥无效")):
            self.api(error_response(code_value))
            target = self.tmp / f"x{code_value}.wav"
            code, _, err = self.run_cli("speak", "--text", "x", "--output", str(target))
            self.assertEqual(code, 3)
            self.assertIn(hint, err)
            self.assertFalse(target.exists())

    def test_network_interruption_is_reported_not_crashing(self):
        tts.http_post = self._orig[0]  # 用真实的请求函数，只把底层连接换成超时
        original = tts.urllib.request.urlopen

        def timeout(*_args, **_kwargs):
            raise TimeoutError("The read operation timed out")

        tts.urllib.request.urlopen = timeout
        try:
            code, _, err = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "t.wav"))
        finally:
            tts.urllib.request.urlopen = original
        self.assertEqual(code, 3)
        self.assertIn("可能已被受理并计费", err)
        self.assertFalse((self.tmp / "t.wav").exists())

    def test_dry_run_makes_no_call_and_needs_no_key(self):
        self.settings.clear()
        fake = self.api()
        code, out, _ = self.run_cli("speak", "--text", "x", "--output", str(self.tmp / "i.wav"), "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("预演", out)
        self.assertEqual(fake.calls, [])
        self.assertFalse((self.tmp / "i.wav").exists())

    def test_validation_errors_make_no_call(self):
        fake = self.api()
        out = str(self.tmp / "j.wav")
        cases = [
            ("speak", "--output", out),
            ("speak", "--text", "x", "--text-file", "t.txt", "--output", out),
            ("speak", "--text", "  ", "--output", out),
            ("speak", "--text", "x" * 10000, "--output", out),
            ("speak", "--text", "x", "--output", str(self.tmp / "j.ogg")),
            ("speak", "--text", "x", "--output", out, "--speed", "3"),
            ("speak", "--text", "x", "--output", out, "--vol", "0"),
            ("speak", "--text", "x", "--output", out, "--pitch", "13"),
            ("speak", "--text", "x", "--output", out, "--emotion", "excited"),
            ("speak", "--text", "x", "--output", out, "--emotion", "whisper"),
            ("speak", "--text", "x", "--output", out, "--model", "speech-3"),
            ("speak", "--text", "x", "--output", out, "--sample-rate", "48000"),
            ("speak", "--text", "x", "--output", out, "--text", "y"),
            ("speak", "--text", "x", "--output", out, "--spee", "1"),
            ("speak",),
        ]
        for argv in cases:
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 2, f"{argv} {err}")
        self.assertEqual(fake.calls, [])

    def test_existing_output_is_not_overwritten(self):
        fake = self.api()
        out = self.tmp / "k.wav"
        out.write_bytes(b"keep")
        code, _, _ = self.run_cli("speak", "--text", "x", "--output", str(out))
        self.assertEqual(code, 3)
        self.assertEqual(out.read_bytes(), b"keep")
        self.assertEqual(fake.calls, [])


class BatchTests(Base):
    def test_batch_writes_numbered_files_and_manifest(self):
        lines = self.tmp / "lines.txt"
        lines.write_text("# 注释\n第一句。\n\n第二句。\n", encoding="utf-8")
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        fake = self.api(ok_response(1.2), ok_response(2.3))
        code, _, err = self.run_cli("batch", "--lines", str(lines), "--out-dir", str(out_dir), "--prefix", "旁白", "--speed", "0.9")
        self.assertEqual(code, 0, err)
        self.assertEqual([c["body"]["text"] for c in fake.calls], ["第一句。", "第二句。"])
        self.assertTrue((out_dir / "旁白-001.wav").is_file())
        self.assertTrue((out_dir / "旁白-002.wav").is_file())
        manifest = json.loads((out_dir / "旁白-清单.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["完成"], 2)
        self.assertEqual([s["时长秒"] for s in manifest["句子"]], [1.2, 2.3])
        self.assertEqual(manifest["句子"][0]["字数"], 3)
        self.assertEqual(manifest["句子"][0]["字每秒"], 2.5)

    def test_batch_spec_json_object_precedence_and_clear_emotion(self):
        spec = self.tmp / "course.json"
        spec.write_text(
            json.dumps(
                {
                    "defaults": {
                        "voice": "Chinese (Mandarin)_Gentle_Senior",
                        "speed": 1.14,
                        "emotion": "happy",
                        "tone": ["着床/(zhuo2)(chuang2)"],
                    },
                    "tone": ["长长/(chang2)(chang2)"],
                    "lines": [
                        {"id": "L01", "text": "第一句突破。", "speed": 1.15, "note": "突破句"},
                        {"id": "L02", "text": "第二句转折。", "emotion": None},
                        {"id": "L03", "text": "第三句换音色。", "voice": "Chinese (Mandarin)_Wise_Women", "emotion": "", "tone": ["长大/(zhang3)(da4)"]},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        fake = self.api(ok_response(1.0), ok_response(1.2), ok_response(1.5))
        # CLI 显式传 --speed 1.12，应覆盖 defaults.speed（1.14），但被 L01 单句 speed（1.15）覆盖
        code, _, err = self.run_cli(
            "batch", "--spec", str(spec), "--out-dir", str(out_dir), "--prefix", "ch1",
            "--speed", "1.12", "--tone", "重/(chong2)",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(fake.calls), 3)

        b0, b1, b2 = [c["body"] for c in fake.calls]
        # L01: 单句 speed=1.15，继承 defaults.emotion=happy
        self.assertEqual(b0["voice_setting"]["speed"], 1.15)
        self.assertEqual(b0["voice_setting"]["emotion"], "happy")
        self.assertEqual(b0["pronunciation_dict"]["tone"], ["着床/(zhuo2)(chuang2)", "长长/(chang2)(chang2)", "重/(chong2)"])
        # L02: CLI speed=1.12 覆盖 defaults.speed=1.14，单句 emotion=null 清空情绪
        self.assertEqual(b1["voice_setting"]["speed"], 1.12)
        self.assertNotIn("emotion", b1["voice_setting"])
        # L03: 单句换音色、emotion="" 清空情绪、追加单句 tone
        self.assertEqual(b2["voice_setting"]["voice_id"], "Chinese (Mandarin)_Wise_Women")
        self.assertNotIn("emotion", b2["voice_setting"])
        self.assertEqual(
            b2["pronunciation_dict"]["tone"],
            ["着床/(zhuo2)(chuang2)", "长长/(chang2)(chang2)", "重/(chong2)", "长大/(zhang3)(da4)"],
        )

        manifest = json.loads((out_dir / "ch1-清单.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["逐句规格"])
        self.assertEqual(manifest["音色"], "多音色")
        self.assertEqual(manifest["语速"], "多语速")
        self.assertEqual(manifest["句子"][0]["id"], "L01")
        self.assertEqual(manifest["句子"][0]["备注"], "突破句")
        self.assertEqual(manifest["句子"][0]["情绪"], "happy")
        self.assertNotIn("情绪", manifest["句子"][1])

    def test_batch_spec_jsonl_and_json_array_dry_run(self):
        self.settings.clear()
        fake = self.api()
        out_dir = self.tmp / "out"
        out_dir.mkdir()

        jsonl = self.tmp / "lines.jsonl"
        jsonl.write_text(
            '# 注释行\n{"text": "句一。", "speed": 1.15, "emotion": "happy"}\n\n{"text": "句二。", "speed": 1.12}\n',
            encoding="utf-8",
        )
        code, stdout, err = self.run_cli("batch", "--spec", str(jsonl), "--out-dir", str(out_dir), "--prefix", "jl", "--dry-run", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(stdout)["data"]
        self.assertTrue(data["逐句规格"])
        self.assertEqual(data["句数"], 2)
        self.assertEqual(data["语速列表"], [1.12, 1.15])
        self.assertEqual(data["情绪列表"], ["happy"])

        arr = self.tmp / "arr.json"
        arr.write_text(json.dumps([{"text": "单独一句。"}], ensure_ascii=False), encoding="utf-8")
        code, _, err = self.run_cli("batch", "--spec", str(arr), "--out-dir", str(out_dir), "--prefix", "ar", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.calls, [])

    def test_batch_spec_validation_rejects_bad_schema_before_api(self):
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        fake = self.api()

        def write_spec(name, content):
            p = self.tmp / name
            p.write_text(content, encoding="utf-8")
            return str(p)

        lines_txt = write_spec("l.txt", "一句。\n")
        good_json = write_spec("g.json", json.dumps([{"text": "一句。"}]))

        bad_cases = [
            # --lines 和 --spec 不能同时缺失或同时给
            ("batch", "--out-dir", str(out_dir), "--prefix", "p"),
            ("batch", "--lines", lines_txt, "--spec", good_json, "--out-dir", str(out_dir), "--prefix", "p"),
            # 不支持的扩展名
            ("batch", "--spec", write_spec("bad.yaml", "a: 1"), "--out-dir", str(out_dir), "--prefix", "p"),
            # 未知字段（防拼写错误静默失效）
            ("batch", "--spec", write_spec("u1.json", json.dumps([{"text": "一", "speeed": 1.1}])), "--out-dir", str(out_dir), "--prefix", "p"),
            ("batch", "--spec", write_spec("u2.json", json.dumps({"extra": 1, "lines": [{"text": "一"}]})), "--out-dir", str(out_dir), "--prefix", "p"),
            ("batch", "--spec", write_spec("u3.json", json.dumps({"defaults": {"bad": 1}, "lines": [{"text": "一"}]})), "--out-dir", str(out_dir), "--prefix", "p"),
            # 缺 text
            ("batch", "--spec", write_spec("notext.json", json.dumps([{"speed": 1.0}])), "--out-dir", str(out_dir), "--prefix", "p"),
            # 布尔值不能混充数字
            ("batch", "--spec", write_spec("bool.json", json.dumps([{"text": "一", "speed": True}])), "--out-dir", str(out_dir), "--prefix", "p"),
            # 第 2 句 whisper 配 speech-2.8-hd 必须在整批开始前直接拒绝
            ("batch", "--spec", write_spec("whisp.json", json.dumps([{"text": "一"}, {"text": "二", "emotion": "whisper"}])), "--out-dir", str(out_dir), "--prefix", "p"),
            # 非法 jsonl
            ("batch", "--spec", write_spec("bad.jsonl", "{broken\n"), "--out-dir", str(out_dir), "--prefix", "p"),
        ]
        for argv in bad_cases:
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 2, f"{argv} {err}")
        self.assertEqual(fake.calls, [])

    def test_batch_failure_keeps_partial_manifest(self):
        lines = self.tmp / "lines.txt"
        lines.write_text("一。\n二。\n三。\n", encoding="utf-8")
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        self.api(ok_response(), error_response(1026, "sensitive"))
        code, _, err = self.run_cli("batch", "--lines", str(lines), "--out-dir", str(out_dir), "--prefix", "p")
        self.assertEqual(code, 3)
        self.assertIn("第 2 句", err)
        self.assertIn("1026", err)
        self.assertIn("[1/3]", err)
        manifest = json.loads((out_dir / "p-清单.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["完成"], manifest["总数"]), (1, 3))
        self.assertFalse((out_dir / "p-002.wav").exists())

    def test_batch_refuses_when_any_output_exists(self):
        lines = self.tmp / "lines.txt"
        lines.write_text("一。\n二。\n", encoding="utf-8")
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        (out_dir / "p-002.wav").write_bytes(b"old")
        fake = self.api()
        code, _, _ = self.run_cli("batch", "--lines", str(lines), "--out-dir", str(out_dir), "--prefix", "p")
        self.assertEqual(code, 3)
        self.assertEqual(fake.calls, [])

    def test_batch_validation(self):
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        empty = self.tmp / "empty.txt"
        empty.write_text("# 只有注释\n\n", encoding="utf-8")
        fake = self.api()
        self.assertEqual(self.run_cli("batch", "--lines", str(empty), "--out-dir", str(out_dir), "--prefix", "p")[0], 2)
        lines = self.tmp / "l.txt"
        lines.write_text("一。\n", encoding="utf-8")
        self.assertEqual(self.run_cli("batch", "--lines", str(lines), "--out-dir", str(out_dir), "--prefix", "a b")[0], 2)
        self.assertEqual(self.run_cli("batch", "--lines", str(lines), "--out-dir", str(out_dir), "--prefix", "p", "--format", "ogg")[0], 2)
        self.assertEqual(self.run_cli("batch", "--lines", str(lines), "--out-dir", str(self.tmp / "none"), "--prefix", "p")[0], 3)
        self.assertEqual(fake.calls, [])


class VoicesAndControlTests(Base):
    def test_voices_filter_and_limit(self):
        fake = self.api({
            "system_voice": [
                {"voice_id": "Chinese (Mandarin)_Gentle_Senior", "voice_name": "温柔学姐", "description": ["温柔"]},
                {"voice_id": "Chinese (Mandarin)_News_Anchor", "voice_name": "新闻女声", "description": []},
                {"voice_id": "English_Graceful_Lady", "voice_name": "Graceful Lady", "description": "calm"},
            ],
            "base_resp": {"status_code": 0, "status_msg": "success"},
        })
        code, out, err = self.run_cli("voices", "--filter", "学姐", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)["data"]
        self.assertEqual(data["总数"], 1)
        self.assertEqual(fake.calls[0]["body"], {"voice_type": "system"})
        self.assertEqual(self.run_cli("voices", "--limit", "0")[0], 2)
        self.assertEqual(self.run_cli("voices", "--dry-run")[0], 2)

    def test_help_and_version(self):
        code, out, _ = self.run_cli("--version")
        self.assertEqual(code, 0)
        self.assertIn("0.3.0", out)
        for argv in (["--help"], ["speak", "--help"], ["batch", "--help"], ["voices", "--help"], ["check", "--help"]):
            code, out, _ = self.run_cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("usage", out.lower())
        self.assertEqual(self.run_cli("speak", "--text", "x", "--help")[0], 2)
        self.assertEqual(self.run_cli("speak", "--tone", "着床/(zhuo2)(chuang2)", "--help")[0], 2)
        self.assertEqual(self.run_cli("speak", "--bogus", "--help")[0], 2)
        self.assertEqual(self.run_cli("check", "--dry-run", "--help")[0], 2)
        self.assertEqual(self.run_cli("--version", "speak")[0], 2)
        self.assertEqual(self.run_cli()[0], 2)

    def test_check_dry_run_and_online_never_leak_key(self):
        fake = self.api()
        # 1. --dry-run 有密钥时不联网、不泄露密钥
        code, out, err = self.run_cli("check", "--dry-run", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)["data"]
        self.assertEqual(data["连通状态"], "未联网（预演）")
        self.assertEqual(fake.calls, [])
        self.assertNotIn("test-key-123", out + err)

        # 2. 缺密钥时退出码 4 且不联网
        self.settings.clear()
        code, _, err = self.run_cli("check", "--dry-run")
        self.assertEqual(code, 4)
        self.assertIn("MINIMAX_API_KEY", err)
        self.assertEqual(fake.calls, [])

        # 3. 联网检查走零计费 get_voice 并核对默认音色
        self.settings["MINIMAX_API_KEY"] = "test-key-123"
        fake = self.api({
            "system_voice": [
                {"voice_id": "Chinese (Mandarin)_Gentle_Senior", "voice_name": "温柔学姐"},
                {"voice_id": "Chinese (Mandarin)_Wise_Women", "voice_name": "智慧女性"},
            ],
            "base_resp": {"status_code": 0, "status_msg": "success"},
        })
        code, out, err = self.run_cli("check", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)["data"]
        self.assertEqual(data["连通状态"], "正常")
        self.assertEqual(data["可用系统音色数"], 2)
        self.assertTrue(data["默认音色可用"])
        self.assertEqual(fake.calls[0]["url"], "https://api.minimax.cn/v1/get_voice")
        self.assertNotIn("test-key-123", out + err)

        # 4. 密钥无效报错 3 且不泄露密钥
        self.api(error_response(1004, "invalid api key"))
        code, out, err = self.run_cli("check")
        self.assertEqual(code, 3)
        self.assertIn("1004", err)
        self.assertNotIn("test-key-123", out + err)

    def test_speak_help_states_default_voice(self):
        _, out, _ = self.run_cli("speak", "--help")
        self.assertIn("Gentle_Senior", out)
        self.assertIn("温柔学姐", out)
        self.assertIn("--tone", out)


if __name__ == "__main__":
    unittest.main()
