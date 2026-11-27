# 查与选音色

## 适用

- 用户只想知道有哪些音色可用、按性别或气质筛选系统音色、核对某个 `voice_id` 是否存在，或先挑选候选音色暂不合成音频。
- 不适用：
  - 用户已经给出台词并希望配出音频（即便还没选音色），或需要为多个候选音色生成试听样音对比，改走 [plan-and-speak.md](plan-and-speak.md)。
  - 用户已给齐音色与全部合成参数要直接出音频，改走 [speak.md](speak.md)。
  - 仅排查密钥配置与账号连通性，改走 [check-env.md](check-env.md)。

本透镜为只读查询流程，不写音频文件、不按合成字符计费。

## 第 1 步：先查本地已实测音色档案

在调用远端接口前，**必须先读取** [../catalog/voices/README.md](../catalog/voices/README.md)，优先确认本地是否已有经实测评估过的匹配音色，并打印一句审计说明：

```text
查音色档案 <命中/未命中>，依据：<用户提到的音色名、题材或筛选词>；下一步 <读取对应档案 / 查询系统音色接口>
```

- 读取本地档案无需接口密钥、不产生网络调用。
- 若用户点名询问已建档音色的特点或适用场景，按 `catalog/voices/README.md` 指向读取对应单份档案文件即可。
- 若用户想查看表外系统音色（如男声、播音、童声等）或核对某个 `voice_id` 是否在账号下可用，进入第 2 步。

## 第 2 步：查询 MiniMax 系统音色接口（按需）

命令用 `uv run {scripts}/tts.py voices [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径；脚本仅依赖 Python 3.10+ 标准库）。

```bash
uv run {scripts}/tts.py voices --filter {关键词} --limit 50
```

- `--filter`：按 `voice_id`、名称或说明筛选，例如 `Gentle`、`学姐`、`Male`、`新闻`。不传时返回前 `--limit` 条。
- `--limit`：最多显示条数，`1` 到 `500`，默认 `50`。
- `--json`：以 JSON 输出（包含 `总数`、`返回数` 与 `音色` 列表）。
- 每行输出格式：`voice_id | 名称 | 说明`。后续合成时须将 `voice_id` 原样传给 `--voice`。
- 本命令不支持 `--dry-run`，需要调用接口并读取 `MINIMAX_API_KEY`。

### 密钥与出错处理

密钥读取顺序：进程环境变量 `MINIMAX_API_KEY` → Windows 用户级环境变量（`setx`）→ `~/.config/minimax/.env`（可选 `MINIMAX_API_BASE`，默认 `https://api.minimax.cn`）。不替用户设置密钥，也不把真实密钥贴进命令、文件或回复。

| 退出码 | 含义 | 处理 |
| --- | --- | --- |
| `2` | 参数错误（如 `--limit` 越界或传了 `--dry-run`） | 按报错修正，用 `voices --help` 查用法 |
| `3` | 接口返回错误 | 密钥无效或无权限时直接把报错和 `trace_id` 转告用户，不反复重试 |
| `4` | 缺少密钥 | 将下方配置方法转告用户，配置好后再执行 |

缺少密钥时的配置方法：
1. 在 MiniMax 开放平台「账户管理 > 接口密钥」创建密钥：https://platform.minimax.cn/user-center/basic-information/interface-key
2. 设为环境变量 `MINIMAX_API_KEY`：
   - macOS（zsh）：在 `~/.zshrc` 末尾加 `export MINIMAX_API_KEY="你的密钥"`，再执行 `source ~/.zshrc`。
   - Windows：在终端执行 `setx MINIMAX_API_KEY "你的密钥"`。
3. 也可由用户在 `~/.config/minimax/.env` 中写入 `MINIMAX_API_KEY="你的密钥"`（不提交仓库，macOS 建议权限 `600`）。

限流（`1002`、`2045`）时脚本会自动退避重试最多 5 次，不要在外层再套重试。

## 第 3 步：分层交付与下一步衔接

向用户呈现结果时，必须把两类音色明确分开，防止混淆经验依据：

1. **已实测评估音色（来自本地 `catalog/voices/`）**
   - 列出 `voice_id`、别名与已验证过的题材范围。
2. **未评估系统音色（来自 `tts.py voices` 接口）**
   - 列出 `voice_id`、名称与官方说明。
   - 明确提示这些音色尚无本地实测调音参数，若选用需先按中性默认基准出样音试听。

交付末尾按需提示：选定音色后如要给台词配音，进入 [plan-and-speak.md](plan-and-speak.md) 制定调音策略与样音试听；如已确定全套合成参数，进入 [speak.md](speak.md) 直接执行。
