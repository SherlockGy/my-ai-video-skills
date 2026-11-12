# 音频

命令用 `uv run {scripts}/media.py audio <命令> [参数]` 执行，`{scripts}` 指本 skill 的 `scripts` 目录。

前置条件：ffmpeg 和 ffprobe 都在 PATH 中。缺少时命令报环境缺失、退出码 4，请用户安装完整的 FFmpeg。

通用规则：

- 输入可以是音频文件，也可以是带音轨的视频，命令只处理其中的音轨。
- 输出必须是还不存在的 `.wav`、`.flac`、`.mp3` 或 `.m4a` 文件。需要无损时用 `.wav` 或 `.flac`。
- 写文件的命令都可以加 `--dry-run` 先检查。加 `--json` 输出固定结构。
- 结果先写在临时位置并核验，通过才移到输出位置。

## 选命令

| 要做的事 | 命令 |
| --- | --- |
| 查时长、采样率、声道、综合响度 | `audio info` |
| 按秒截取一段 | `audio cut` |
| 统一到目标响度 | `audio loudnorm` |

## audio info

```bash
uv run {scripts}/media.py audio info --input {音频}
```

综合响度单位是 LUFS，真峰值单位是 dBTP。

## audio cut

```bash
uv run {scripts}/media.py audio cut --input {音频} --output {输出} --start {起点秒} --duration {长度秒}
```

- 截取范围超出音频长度时拒绝。
- 写出后核验时长，与要求相差超过 0.05 秒时不写出结果。

## audio loudnorm

```bash
uv run {scripts}/media.py audio loudnorm --input {音频} --output {输出} [--target -16]
```

- `--target` 是目标综合响度，-40 到 -5 LUFS，默认 -16。
- 输出里报告处理前后的响度。很短或很安静的音频处理后可能与目标相差超过 1.5 LUFS，命令会提示。
- 比对两段声音的音色前，先把两段统一到同一响度再听。
