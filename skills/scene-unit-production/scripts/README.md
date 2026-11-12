# 配套脚本维护说明

本文件面向维护者，不在执行链上。各步骤要执行的命令写在 `flows/` 和 `catalog/` 的对应文件里。

## 边界

| 交给脚本 | 不交给脚本 |
| --- | --- |
| 建场景目录和台账骨架 | 写剧本、分镜、空间设计、提示词正文 |
| 编版本号，在资产和视频的状态目录之间复制、移动文件 | 生图、提交 ComfyUI、裁切和拼接视频 |
| 同步更新进度台账、资产台账、提示词档案和索引 | 验收判断、质检打分、审片结论 |
| 校验参考输入只来自先验或已确认的当前版本，并留存参考文件 | 项目级资产的建立和提升 |
| 计算合法帧数和切点时间，按帧号抽帧 | 修改表情清单、镜头覆盖表（Agent 直接编辑 Markdown） |
| 一致性检查、断点摘要 | |

不提供任何删除功能。源码里不出现删除文件或目录的调用，测试会检查这一点。

## 目录

```text
scripts/
├── scene.py            入口，带 uv 内联元数据，只依赖标准库
├── scenekit/
│   ├── cli.py          参数解析、校验顺序、输出模式、退出码
│   ├── templates.py    各台账和档案的标题、表头、枚举值，格式只在这里定义
│   ├── mdtable.py      按「标题 + 表头」读写 Markdown 表格
│   ├── plan.py         执行计划：先校验、再统一执行，支持预演
│   ├── fsops.py        带重试的替换和移动
│   ├── layout.py       场景目录结构、当前时间
│   ├── naming.py       资产名、版本号、段名、镜号的规则
│   ├── ledger.py       进度台账和内容文件
│   ├── assets.py       资产台账和资产版本流转
│   ├── prompts.py      提示词档案、索引、参考文件留存
│   ├── videos.py       分段、视频版本登记和审片流转
│   ├── frames.py       帧数计算和 ffmpeg 抽帧
│   └── checks.py       一致性检查和断点摘要
└── tests/test_scene.py
```

## 命令契约

| 命令 | 必填参数 | 可选参数 | 改动 |
| --- | --- | --- | --- |
| `init` | `--root` `--id` `--name` `--request-file` | | 建目录和文件，目录已存在时拒绝 |
| `status` | `--scene` | `--logs`（默认 5，最多 50）`--limit`（默认 20，最多 200） | 只读 |
| `log add` | `--scene` `--step` `--did` `--result` | `--files` `--next` | 追加流水 |
| `clarify add` | `--scene` `--step` `--question` `--answer` `--impact` | | 追加补充澄清 |
| `todo add` | `--scene` `--item` `--owner` `--step` | | 追加待办 |
| `todo done` | `--scene` `--number` | | 改待办状态 |
| `progress set` | `--scene` `--step` `--status` | `--note` | 改进度 |
| `doc set-status` | `--scene` `--doc` `--status` | | 改文件头，文件不存在时建立 |
| `asset init` | `--scene` | | 建资产目录和台账 |
| `asset add` | `--scene` `--name` `--type-file` `--spec` `--shots` | `--status`（默认 待制作） | 登记资产 |
| `asset prior` | `--scene` `--name` `--file` | `--note` | 复制为先验资产 |
| `asset submit` | `--scene` `--name` `--file` `--prompt` | | 复制进 待确认/ |
| `asset confirm` | `--scene` `--name` `--version` | `--note` | 移入 已确认/，处理被取代的旧版本 |
| `asset discard` | `--scene` `--name` `--version` `--reason` | | 移入 废弃/ |
| `prompt asset` | `--scene` `--asset` `--source` `--change` `--method`，以及 `--text-file` 与 `--program-steps` 二选一 | `--ref`（可重复） | 写档案、留存参考文件、更新索引 |
| `prompt video` | `--scene` `--segment` `--text-file` `--source` `--change` `--config-diff` | `--ref` `--control`（可重复） | 同上 |
| `video plan` | `--scene` `--shots` `--durations` | `--route`（默认 多参考）`--split-from` `--note` | 登记分段，建视频档案 |
| `video submit` | `--scene` `--segment` `--file` `--prompt` `--seed` `--round` | | 复制进 待审片/ |
| `video review` | `--scene` `--segment` `--version` `--verdict` | `--reason`（废片时必填，成片时禁止）`--hard` `--score` `--note` | 移入 成片/ 或 废片/ |
| `frames extract` | `--scene` `--segment` `--version` | `--step`（默认 6）`--peak` `--speech`（可重复） | 写 抽帧/，已存在的帧不覆盖 |
| `calc length` | `--durations` | | 只读 |
| `check` | `--scene` | `--limit`（默认 40，最多 200） | 只读 |

所有命令都接受 `-h/--help` 和 `--json`。有改动的命令另接受 `--dry-run`，只读命令拒绝它。根命令另接受 `--version`。

参数规则：

- 未知参数、拼错的参数、长参数缩写、多余的位置参数一律拒绝。
- 单值参数重复出现时拒绝。只有 `--ref` `--control` `--peak` `--speech` 允许重复。
- `--help` 只能单独使用。和其他参数一起给出时返回参数错误，不做任何业务检查。
- `--version` 只能在根命令单独使用。

校验顺序：参数解析 → 控制参数 → 必填与组合 → 值域与格式 → 台账和文件状态 → 执行。前面任何一步失败都不产生改动。

## 执行与原子性

每条命令先把全部改动登记进执行计划，校验全部通过后按固定顺序执行：先复制和移动文件，再新建文档，最后更新已有文档。一条命令改多个文件，做不到原子：

- 台账文件先写临时文件再替换，单个文件不会写到一半。
- 中途失败时，错误信息列出已完成的步骤，用 `check` 核对不一致。
- Windows 上替换或移动遇到「拒绝访问」时最多重试 10 次，重试过的在输出的说明里写明。

## 输出

- 默认输出中文可读文本，最后列出已完成或将要的改动。
- `--json` 输出固定结构：成功时为 `ok`、`command`、`dry_run`、`data`、`changes`、`notes`；失败时为 `ok: false` 和 `error.type`、`error.message`。
- `status` 和 `check` 的列表有条数上限，返回里带 `总数` 和 `返回数`，可读模式在末尾说明未显示的条数和查看方法。上限只限制显示，不缩小检查范围。

退出码：

| 退出码 | 含义 |
| --- | --- |
| 0 | 成功，或检查通过 |
| 2 | 参数错误 |
| 3 | 台账或文件状态不满足、检查不通过、执行中途失败 |
| 4 | 环境缺失，例如没有 ffmpeg |

## 格式的唯一来源

台账和档案的标题、表头和枚举值只在 `templates.py` 定义，步骤文件不重复模板。改格式时：

1. 改 `templates.py`。
2. 同步 `checks.py` 里对应的检查。
3. 同步测试。
4. 检查 `flows/` 里描述字段含义的表格是否需要更新。

已有场景目录里的台账不会自动迁移。改表头后，旧台账会在读写时报「找不到表头」，需要手工把表头改成新格式。

## 测试

```bash
cd {skill目录}/scripts
uv run python -m unittest discover -s tests -v
```

测试在临时目录运行，覆盖全部参数、非法组合、校验失败零改动、预演零改动、帮助输出、资产和视频的完整流转、检查对人为改动的发现、从任意工作目录运行。抽帧测试需要 ffmpeg，没有时跳过。

## 平台

- macOS 和 Windows，Python 3.10 及以上，通过 uv 运行。
- 已在 Windows 11、Python 3.12、uv 0.9、ffmpeg 8.0 上跑通全部测试。macOS 上的运行由使用者验证后在此补记。
