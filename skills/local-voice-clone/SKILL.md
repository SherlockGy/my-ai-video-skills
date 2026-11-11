---
name: local-voice-clone
description: "在本机用参考音频或视频提取可复用的角色音色，或载入已保存的音色合成台词。适用于本地声音克隆、角色配音、音色资产导出，以及原片与合成的同句试听对照。"
---

# 本地声音克隆与合成

## 选择入口

- 已有兼容音色文件时，用 `synthesize` 直接载入音色，输入目标台词，输出 24 kHz 单声道 WAV。每个角色可以使用自己的一份音色文件生成多句台词。
- 只有参考录音或视频时，用 `extract` 导出音色。已有干净的单人录音可直接使用。从长素材选段时，优先找连续、清楚、没有重叠对白的几秒，通常可先试 3–8 秒。通过字幕、口型或转写确认说话人和边界。
- 用户要验证音色时，用已导出的文件合成一句。用户要和原片对比时，从同一说话人的原声里选一句，优先选未用于提取的台词，并把原声与合成分别交付试听。 [同句核对方法](references/compare.md)

## 本地运行

脚本位于 [scripts/voice.py](scripts/voice.py)。已在 Apple Silicon 上用 MLX Audio 0.6.4 和 `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` 验证。提取需要 FFmpeg。默认从 `$HOME/.mlx-serve/models/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` 读权重。同一份权重放在其他位置时，在子命令前加 `--model-dir` 指定实际目录。

优先复用包含脚本依赖的 Python 环境。工作区已有 `tools/mlx-env` 时可先检查这个环境。将 `voice_env` 设为环境根目录，`voice_script` 设为技能脚本的绝对路径，其余变量用本次任务的输入和输出。

```sh
# 从选定时间段提取音色。已裁好的参考录音可以省略起点和长度。
VIRTUAL_ENV="$voice_env" uv run --no-cache --offline --active --no-project python "$voice_script" \
  extract "$reference" "$voice_asset" --start "$start_seconds" --duration "$duration_seconds"

# 用保存好的音色生成台词。
VIRTUAL_ENV="$voice_env" uv run --no-cache --offline --active --no-project python "$voice_script" \
  synthesize "$voice_asset" "$dialogue" "$audition_wav" --language chinese
```

复用已有环境的命令通过 `--no-cache` 使用临时缓存。需要由 uv 建立脚本环境时，使用 `uv run "$voice_script"` 加相同的参数，依赖声明在脚本头部。默认缓存目录不可写时，可指定可写的 `UV_CACHE_DIR`。模型加载使用本地权重。

在 Codex 沙箱中遇到 `No Metal device available` 时，用可访问 Metal 的执行方式运行同一条离线命令。若当前权限模式支持，可在 `exec_command` 中用 `sandbox_permissions=require_escalated` 重试。也可在本机终端执行。

合成语言默认自动判断，中文对白可明确指定 `--language chinese`。默认采样温度为 0.65，种子为 0。需要复现或调整时记录实际台词、种子、温度和 `--max-tokens`。生成前检查输出路径，覆盖已有文件时在子命令前加 `--overwrite`。

任一段触及实际生效的生成上限时，脚本会报错。按提示提高 `--max-tokens` 或拆成短句后重试。

## 交付

音色资产为 `.safetensors`，包含 `ref_spk_embedding` 和模型信息，可在后续合成时直接读取。WAV 用于试听、参考录音或作为视频的配音音轨。音色向量固定说话人特征，语速、停顿和情绪随台词和采样变化。

交付时给出实际的音色资产、生成台词和音频路径。参考片段来自长素材时，记录起点和长度。需要判断接近程度时，以同句试听为准，说明原片背景声和表演节奏可能造成的差异。
