# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""MiniMax 语音合成命令行工具：单句合成、按行批量合成、查询系统音色。

用法：uv run {skill目录}/scripts/tts.py <命令> [参数]
只依赖 Python 标准库。接口文档：https://platform.minimax.cn/docs/api-reference/speech-t2a-http
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import shlex
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

__version__ = "0.1.0"
PROG = "tts.py"
LOG = "[tts.py MiniMax 配音]"

DEFAULT_BASE = "https://api.minimax.cn"
DEFAULT_MODEL = "speech-2.8-hd"
DEFAULT_VOICE = "Chinese (Mandarin)_Gentle_Senior"  # 温柔学姐
MODELS = ("speech-2.8-hd", "speech-2.8-turbo", "speech-2.6-hd", "speech-2.6-turbo",
          "speech-02-hd", "speech-02-turbo", "speech-01-hd", "speech-01-turbo")
EMOTIONS = ("happy", "sad", "angry", "fearful", "disgusted", "surprised", "calm", "fluent", "whisper")
SAMPLE_RATES = (8000, 16000, 22050, 24000, 32000, 44100)
FORMATS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac"}
MAX_TEXT = 9999  # 接口要求小于 10000 字符
RETRY_CODES = {1002: "请求频率超限", 2045: "请求频率增长超限"}
MAX_ATTEMPTS = 5

# 常见错误码的处理建议，来自官方错误码表
ERROR_HINTS = {
    1004: "密钥无效或不匹配，请检查 MINIMAX_API_KEY",
    2049: "密钥无效，请检查 MINIMAX_API_KEY",
    1008: "账户余额不足",
    2053: "积分不足",
    2067: "套餐额度已用完，且未开启积分自动消耗",
    1026: "输入文本涉及敏感内容",
    1042: "文本里不可见或非法字符超过 10%",
    2013: "请求参数错误",
    2014: "输入文本为空",
    2022: "模型不存在或无权使用",
    2042: "无权使用这个音色",
    2043: "这个模型不支持该音色",
    2054: "音色 ID 不存在，用 voices 命令查可用音色",
    2061: "当前套餐不支持该模型",
}

KEY_HELP = """没有找到 MiniMax 密钥。配置方法：

1. 在 MiniMax 开放平台「账户管理 > 接口密钥」创建密钥：
   https://platform.minimax.cn/user-center/basic-information/interface-key
2. 设为环境变量 MINIMAX_API_KEY：
   - macOS（zsh）：在 ~/.zshrc 末尾加一行 export MINIMAX_API_KEY="你的密钥"，然后执行 source ~/.zshrc
   - Windows：在终端执行 setx MINIMAX_API_KEY "你的密钥"。本工具会直接读取用户级环境变量，不用重启终端
3. 可选：MINIMAX_API_BASE 指定接口地址，默认 https://api.minimax.cn。华北地区可用 https://api-bj.minimaxi.com
4. 也支持用户已有的 ~/.config/minimax/.env（MINIMAX_API_KEY=...）；按上述环境变量优先读取
   配置文件保存在用户目录，macOS 建议权限 600。不要把真实密钥写进仓库、命令或回复"""


class TtsError(Exception):
    exit_code = 1


class UsageError(TtsError):
    exit_code = 2


class ApiError(TtsError):
    exit_code = 3


class StateError(TtsError):
    """文件状态不满足：输出已存在、输入不存在、目录不存在。"""

    exit_code = 3


class EnvError(TtsError):
    exit_code = 4


# ---------- 配置与传输 ----------


def read_local_setting(name: str) -> str | None:
    """读取固定用户配置文件的单行字面值，不执行 shell、不展开变量。"""
    if name not in {"MINIMAX_API_KEY", "MINIMAX_API_BASE"}:
        return None
    path = Path.home() / ".config" / "minimax" / ".env"
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise EnvError("无法读取 ~/.config/minimax/.env，请检查文件权限和 UTF-8 编码") from None
    result = None
    for line in lines:
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*)$", line)
        if not match or match[1] != name:
            continue
        try:
            values = shlex.split(match[2], comments=True, posix=True)
        except ValueError:
            raise EnvError("~/.config/minimax/.env 配置格式错误：请使用单行字面值") from None
        if len(values) > 1:
            raise EnvError("~/.config/minimax/.env 配置格式错误：包含空格的值需要引号")
        result = values[0].strip() if values else None
    return result or None


def read_setting(name: str) -> str | None:
    """进程环境 > Windows 用户环境 > ~/.config/minimax/.env。"""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = str(winreg.QueryValueEx(key, name)[0]).strip()
                if value:
                    return value
        except OSError:
            pass
    return read_local_setting(name)


def require_key() -> str:
    key = read_setting("MINIMAX_API_KEY")
    if not key:
        raise EnvError(KEY_HELP)
    return key


def api_base() -> str:
    return (read_setting("MINIMAX_API_BASE") or DEFAULT_BASE).rstrip("/")


def http_post(url: str, key: str, body: dict, timeout: int = 120) -> dict:
    """发一次 POST 请求。测试时整体替换这个函数，不访问网络。"""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        raise ApiError(f"接口返回 HTTP {error.code}：{detail}") from error
    except urllib.error.URLError as error:
        raise ApiError(f"无法连接 {url}：{error.reason}。检查网络和 MINIMAX_API_BASE") from error
    except json.JSONDecodeError as error:
        raise ApiError("接口返回的内容不是 JSON") from error
    except (TimeoutError, OSError) as error:
        # 读取响应时超时或连接被断开；请求可能已被接口受理并计费
        raise ApiError(f"等待接口响应时中断：{error}。请求可能已被受理并计费，确认后再重试") from error


SLEEP = time.sleep  # 测试时替换，避免真的等待


def call(path: str, body: dict) -> dict:
    """调用接口。限流时按 8、14、20、26 秒退避重试，最多 5 次；其他错误直接报出。"""
    key = require_key()
    url = api_base() + path
    retries = 0
    for attempt in range(MAX_ATTEMPTS):
        result = http_post(url, key, body)
        status = result.get("base_resp", {}) or {}
        code = status.get("status_code")
        if code in RETRY_CODES and attempt < MAX_ATTEMPTS - 1:
            retries += 1
            SLEEP(8 + attempt * 6)
            continue
        if code != 0:
            hint = ERROR_HINTS.get(code) or RETRY_CODES.get(code) or "见官方错误码表"
            trace = result.get("trace_id")
            raise ApiError(
                f"接口返回错误码 {code}：{status.get('status_msg')}。{hint}"
                + (f"。trace_id：{trace}" if trace else "")
                + (f"。已因限流重试 {retries} 次" if retries else "")
            )
        result["_retries"] = retries
        return result
    raise ApiError("重试后仍然失败")


# ---------- 参数校验 ----------


def check_voice_options(model, voice, speed, vol, pitch, emotion, sample_rate):
    if model not in MODELS:
        raise UsageError(f"--model 只能是 {'、'.join(MODELS)}")
    if not voice.strip():
        raise UsageError("--voice 不能为空")
    if not 0.5 <= speed <= 2:
        raise UsageError("--speed 必须在 0.5 到 2 之间")
    if not 0 < vol <= 10:
        raise UsageError("--vol 必须大于 0、不超过 10")
    if not -12 <= pitch <= 12:
        raise UsageError("--pitch 必须是 -12 到 12 的整数")
    if emotion is not None:
        if emotion not in EMOTIONS:
            raise UsageError(f"--emotion 只能是 {'、'.join(EMOTIONS)}")
        if emotion in ("fluent", "whisper") and not model.startswith("speech-2.6"):
            raise UsageError(f"--emotion {emotion} 只在 speech-2.6 系列模型上生效")
    if sample_rate not in SAMPLE_RATES:
        raise UsageError(f"--sample-rate 只能是 {'、'.join(map(str, SAMPLE_RATES))}")


def check_text(text: str, label: str = "文本") -> str:
    text = text.strip()
    if not text:
        raise UsageError(f"{label}不能为空")
    if len(text) > MAX_TEXT:
        raise UsageError(f"{label}有 {len(text)} 个字符，接口要求少于 10000 个字符，请拆开合成")
    return text


def check_output(path: str | Path) -> Path:
    path = Path(path)
    if path.suffix.lower() not in FORMATS:
        raise UsageError(f"输出文件「{path.name}」的扩展名只能是 {'、'.join(FORMATS)}")
    if path.exists():
        raise StateError(f"输出文件已存在，不覆盖：{path}")
    if not path.parent.is_dir():
        raise StateError(f"输出目录不存在：{path.parent}")
    return path


def build_body(text, output: Path, args) -> dict:
    voice = {"voice_id": args.voice, "speed": args.speed, "vol": args.vol, "pitch": args.pitch}
    if args.emotion:
        voice["emotion"] = args.emotion
    return {
        "model": args.model,
        "text": text,
        "stream": False,
        "voice_setting": voice,
        "audio_setting": {"sample_rate": args.sample_rate, "format": FORMATS[output.suffix.lower()], "channel": 1},
        "language_boost": args.language,
        "output_format": "hex",
    }


def synthesize(text: str, output: Path, args) -> dict:
    """合成一句并写出文件。先写系统临时目录里本次新建的文件，再移到目标位置。"""
    body = build_body(text, output, args)
    result = call("/v1/t2a_v2", body)
    audio_hex = (result.get("data") or {}).get("audio")
    if not audio_hex:
        raise ApiError(f"接口没有返回音频数据。trace_id：{result.get('trace_id')}")
    try:
        audio = bytes.fromhex(audio_hex)
    except ValueError as error:
        raise ApiError("接口返回的音频不是合法的 hex 编码") from error
    handle, temp_name = tempfile.mkstemp(prefix="tts-", suffix=output.suffix.lower())
    os.close(handle)
    temp = Path(temp_name)
    try:
        temp.write_bytes(audio)
        if output.exists():
            raise StateError(f"输出文件在合成过程中被创建，不覆盖：{output}")
        shutil.move(str(temp), str(output))
    finally:
        if temp.exists():
            temp.unlink()  # 只清理本次调用自己创建的临时文件
    extra = result.get("extra_info") or {}
    return {
        "输出": str(output),
        "时长秒": round(extra.get("audio_length", 0) / 1000, 3),
        "计费字符数": extra.get("usage_characters"),
        "采样率": extra.get("audio_sample_rate"),
        "trace_id": result.get("trace_id"),
        "限流重试次数": result.get("_retries", 0),
    }


# ---------- 命令 ----------


def cmd_speak(args):
    if (args.text is None) == (args.text_file is None):
        raise UsageError("--text 和 --text-file 必须给一个，且只能给一个")
    if args.text_file is not None:
        source = Path(args.text_file)
        if not source.is_file():
            raise StateError(f"找不到文本文件：{source}")
        raw = source.read_text(encoding="utf-8")
    else:
        raw = args.text
    text = check_text(raw)
    check_voice_options(args.model, args.voice, args.speed, args.vol, args.pitch, args.emotion, args.sample_rate)
    output = check_output(args.output)
    plan = {"音色": args.voice, "模型": args.model, "字符数": len(text), "输出": str(output)}
    if args.dry_run:
        return plan, [f"将用 {args.voice} 合成 {len(text)} 个字符，输出 {output}，没有调用接口"]
    require_key()
    result = synthesize(text, output, args)
    lines = [f"已合成 {result['时长秒']} 秒，计费 {result['计费字符数']} 字符，输出 {output}"]
    if result["限流重试次数"]:
        lines.append(f"说明：因限流重试了 {result['限流重试次数']} 次")
    return result, lines


def read_lines_file(path: Path) -> list[str]:
    """每行一句，空行和以 # 开头的行跳过。"""
    if not path.is_file():
        raise StateError(f"找不到台词文件：{path}")
    lines = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        lines.append(check_text(text, f"第 {number} 行"))
    if not lines:
        raise UsageError(f"台词文件里没有可合成的行：{path}")
    return lines


def cmd_batch(args):
    lines = read_lines_file(Path(args.lines))
    check_voice_options(args.model, args.voice, args.speed, args.vol, args.pitch, args.emotion, args.sample_rate)
    out_dir = Path(args.out_dir)
    if not out_dir.is_dir():
        raise StateError(f"输出目录不存在：{out_dir}")
    if not args.prefix or re.search(r"[\\/:*?\"<>|\s]", args.prefix):
        raise UsageError("--prefix 不能为空，也不能含空格或路径符号")
    ext = "." + args.format
    if ext not in FORMATS:
        raise UsageError(f"--format 只能是 {'、'.join(f[1:] for f in FORMATS)}")
    targets = [check_output(out_dir / f"{args.prefix}-{i:03d}{ext}") for i in range(1, len(lines) + 1)]
    manifest = check_output_manifest(out_dir / f"{args.prefix}-清单.json")
    plan = {"句数": len(lines), "总字符数": sum(map(len, lines)), "输出目录": str(out_dir), "清单": str(manifest)}
    if args.dry_run:
        return plan, [f"将合成 {len(lines)} 句，共 {plan['总字符数']} 个字符，没有调用接口"]
    require_key()
    progress = getattr(args, "progress", None) or sys.stderr
    records, done = [], []
    try:
        for index, (text, target) in enumerate(zip(lines, targets), 1):
            try:
                result = synthesize(text, target, args)
            except TtsError as error:
                # 标出失败的句子，已合成的文件保留，清单里记着完成到第几句
                error.args = (f"第 {index} 句「{text[:20]}」合成失败，前 {len(records)} 句已完成：{error}",)
                raise
            records.append({"序号": index, "文本": text, "文件": target.name, "时长秒": result["时长秒"], "trace_id": result["trace_id"]})
            done.append(f"  {target.name} {result['时长秒']} 秒 {text}")
            print(f"{LOG}[{index}/{len(lines)}] {result['时长秒']} 秒 {text}", file=progress, flush=True)
    finally:
        # 中途失败也把已合成的部分写进清单，便于从失败的那一句接着做
        payload = {"音色": args.voice, "模型": args.model, "语速": args.speed, "完成": len(records), "总数": len(lines), "句子": records}
        manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    total = round(sum(r["时长秒"] for r in records), 3)
    return {**plan, "合计秒数": total, "句子": records}, [f"已合成 {len(records)} 句，合计 {total} 秒，清单 {manifest.name}", *done]


def check_output_manifest(path: Path) -> Path:
    if path.exists():
        raise StateError(f"清单文件已存在，不覆盖：{path}。换一个 --prefix")
    return path


def cmd_voices(args):
    if not 1 <= args.limit <= 500:
        raise UsageError("--limit 必须在 1 到 500 之间")
    result = call("/v1/get_voice", {"voice_type": "system"})
    voices = []
    for item in result.get("system_voice") or []:
        description = item.get("description")
        if isinstance(description, list):
            description = "；".join(description)
        voices.append({"voice_id": item.get("voice_id"), "名称": item.get("voice_name"), "说明": description or ""})
    if args.filter:
        word = args.filter.lower()
        voices = [v for v in voices if word in " ".join(str(x) for x in v.values()).lower()]
    shown = voices[: args.limit]
    lines = [f"{v['voice_id']} | {v['名称']} | {v['说明']}" for v in shown]
    lines.append(f"共 {len(voices)} 个音色，显示 {len(shown)} 个" + ("，用 --limit 调大或 --filter 筛选" if len(voices) > len(shown) else ""))
    return {"总数": len(voices), "返回数": len(shown), "音色": shown}, lines


# ---------- 解析 ----------


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        seen = getattr(namespace, "_seen", set())
        if self.dest in seen:
            raise UsageError(f"参数 {option_string} 只能出现一次")
        seen.add(self.dest)
        namespace._seen = seen
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


class Flag(Once):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=False, **kwargs)


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        message = (message.replace("unrecognized arguments", "无法识别的参数").replace("invalid choice", "无效的选项")
                   .replace("expected one argument", "需要一个值")
                   .replace("invalid float value", "不是数字").replace("invalid int value", "不是整数").replace("argument", "参数"))
        raise UsageError(f"{message}。用 {self.prog} --help 查看用法")


def _voice_opts(p):
    p.add_argument("--voice", action=Once, default=DEFAULT_VOICE, help=f"音色 ID，默认 {DEFAULT_VOICE}（温柔学姐）")
    p.add_argument("--model", action=Once, default=DEFAULT_MODEL, help=f"模型，默认 {DEFAULT_MODEL}")
    p.add_argument("--speed", action=Once, type=float, default=1.0, help="语速 0.5 到 2，默认 1.0")
    p.add_argument("--vol", action=Once, type=float, default=1.0, help="音量，大于 0、不超过 10，默认 1.0")
    p.add_argument("--pitch", action=Once, type=int, default=0, help="音调 -12 到 12，默认 0")
    p.add_argument("--emotion", action=Once, help="情绪：" + "、".join(EMOTIONS) + "。不给时由模型按文本判断")
    p.add_argument("--language", action=Once, default="auto", help="语种增强，例如 Chinese、English，默认 auto")
    p.add_argument("--sample-rate", action=Once, type=int, default=44100, help="采样率，默认 44100")


def _common(p, dry=True):
    p.add_argument("-h", "--help", action=Flag, dest="help", help="显示本命令的用法")
    p.add_argument("--json", action=Flag, dest="json", help="以 JSON 输出")
    if dry:
        p.add_argument("--dry-run", action=Flag, dest="dry_run", help="只检查参数，不调用接口、不写文件")


def build_parser():
    root = Parser(prog=PROG, description="MiniMax 语音合成：单句、按行批量、查询音色。需要 MINIMAX_API_KEY（环境变量或 ~/.config/minimax/.env）。")
    root.add_argument("-h", "--help", action=Flag, dest="help", help="显示用法")
    root.add_argument("--version", action=Flag, dest="show_version", help="显示版本")
    sub = root.add_subparsers(dest="cmd", metavar="命令", parser_class=Parser)

    speak = sub.add_parser("speak", prog=f"{PROG} speak", help="合成一句或一段文本",
                           description="合成一句或一段文本，写出一个音频文件。",
                           epilog="必填：--output，以及 --text 和 --text-file 二选一。输出已存在时拒绝。")
    speak.add_argument("--text", action=Once, help="要合成的文本")
    speak.add_argument("--text-file", action=Once, help="UTF-8 文本文件，整份作为一次合成")
    speak.add_argument("--output", action=Once, help="输出文件 .wav、.mp3 或 .flac")
    _voice_opts(speak)
    _common(speak)

    batch = sub.add_parser("batch", prog=f"{PROG} batch", help="按行批量合成",
                           description="台词文件每行一句，逐句合成为 前缀-001.wav 这样的文件，并写出带时长的清单。",
                           epilog="必填：--lines、--out-dir、--prefix。任何一个输出已存在时整批拒绝。")
    batch.add_argument("--lines", action=Once, help="台词文件，UTF-8，每行一句，空行和 # 开头的行跳过")
    batch.add_argument("--out-dir", action=Once, help="输出目录，必须已存在")
    batch.add_argument("--prefix", action=Once, help="输出文件名前缀")
    batch.add_argument("--format", action=Once, default="wav", help="输出格式 wav、mp3、flac，默认 wav")
    _voice_opts(batch)
    _common(batch)

    voices = sub.add_parser("voices", prog=f"{PROG} voices", help="查询系统音色",
                            description="查询账号可用的系统音色。")
    voices.add_argument("--filter", action=Once, help="按 voice_id、名称或说明里的文字筛选，例如 Gentle 或 学姐")
    voices.add_argument("--limit", action=Once, type=int, default=50, help="最多显示几个，默认 50，最多 500")
    _common(voices, dry=False)
    return root, {"speak": (speak, cmd_speak, ("output",)), "batch": (batch, cmd_batch, ("lines", "out_dir", "prefix")),
                  "voices": (voices, cmd_voices, ())}


_CONTROL = {"help", "json", "dry_run", "show_version", "cmd", "_seen"}


def run(argv, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    as_json = "--json" in argv
    try:
        root, commands = build_parser()
        args = root.parse_args(argv)
        given = [d for d in getattr(args, "_seen", set()) if d not in _CONTROL]
        if args.show_version:
            if args.cmd or args.help:
                raise UsageError("--version 只能单独使用")
            print(f"{PROG} {__version__}", file=out)
            return 0
        if args.help or not args.cmd:
            if args.help and (given or getattr(args, "dry_run", False) or getattr(args, "json", False)):
                raise UsageError("--help 只能单独使用，不能和其他参数一起给出")
            if not args.help:
                raise UsageError(f"缺少命令。用 {PROG} --help 查看")
            print((commands[args.cmd][0] if args.cmd else root).format_help(), file=out)
            return 0
        parser, handler, required = commands[args.cmd]
        missing = [n for n in required if getattr(args, n, None) in (None, "")]
        if missing:
            raise UsageError("缺少必填参数：" + "、".join("--" + n.replace("_", "-") for n in missing))
        if not hasattr(args, "dry_run"):
            args.dry_run = False
        args.progress = err  # 批量合成的逐句进度写到错误输出流，不混进结果
        data, lines = handler(args)
        if as_json:
            print(json.dumps({"ok": True, "command": args.cmd, "dry_run": args.dry_run, "data": data}, ensure_ascii=False, indent=2), file=out)
        else:
            if args.dry_run:
                print("【预演，没有调用接口】", file=out)
            for line in lines:
                print(line, file=out)
        return 0
    except TtsError as error:
        if as_json:
            print(json.dumps({"ok": False, "error": {"type": type(error).__name__, "message": str(error)}}, ensure_ascii=False, indent=2), file=out)
        else:
            print(f"错误：{error}", file=err)
        return error.exit_code


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
