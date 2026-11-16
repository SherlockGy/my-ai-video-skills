# minimax-tts 脚本维护说明

本文件面向维护者，不在执行链上。命令用法写在 `flows/speak.md`。

## 运行与依赖

- 入口 `tts.py`，用 `uv run` 运行，只依赖 Python 标准库，Python 3.10 及以上，macOS 和 Windows。
- 密钥读取顺序：进程环境变量 `MINIMAX_API_KEY`，Windows 上再读注册表 `HKCU\Environment`（`setx` 写入的位置，设置后不用重启终端），最后回退到 `~/.config/minimax/.env`。空值继续回退。
- 本地配置只读 `MINIMAX_API_KEY` 与 `MINIMAX_API_BASE`；支持单行字面值、引号、`export` 和注释，不执行 shell、不展开变量。不读取项目目录的 `.env`。文件不存在时正常跳过，读取或格式失败时只报告问题，不回显内容。
- 接口地址读取 `MINIMAX_API_BASE`，默认 `https://api.minimax.cn`。

## 目录

```text
scripts/
├── tts.py          入口：参数解析、校验、接口调用、写文件
└── tests/
    ├── test_tts.py
    └── test_settings.py
```

## 设计约束

- 只写新文件：输出已存在时拒绝。音频先写到系统临时目录里本次新建的文件，再移到目标位置。唯一的删除动作是清理这个临时文件。
- `batch` 先核对全部输出路径，任何一个已存在就整批拒绝；中途失败时清单照样写出，记录完成到第几句。
- 限流错误码 1002、2045 按 8、14、20、26 秒退避，最多请求 5 次。其他错误码直接报出，附处理建议和 trace_id。
- `--dry-run` 不需要密钥、不联网、不写文件。
- 参数规则：拒绝未知参数、长参数缩写、多余位置参数、参数重复；`--help` 只能单独使用；`--version` 只在根命令单独使用。
- 密钥不出现在任何输出里。

## 输出与退出码

- 默认中文可读文本；`--json` 输出 `ok`、`command`、`dry_run`、`data`，失败时输出 `ok: false` 和 `error`。`batch` 的逐句进度写到错误输出流。
- 退出码：0 成功，2 参数错误，3 文件状态不满足或接口返回错误，4 缺少密钥。

## 测试

```bash
cd {skill目录}/scripts
uv run python -m unittest discover -s tests
```

测试替换 `tts.http_post`、`tts.read_setting`、`tts.SLEEP`，不联网、不计费，也不读取本机的真实密钥。

已验证：

- 2026-11-16 macOS：32 个离线测试通过（原有 20 个接口/命令测试 + 12 个隔离配置测试）。环境变量优先、Windows 注册表兼容、用户配置回退及无密钥泄漏均覆盖；额外只读核验本机已有配置可加载，未调用真实 API。

- Windows 11、Python 3.12、uv 0.9 上 20 个测试全部通过。
- 2026-11-12 真实调用 `https://api.minimax.cn`：`speak` 用默认音色合成 15 个字符的中文句子，得到 44100 Hz、16 位、单声道、2.891 秒的 WAV，接口返回计费 27 字符（12 个汉字各计 2，3 个标点各计 1）。`voices --filter Gentle` 返回的列表里有默认音色 `Chinese (Mandarin)_Gentle_Senior`（温柔学姐）。
