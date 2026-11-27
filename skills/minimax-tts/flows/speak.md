# 直接合成

## 适用

- 参数已齐备的单句或批量合成、明确要求按默认参数快速试读一句，以及由上游编排 skill 或自动化脚本透传参数的直接调用。
- 不适用：
  - 用户给的是配音任务但还未给齐具体执行参数（无论是否给了音色名称、风格词或大概节奏），改走 [plan-and-speak.md](plan-and-speak.md)。
  - 用户只想查有哪些音色或核对 `voice_id`、暂不合成音频，改走 [voices.md](voices.md)。
  - 人声已合成完毕、需要后处理或配乐混音，改走 [post-process.md](post-process.md)。
  - 仅检查密钥配置与账号连通性，改走 [check-env.md](check-env.md)。

命令用 `uv run {scripts}/tts.py <命令> [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径以便在任意工作目录运行；脚本仅依赖 Python 3.10+ 标准库）。执行前须先确保目标输出目录已存在；所有命令只写新文件，绝不覆盖或删除已有文件。

## 1. 前置条件：密钥

读取顺序：进程环境变量 `MINIMAX_API_KEY` → Windows 用户级环境变量（`setx`）→ `~/.config/minimax/.env`。已有本地配置可直接使用，无需重复设置或复制密钥。配置支持单行 `KEY=value`、引号、`export` 和注释，不执行 shell 或展开变量。

以上来源都缺少密钥时，命令报环境缺失、退出码 `4`，并打印配置方法。此时把配置方法转告用户，等用户配置好后再执行：

1. 在 MiniMax 开放平台「账户管理 > 接口密钥」创建密钥：https://platform.minimax.cn/user-center/basic-information/interface-key
2. 设为环境变量 `MINIMAX_API_KEY`：
   - macOS（zsh）：在 `~/.zshrc` 末尾加一行 `export MINIMAX_API_KEY="你的密钥"`，然后执行 `source ~/.zshrc`。
   - Windows：在终端执行 `setx MINIMAX_API_KEY "你的密钥"`。
3. 也可由用户在 `~/.config/minimax/.env` 配置 `MINIMAX_API_KEY`（不要提交到仓库，macOS 建议权限 `600`）。
4. 可选：用 `MINIMAX_API_BASE` 指定接口地址，默认 `https://api.minimax.cn`。

不要替用户设置密钥，也不要让用户把密钥贴进对话。

## 2. 选命令

| 要做的事 | 命令 |
| --- | --- |
| 合成一句台词或一整段旁白，得到一个文件 | `speak` |
| 台词文件每行一句（`--lines` 统一参数）或逐句规格文件（`--spec` 每句参数独立），批量合成并输出清单 | `batch` |

## 3. 合成前确认

真实合成前，以下各项要么来自用户，要么用默认值并告知用户：

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| 音色 `--voice` | `Chinese (Mandarin)_Gentle_Senior`（温柔学姐） | 需传准确 `voice_id`，只知道别名时先转 [voices.md](voices.md) 查出 ID |
| 模型 `--model` | `speech-2.8-hd` | 要用 `whisper` 或 `fluent` 情绪时须换成 `speech-2.6-hd` |
| 语速 `--speed` | `1.0` | `0.5` 到 `2` |
| 情绪 `--emotion` | 不传，由模型按文本判断 | `happy`、`sad`、`angry`、`fearful`、`disgusted`、`surprised`、`calm`、`fluent`、`whisper` |
| 多音字 `--tone` / `--tone-file` | 不传 | 格式 `原文/读法`，如 `着床/(zhuo2)(chuang2)`，`--tone` 可重复传入 |
| 句内停顿 | 写在文本内 | 用 `<#0.4#>` 插入停顿（`0.01–99.99` 秒，不可连续叠加） |
| 格式 | 由输出扩展名或 `--format` 决定 | `.wav`、`.mp3`、`.flac`，需要继续做后处理混音（[post-process.md](post-process.md)）或交给 `$media-tools` 时用 `.wav` |

其余可选参数：
- `--vol`：音量，大于 `0` 且不超过 `10`，默认 `1.0`。
- `--pitch`：音调，`-12` 到 `12` 的整数，默认 `0`。
- `--language`：语种增强（如 `Chinese`、`English`），默认 `auto`。
- `--sample-rate`：采样率（`8000`、`16000`、`22050`、`24000`、`32000`、`44100`），默认 `44100`。

参数不确定时先加 `--dry-run`。它只检查参数、停顿标记、发音规则和输出路径，不调用接口、不需要密钥、不写文件。

`--dry-run` 显示的字符数是文本长度，计费以合成后接口返回的「计费字符数」为准（中文文本通常接近文本长度的两倍）。

## 4. speak

```bash
uv run {scripts}/tts.py speak --text "{台词}" --output {输出.wav}
uv run {scripts}/tts.py speak --text-file {文本.txt} --output {输出.wav} --speed 0.95 --tone "着床/(zhuo2)(chuang2)"
```

- `--text` 和 `--text-file` 二选一。`--text-file` 整份作为一次合成，必须是 UTF-8。
- 文本须少于 `10000` 个字符，更长文本拆成多句后用 `batch`。
- 成功后输出时长、`字/秒`、计费字符数和输出路径。

## 5. batch

### 按纯文本统一参数批量（`--lines`）

```bash
uv run {scripts}/tts.py batch --lines {台词.txt} --out-dir {已存在的目录} --prefix {前缀}
```

- 台词文件 UTF-8，每行一句，空行和 `#` 开头的行跳过。

### 按逐句规格文件批量（`--spec`）

```bash
uv run {scripts}/tts.py batch --spec {规格.json或.jsonl} --out-dir {已存在的目录} --prefix {前缀}
```

- `--lines` 和 `--spec` 二选一。
- 支持两种格式：
  - `.json`：对象数组 `[{"text": "..."}]`，或含默认值的对象 `{"defaults": {...}, "tone": [...], "lines": [...]}`。
  - `.jsonl`：每行一个 JSON 对象，空行和 `#` 开头行跳过。
- 单句允许字段：`text`（必填）、`voice`、`model`、`speed`、`vol`、`pitch`、`emotion`（设为 `null` 或 `""` 可清空全局情绪）、`language`、`sample_rate`、`tone`（字符串数组）、`id`、`note`。
  - 出现未识别字段时整批直接拒绝。
- 参数优先级：`单句字段 > 命令行显式参数 > spec.defaults > 内置默认值`。
- 多音字规则按序合并去重。

### 共同行为

- 输出 `{前缀}-001.wav`、`{前缀}-002.wav` 及 `{前缀}-清单.json`（记录每句文本、文件名、时长、字数、字每秒、trace_id 及逐句参数）。`--format` 可设为 `wav`、`mp3` 或 `flac`。
- 整批开始前先检查全部句子参数与输出路径：
  - 任一输出或清单已存在时整批拒绝，一句都不合成，重做时换一个 `--prefix`。
- 中途某句失败时，报错写明第几句，已合成文件保留且清单里的「完成」记录完成到第几句：
  - 将剩余句子写入新文件并换新 `--prefix` 继续。

## 6. 出错时

| 退出码 | 含义 | 处理 |
| --- | --- | --- |
| `2` | 参数、规格、停顿标记或发音规则错误 | 按报错修正，`{命令} --help` 查用法 |
| `3` | 文件状态不满足或接口返回错误 | 输出已存在时换文件名或 `--prefix`，接口错误按报错建议处理 |
| `4` | 缺少密钥 | 按第 1 节请用户配置 |

- 限流（`1002`、`2045`）时命令自动退避重试，最多 5 次，不要在外层再套重试。
- 余额不足、密钥无效、音色不存在时，不要换参数反复调用，直接把报错转告用户。
- 报错里的 `trace_id` 原样转告用户，便于向 MiniMax 查询。

## 7. 交付

告知用户输出文件路径、各句时长与 `字/秒`，以及实际采用的音色、模型、语速和情绪。若用户需要继续做去静音、逐句响度统一、混响塑形或配乐混音，转入 [post-process.md](post-process.md) 执行。
