# minimax-tts 脚本维护说明

本文件面向维护者，不在执行链上。命令用法写在 `flows/speak.md`、`flows/plan-and-speak.md`、`flows/voices.md` 与 `flows/check-env.md`。

## 运行与依赖

- 入口 `tts.py`（`v0.3.0`），用 `uv run` 运行，只依赖 Python 标准库，Python 3.10 及以上，支持 macOS 和 Windows。
- 密钥读取顺序：进程环境变量 `MINIMAX_API_KEY` → Windows 注册表 `HKCU\Environment`（`setx` 写入位置，无需重启终端）→ `~/.config/minimax/.env`。空值继续回退。
- 本地配置只读 `MINIMAX_API_KEY` 与 `MINIMAX_API_BASE`：
  - 支持单行字面值、引号、`export` 和注释，不执行 shell、不展开变量，不读取项目目录的 `.env`。
  - 文件不存在时正常跳过，读取或格式失败时只报告问题，不回显内容。
- 接口地址读取 `MINIMAX_API_BASE`，默认 `https://api.minimax.cn`。

## 目录

```text
scripts/
├── tts.py          入口：参数解析、规格校验、接口调用、写文件
└── tests/
    ├── test_tts.py
    └── test_settings.py
```

## 设计约束

- 只写新文件：输出已存在时拒绝。音频先写到系统临时目录里本次新建的文件，再移到目标位置。唯一的删除动作是清理本次调用自己创建的临时文件。
- `batch` 支持两种互斥输入：
  - `--lines`：纯文本每行一句，全批共用命令行参数。
  - `--spec`：`.json`（对象数组或 `{"defaults", "tone", "lines"}`）或 `.jsonl`（每行一个 JSON 对象），支持逐句独立覆盖 `voice`、`model`、`speed`、`vol`、`pitch`、`emotion`、`language`、`sample_rate`、`tone`，以及可选元数据 `id`、`note`。
  - 优先级固定为：`单句字段 > 命令行显式参数 > spec.defaults > 内置默认值`。
  - 单句内将 `emotion` 设为 `null` 或 `""` 可显式清空全局情绪。
  - 整批开始前先完成全量字段白名单、值域、停顿标记 `<#x#>`、多音字格式与输出路径检查，任一异常或任一输出已存在时整批拒绝且零接口调用。
  - 中途失败时清单照样写出，记录完成到第几句。
- 发音词典支持 `--tone 原文/读法`（可重复传入）与 `--tone-file`（UTF-8 每行一条），映射到接口 `pronunciation_dict.tone`，无规则时不发送该字段。
- 停顿标记 `<#x#>` 校验秒数在 `0.01–99.99`（最多两位小数）且不允许连续叠加。
- `speak` 与 `batch` 返回与清单中附加 `字数`（汉字与英文/数字词计数，不含 `<#x#>` 与标点）及 `字每秒`，用于客观复核语速是否异常。
- `check` 子命令：
  - `--dry-run` 仅检查本地密钥来源与生效接口地址，不发起网络请求。
  - 默认联网调用 `/v1/get_voice`（零合成字符计费），输出耗时、密钥来源、接口地址、可用系统音色总数与默认音色可用状态。
  - 任何模式下均绝不输出密钥原文或片段。
- 限流错误码 `1002`、`2045` 按 `8、14、20、26` 秒退避，最多请求 5 次。其他错误码直接报出，附处理建议和 `trace_id`。
- `--dry-run` 行为：
  - `speak` 与 `batch` 的 `--dry-run` 不需要密钥、不联网、不写文件。
  - `check --dry-run` 不联网、不写文件，但会核验密钥是否存在（缺密钥返回退出码 `4`）。
- 参数规则：
  - 拒绝未知参数、长参数缩写、多余位置参数、单值参数重复（仅 `--tone` 显式允许重复）。
  - `--help` 只能单独使用。
  - `--version` 只在根命令单独使用。
- 密钥不出现在任何输出里。

## 输出与退出码

- 默认输出中文可读文本，`--json` 输出 `ok`、`command`、`dry_run`、`data`（失败时输出 `ok: false` 和 `error`）。
- `batch` 的逐句进度写到 stderr。
- 退出码：`0` 成功、`2` 参数或规格错误、`3` 文件状态不满足或接口返回错误、`4` 缺少密钥。

## 测试

```bash
cd {skill目录}/scripts
uv run python -m unittest discover -s tests
```

测试替换 `tts.http_post`、`tts.read_setting`、`tts.SLEEP`，不联网、不计费，也不读取本机真实密钥。
