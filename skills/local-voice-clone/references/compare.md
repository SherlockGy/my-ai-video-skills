# 原声与合成同句对照

1. 从画面、字幕或本地转写核对角色和台词。截一条完整发声，留出短边界，避开前后其他说话人的声音。优先选未参与提取的台词。
2. 合成时沿用已经保存的音色文件。输入同一句话。如果文字中的逗号让语音多出明显停顿，可试一次自然断句，记录最终实际输入。
3. 对比完整台词、时长、停顿、音高和语气。原声通常有混音，合成试听保留干声。给用户两个标明来源的播放器，便于反复切换。

## 截取原声

将 `comparison_start` 和 `comparison_duration` 设为实际选段的起点和长度，单位为秒。

```sh
ffmpeg -nostdin -hide_banner -loglevel error -ss "$comparison_start" -i "$reference" \
  -t "$comparison_duration" -map 0:a:0 -ac 1 -ar 24000 -c:a pcm_s16le "$original_wav"
```

可用 `ffprobe` 核对音频流的时长、采样率和声道数。

```sh
ffprobe -v error -show_entries stream=duration,sample_rate,channels -of compact "$audition_wav"
```

## 按需本地核字

机器已有本地 Qwen3-ASR 权重时，可用同一个 MLX Audio 环境转写两段。将 `asr_model` 设为本地模型目录，将语言设为实际台词的语言。字幕负责确认「它」「他」这类同音字的书写，转写用于检查漏字、重复和错读。

```sh
for clip in "$original_wav" "$audition_wav"; do
  printf '%s\n' "$clip"
  VIRTUAL_ENV="$voice_env" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    uv run --no-cache --offline --active --no-project python -m mlx_audio.stt.generate \
    --model "$asr_model" --audio "$clip" --output-path - --language Chinese --max-tokens 192
done
```

如已计算说话人特征的余弦相似度，可用它辅助比较多个候选，实际音色和表演接近程度交给用户听同一句判断。
