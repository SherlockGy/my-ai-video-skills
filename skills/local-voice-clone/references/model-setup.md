# 本机环境与权重恢复

音色提取和台词合成在本机 Apple Silicon（arm64）、macOS 27.2、Python 3.12.16、MLX Audio 0.6.4 和 MLX 0.32.4 上实跑。工作区的 `tools/mlx-env` 提供 Python 环境和 Hugging Face CLI，截取参考音频使用 FFmpeg。

## 恢复权重

默认模型目录已有完整权重时直接复用。需要恢复时，在包含 `tools/mlx-env` 的工作区根目录执行以下命令。下载需要访问 Hugging Face，模型就位后按技能说明离线提取和合成。 [核对过的权重版本](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16/tree/a6eb4f68e4b056f1215157bb696209bc82a6db48)

```sh
# 复用本机环境，按默认模型目录恢复完整权重。
voice_env="$PWD/tools/mlx-env"
voice_model_id='mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16'
voice_model_dir="$HOME/.mlx-serve/models/$voice_model_id"

VIRTUAL_ENV="$voice_env" uv run --no-cache --offline --active --no-project \
  hf download "$voice_model_id" \
  --revision a6eb4f68e4b056f1215157bb696209bc82a6db48 \
  --local-dir "$voice_model_dir"
```

下载整份快照，保留 `speech_tokenizer/` 子目录。核对模型根目录的 `config.json`、`model.safetensors` 和 `speech_tokenizer/` 中的 `config.json`、`model.safetensors`。可给下载命令加 `--dry-run` 查看文件清单和待下载大小。
