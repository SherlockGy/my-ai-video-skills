# 账号与连通性检查

## 适用

- 首次配置 `MINIMAX_API_KEY` 或切换节点地址 `MINIMAX_API_BASE`。
- 检查本机当前密钥读取来源、确认接口能否连通、确认默认音色是否在当前账号可用。
- 排查鉴权失败、余额或积分不足、套餐模型权限、网络超时或限流问题，不涉及真实业务台词配音。
- 不适用：
  - 实际合成业务配音，改走 [plan-and-speak.md](plan-and-speak.md) 或 [speak.md](speak.md)。
  - 浏览和挑选系统音色，改走 [voices.md](voices.md)。

命令用 `uv run {scripts}/tts.py <命令> [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径；脚本仅依赖 Python 3.10+ 标准库）。严禁在命令、文件或回复中打印、拼接或复制真实密钥原文。

## 第 1 步：离线检查本地配置（零网络、零计费）

先执行预演检查，确认密钥是否就绪、来自哪个位置，以及当前生效的接口地址：

```bash
uv run {scripts}/tts.py check --dry-run
```

- 密钥读取优先级：进程环境变量 `MINIMAX_API_KEY` → Windows 用户级环境变量（`setx`）→ `~/.config/minimax/.env`。
- 输出只显示配置来源名与接口地址，绝不回显密钥内容。
- 若报退出码 `4`（缺少密钥），把下方配置步骤转告用户，等用户配好后再继续，不要替用户写入密钥：
  1. 在 MiniMax 开放平台「账户管理 > 接口密钥」创建密钥：https://platform.minimax.cn/user-center/basic-information/interface-key
  2. 设为环境变量 `MINIMAX_API_KEY`：
     - macOS（zsh）：在 `~/.zshrc` 末尾加 `export MINIMAX_API_KEY="你的密钥"`，然后执行 `source ~/.zshrc`。
     - Windows：在终端执行 `setx MINIMAX_API_KEY "你的密钥"`（工具直接读取用户级注册表，无需重启终端）。
  3. 也可由用户在 `~/.config/minimax/.env` 写入 `MINIMAX_API_KEY="你的密钥"`（不提交仓库，macOS 建议权限 `600`）。
  4. 可选：用 `MINIMAX_API_BASE` 指定接口节点，默认 `https://api.minimax.cn`，华北地区可尝试 `https://api-bj.minimaxi.com`。

## 第 2 步：联网连通性探测（零合成字符计费）

本地配置就绪后，执行联网检查：

```bash
uv run {scripts}/tts.py check
```

- 该命令调用系统音色查询接口（`/v1/get_voice`），**不调用语音合成接口、不消耗合成字符额度**。
- 成功时返回：连通耗时（毫秒）、密钥来源、接口地址、账号下可用系统音色总数，以及默认音色 `Chinese (Mandarin)_Gentle_Senior` 是否可用。
- 需要机器可读结构时可追加 `--json`。

## 第 3 步：端到端合成权限验证（仅在需要时、须先告知计费）

第 2 步只能验证网络连通、密钥鉴权和系统音色列表权限，不能检测具体套餐是否开通某个合成模型（如 `speech-2.8-hd`、`speech-2.6-hd`）或账户合成余额是否充足。

仅当用户明确要求“实测出一段测试音频”或排查模型权限/余额问题时执行：

1. 先告知用户本次探测将消耗约 8–10 个计费字符，确认目标模型与临时输出文件路径（不覆盖已有文件）。
2. 先预演参数校验，再真实执行：
   ```bash
   uv run {scripts}/tts.py speak --text "测试连通。" --output {新测试文件.wav} --model {模型} --dry-run
   uv run {scripts}/tts.py speak --text "测试连通。" --output {新测试文件.wav} --model {模型}
   ```

## 常见异常诊断表

| 现象 / 退出码 / 错误码 | 原因判断 | 处理动作 |
| --- | --- | --- |
| 退出码 `4` | 未在进程环境、Windows 用户环境或 `~/.config/minimax/.env` 找到密钥，或 `.env` 格式非法 | 按第 1 步指引用户配置或检查 `.env` 单行字面值格式 |
| 退出码 `3`，错误码 `1004` / `2049` | 密钥无效或与当前节点（国内站 / 国际站）不匹配 | 核对密钥归属站点与 `MINIMAX_API_BASE` 是否匹配，停止重试 |
| 退出码 `3`，错误码 `1008` / `2053` / `2067` | 账户余额不足、积分不足或套餐额度用尽 | 转告用户充值或开启积分消耗，停止重试 |
| 退出码 `3`，错误码 `2022` / `2061` | 目标模型不存在或当前套餐无权使用 | 告知用户换用套餐支持的模型（如 `speech-2.8-turbo` / `speech-2.6-hd`） |
| 退出码 `3`，错误码 `1002` / `2045` | 触发限流（命令内部已自动退避重试最多 5 次） | 错峰执行，不在外层叠加循环重试 |
| 无法连接或读取超时 | 本机网络、代理或节点不可达 | 检查代理或尝试切换 `MINIMAX_API_BASE`；若发生在 `speak` 阶段，提醒用户请求可能已被受理计费 |

## 交付

向用户汇报：本地配置来源、生效接口地址、连通状态与耗时、可用音色概况，以及报错时的 `trace_id` 与下一步排查动作。
