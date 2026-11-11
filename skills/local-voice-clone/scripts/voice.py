# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "mlx-audio==0.6.4",
#     "mlx",
#     "numpy",
# ]
# ///

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


log_prefix = "[localVoiceClone 本地声音克隆与合成]"

# 沿用已验证的 Qwen3-TTS Base 模型和音色资产格式。
model_id = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
default_model = Path.home() / ".mlx-serve" / "models" / model_id
sample_rate = 24000
speaker_size = 2048
speaker_key = "ref_spk_embedding"
voice_metadata = {
    "format": "qwen3-tts-speaker-embedding-v1",
    "model": model_id,
    "mode": "x_vector_only",
}


@contextmanager
def staged_output(destination: Path, overwrite: bool):
    # 完整写出后才发布文件，失败时保留已有产物。
    if not overwrite and (destination.exists() or destination.is_symlink()):
        raise FileExistsError(f"输出已存在 {destination}。可改用新路径或指定 --overwrite")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".voice-", dir=destination.parent) as directory:
        staged = Path(directory) / destination.name
        yield staged
        if overwrite:
            staged.replace(destination)
        else:
            os.link(staged, destination)


def load_local_model(model_dir: Path):
    # 在加载权重前确认本地目录和模型架构。
    config_file = model_dir.expanduser() / "config.json"
    if not config_file.is_file():
        raise FileNotFoundError(f"找不到本地模型配置 {config_file}。请通过 --model-dir 指定模型目录")
    config = json.loads(config_file.read_text(encoding="utf-8"))
    if (
        config.get("model_type") != "qwen3_tts"
        or config.get("tts_model_type") != "base"
        or config.get("tts_model_size") != "1b7"
        or config.get("tokenizer_type") != "qwen3_tts_tokenizer_12hz"
        or config.get("speaker_encoder_config", {}).get("enc_dim") != speaker_size
    ):
        raise ValueError(f"模型目录需要使用 Qwen3-TTS 12Hz 1.7B Base 权重 {config_file.parent}")

    import mlx.core as mx
    from mlx_audio.tts import load

    mx.set_default_device(mx.gpu)
    model = load(config_file.parent)
    if model.sample_rate != sample_rate:
        raise ValueError(f"模型采样率需为 {sample_rate} Hz")
    return model


def decode_reference(source: Path, start: float, duration: float | None, output: Path):
    # 从用户选定的范围解码单声道参考，保留原始音量。
    if not source.is_file():
        raise FileNotFoundError(f"找不到参考音视频 {source}")
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    if start:
        command += ["-ss", str(start)]
    command += ["-i", str(source), "-map", "0:a:0"]
    if duration is not None:
        command += ["-t", str(duration)]
    command += ["-ac", "1", "-ar", str(sample_rate), "-c:a", "pcm_s16le", str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"FFmpeg 提取音频失败。{result.stderr.strip()}")


def validate_vector(vector):
    import mlx.core as mx

    if (
        vector is None
        or vector.shape != (speaker_size,)
        or vector.dtype != mx.float32
        or not mx.all(mx.isfinite(vector)).item()
    ):
        raise ValueError(f"音色文件需要包含 {speaker_size} 维 float32 的 {speaker_key}")
    return vector


def extract_voice(args: argparse.Namespace, staged: Path) -> str:
    reference = staged.with_name("reference.wav")
    decode_reference(args.source.expanduser().absolute(), args.start, args.duration, reference)
    model = load_local_model(args.model_dir)

    import mlx.core as mx
    from mlx_audio.utils import load_audio

    # 说话人编码器只从这一段参考音频提取特征。
    samples = load_audio(str(reference), sample_rate=sample_rate)
    if samples.size < 1024 or not mx.any(samples != 0).item():
        raise ValueError("参考段太短或没有有效采样，请检查选段时间和音轨")
    embedding = model.extract_speaker_embedding(samples, sr=sample_rate)
    vector = validate_vector(embedding[0].astype(mx.float32))
    mx.save_safetensors(staged, {speaker_key: vector}, metadata=voice_metadata)
    tensors, metadata = mx.load(staged, format="safetensors", return_metadata=True)
    if metadata != voice_metadata or not mx.array_equal(tensors[speaker_key], vector).item():
        raise RuntimeError("保存后的音色文件校验失败")
    return f"已从 {samples.size / sample_rate:.2f} 秒参考音频提取音色"


def synthesize(args: argparse.Namespace, staged: Path) -> str:
    voice = args.voice.expanduser()
    if not voice.is_file():
        raise FileNotFoundError(f"找不到音色文件 {voice}")
    model = load_local_model(args.model_dir)

    import mlx.core as mx
    import numpy as np
    from mlx_audio.audio_io import write

    # 合成前核对资产类型和模型，并从磁盘读取已提取的向量。
    tensors, metadata = mx.load(voice, format="safetensors", return_metadata=True)
    if not metadata or any(metadata.get(key) != value for key, value in voice_metadata.items()):
        raise ValueError("音色文件与本技能使用的 Qwen3-TTS Base 资产格式不匹配")
    vector = validate_vector(tensors.get(speaker_key))

    # MLX Audio 0.6.4 会把数组原样传给说话人特征入口。仅在当前模型实例复用向量。
    vector_used = False

    def use_saved_embedding(value):
        nonlocal vector_used
        if value is not vector:
            raise RuntimeError("模型未将音色向量原样传到合成入口")
        vector_used = True
        return vector[None, :]

    model.extract_speaker_embedding = use_saved_embedding
    mx.random.seed(args.seed)

    # 按模型的规则解析实际生效的上限，包含权重自带的生成配置。
    max_tokens = model._resolve_generation_options(
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        top_k=None,
        top_p=None,
        repetition_penalty=None,
    )["max_tokens"]
    parts = []
    for part in model.generate(
        text=args.text,
        ref_audio=vector,
        lang_code=args.language,
        temperature=args.temperature,
        max_tokens=max_tokens,
    ):
        # 达到上限时模型还未生成结束标记，整条音频按合成失败处理。
        if part.token_count >= max_tokens:
            raise RuntimeError(
                f"第 {part.segment_idx + 1} 段达到 {max_tokens} 个 token 的生成上限，"
                "可能被截断。请提高 --max-tokens 或拆成短句后重试"
            )
        if part.sample_rate != sample_rate:
            raise RuntimeError(f"生成音频采样率需为 {sample_rate} Hz")
        parts.append(np.asarray(part.audio.astype(mx.float32)).reshape(-1))
    if not vector_used or not parts:
        raise RuntimeError("未能从保存的音色向量生成语音")
    audio = np.concatenate(parts)
    if not audio.size or not np.isfinite(audio).all() or not np.any(audio):
        raise RuntimeError("合成结果为空、静音或包含无效采样")
    write(staged, audio, sample_rate)
    return f"已生成 {audio.size / sample_rate:.2f} 秒语音"


def nonnegative_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("请输入有限的非负数")
    return number


def main() -> int:
    parser = argparse.ArgumentParser(description="在本机提取可复用音色并合成台词")
    parser.add_argument("--model-dir", type=Path, default=default_model, help="本地 Qwen3-TTS Base 权重目录")
    parser.add_argument("--overwrite", action="store_true", help="覆盖指定的输出文件")
    commands = parser.add_subparsers(dest="command", required=True)

    extract_parser = commands.add_parser("extract", help="从参考音频或视频导出音色")
    extract_parser.add_argument("source", type=Path, help="参考音频或视频路径")
    extract_parser.add_argument("output", type=Path, help="输出 .safetensors 音色文件")
    extract_parser.add_argument("--start", type=nonnegative_number, default=0.0, help="参考段起点秒数")
    extract_parser.add_argument("--duration", type=nonnegative_number, help="参考段长度秒数")
    extract_parser.set_defaults(action=extract_voice, suffix=".safetensors")

    synth_parser = commands.add_parser("synthesize", help="载入已保存的音色合成台词")
    synth_parser.add_argument("voice", type=Path, help="已提取的 .safetensors 音色文件")
    synth_parser.add_argument("text", help="需要合成的台词")
    synth_parser.add_argument("output", type=Path, help="输出 WAV 文件")
    synth_parser.add_argument("--language", default="auto", help="语言，例如 chinese")
    synth_parser.add_argument("--seed", type=int, default=0, help="采样种子")
    synth_parser.add_argument("--temperature", type=nonnegative_number, default=0.65, help="采样温度")
    synth_parser.add_argument("--max-tokens", type=int, help="每段最大生成 token 数")
    synth_parser.set_defaults(action=synthesize, suffix=".wav")

    args = parser.parse_args()
    output = args.output.expanduser().absolute()
    if output.suffix.lower() != args.suffix:
        parser.error(f"输出文件扩展名应为 {args.suffix}")
    if args.command == "extract" and args.duration == 0:
        parser.error("参考段长度需要大于 0")
    if args.command == "synthesize" and (
        not args.text.strip() or args.seed < 0 or (args.max_tokens is not None and args.max_tokens <= 0)
    ):
        parser.error("请提供有效台词、非负种子及大于 0 的 token 上限")

    # 推理只使用本地权重。
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        with staged_output(output, args.overwrite) as staged:
            detail = args.action(args, staged)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(log_prefix, error, file=sys.stderr)
        return 1
    print(log_prefix, detail, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
