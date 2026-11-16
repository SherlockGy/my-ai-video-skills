# 合成

命令用 `uv run {scripts}/tts.py <命令> [参数]` 执行，`{scripts}` 指本 skill 的 `scripts` 目录。脚本只依赖 Python 标准库。

## 1. 前置条件：密钥

读取顺序：进程环境变量 `MINIMAX_API_KEY` → Windows 用户级环境变量（`setx`）→ `~/.config/minimax/.env`。已有本地配置文件可直接使用，无需重新配置或复制密钥。配置支持单行 `KEY=value`、引号、`export` 和注释，不执行 shell 或展开变量。

以上来源都缺少密钥时，命令报环境缺失、退出码 4，并打印配置方法。此时把这段配置方法转告用户，等用户配置好后再执行：

1. 在 MiniMax 开放平台「账户管理 > 接口密钥」创建密钥：https://platform.minimax.cn/user-center/basic-information/interface-key
2. 设为环境变量 `MINIMAX_API_KEY`：
   - macOS（zsh）：在 `~/.zshrc` 末尾加一行 `export MINIMAX_API_KEY="你的密钥"`，然后执行 `source ~/.zshrc`。
   - Windows：在终端执行 `setx MINIMAX_API_KEY "你的密钥"`。
3. 也可由用户在 `~/.config/minimax/.env` 配置 `MINIMAX_API_KEY`（不要提交到仓库；macOS 建议权限 `600`）。
4. 可选：用 `MINIMAX_API_BASE` 指定接口地址，默认 `https://api.minimax.cn`。

不要替用户设置密钥，也不要让用户把密钥贴进对话。

## 2. 选命令

| 要做的事 | 命令 |
| --- | --- |
| 合成一句台词或一整段旁白，得到一个文件 | `speak` |
| 台词文件里一行一句，逐句得到编号文件和时长清单 | `batch` |
| 查音色 ID，或确认某个音色是否可用 | `voices` |

## 3. 合成前确认

真实合成前，以下各项要么来自用户，要么用默认值并告诉用户：

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| 音色 `--voice` | `Chinese (Mandarin)_Gentle_Senior`，温柔学姐 | 用户只说了音色名称时，先用 `voices --filter` 查到 ID |
| 模型 `--model` | `speech-2.8-hd` | 要用 `whisper`、`fluent` 情绪时换成 `speech-2.6-hd` |
| 语速 `--speed` | 1.0 | 0.5 到 2。旁白常用 0.9 |
| 情绪 `--emotion` | 不给，由模型按文本判断 | happy、sad、angry、fearful、disgusted、surprised、calm、fluent、whisper |
| 格式 | 由输出扩展名决定 | `.wav`、`.mp3`、`.flac`。给其他工具做输入时用 `.wav` |

其余参数：`--vol` 音量（大于 0、不超过 10，默认 1.0），`--pitch` 音调（-12 到 12，默认 0），`--language` 语种增强（默认 auto），`--sample-rate` 采样率（默认 44100）。

参数不确定时先加 `--dry-run`。它只检查参数和输出路径，不调用接口、不需要密钥、不写文件。

`--dry-run` 显示的字符数是文本长度，不是计费字符数。计费以合成后输出的「计费字符数」为准，中文文本大约是文本长度的两倍。

## 4. speak

```bash
uv run {scripts}/tts.py speak --text "{台词}" --output {输出.wav}
uv run {scripts}/tts.py speak --text-file {文本.txt} --output {输出.wav} --speed 0.9
```

- `--text` 和 `--text-file` 二选一。`--text-file` 的整份内容作为一次合成，必须是 UTF-8。
- 文本少于 10000 个字符。更长的文本拆成多行后用 `batch`。
- 成功后输出时长、计费字符数和输出路径。

## 5. batch

```bash
uv run {scripts}/tts.py batch --lines {台词.txt} --out-dir {已存在的目录} --prefix {前缀}
```

- 台词文件每行一句，空行和 `#` 开头的行跳过。
- 输出 `{前缀}-001.wav`、`{前缀}-002.wav` 这样的文件，以及 `{前缀}-清单.json`。清单记录每句的文本、文件名、时长和 trace_id。`--format` 可改为 mp3 或 flac。
- 任何一个输出文件或清单已存在时，整批拒绝，一句都不合成。重做时换一个 `--prefix`。
- 中途某句失败时，报错写明是第几句，已合成的文件保留，清单里的「完成」记录完成到第几句。把剩下的句子放进新的台词文件，换一个前缀接着合成。

## 6. voices

```bash
uv run {scripts}/tts.py voices --filter {关键词} --limit 50
```

- `--filter` 按 voice_id、名称或说明筛选，例如 `Gentle` 或 `学姐`。
- 每行输出 `voice_id | 名称 | 说明`。合成时把 voice_id 原样传给 `--voice`。
- 这条命令会调用接口，同样需要密钥。

## 7. 出错时

| 退出码 | 含义 | 处理 |
| --- | --- | --- |
| 2 | 参数错误 | 按报错改参数，`{命令} --help` 查用法 |
| 3 | 文件状态不满足，或接口返回错误 | 输出已存在时换文件名；接口错误按报错里的建议处理 |
| 4 | 缺少密钥 | 按第 1 节请用户配置 |

- 限流时命令自动等待并重试，最多 5 次，不要自己再套一层重试。
- 余额不足、密钥无效、音色不存在时，不要换参数反复调用，把报错转告用户。
- 报错里的 trace_id 原样转告用户，方便向 MiniMax 查询。

## 8. 交付

告诉用户输出文件路径、每个文件的时长，以及用了哪个音色、模型和语速。用户需要统一响度时，用 `$media-tools` 的 `audio loudnorm` 处理，输出新文件。
