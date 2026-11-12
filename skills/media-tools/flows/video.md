# 视频

命令用 `uv run {scripts}/media.py video <命令> [参数]` 执行，`{scripts}` 指本 skill 的 `scripts` 目录。

前置条件：ffmpeg 和 ffprobe 都在 PATH 中。缺少时命令报环境缺失、退出码 4，请用户安装完整的 FFmpeg，不要改用别的方式读取视频信息。

通用规则：

- 输出必须是还不存在的 `.mp4`、`.mov` 或 `.mkv` 文件。
- 写文件的命令都可以加 `--dry-run` 先检查。加 `--json` 输出固定结构。
- 裁切和拼接都重新编码：画面 H.264、CRF 12，声音 AAC 192k。这样才能按帧精确，代价是比直接复制慢。
- 结果先写在临时位置，用 ffprobe 重新数帧，帧数与预期一致才移到输出位置；不一致时不写出结果并报错。
- 帧号从 0 起。

## 选命令

| 要做的事 | 命令 |
| --- | --- |
| 查宽高、帧率、准确帧数、时长、有无音轨 | `video info` |
| 按帧号裁出一段 | `video trim` |
| 按顺序拼接几段 | `video concat` |

## video info

```bash
uv run {scripts}/media.py video info --input {视频}
```

帧数是逐帧解码数出来的准确值，长视频会慢一些。

## video trim

按帧号裁切，起止帧都包含在内，画面和声音一起裁。

```bash
uv run {scripts}/media.py video trim --input {视频} --output {输出} --start-frame {起} --end-frame {止}
```

- 结束帧超出视频范围时拒绝，先用 `video info` 看帧数。
- 输出里给出保留的帧数、秒数和对应的起止秒。

## video concat

按 `--input` 给出的顺序拼接，至少 2 段。

```bash
uv run {scripts}/media.py video concat --input {第1段} --input {第2段} ... --output {输出}
```

- 各段的宽高和帧率必须相同，不同时拒绝并指出是哪一段。
- 音轨要么各段都有，要么都没有。混着时拒绝。
- 每段的声音按该段画面长度对齐：短了补静音，长了截掉多出的部分，后面各段不会错位。相差超过 1 帧的段会在输出里列出。
- 写出后核验总帧数，并核验声音与画面等长。
- 拼接点直接相接，不加转场。
