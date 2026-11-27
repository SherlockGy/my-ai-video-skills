# 维护本 skill

修改命令、参数、默认值、文档、测试，或将用户实测评估过的音色沉淀进 `catalog/voices/` 时使用。本文件不在普通配音、后处理与账号检查执行链上。

## 1. 改动落在哪里

| 改动内容 | 存放位置 |
| --- | --- |
| 触发条件、组织图、意图识别表、防走错提醒、全局硬边界 | `SKILL.md` |
| 分析调音流程（含 4 轴策略分化）、决策模式、样音闸门、返修规则 | `flows/plan-and-speak.md` |
| 直接合成命令用法（`speak` / `batch`）、默认值说明 | `flows/speak.md` |
| 查与选音色流程（本地档案优先 + `voices` 接口查询） | `flows/voices.md` |
| 人声后处理与混音流程（基础整理、留白、质感塑形、配乐让位） | `flows/post-process.md` |
| 账号配置与连通性诊断流程（`check` 与故障排查） | `flows/check-env.md` |
| 已实测音色反查表、双命中与未命中兜底规则 | `catalog/voices/README.md` |
| 单个已实测音色的评估档案 | `catalog/voices/<voice-slug>.md` |
| 参数解析、规格校验、接口调用、重试、错误码建议 | `scripts/tts.py` |
| 脚本开发、契约与测试说明（非执行链） | [../scripts/README.md](../scripts/README.md) |

## 2. 确认闸门

下列改动必须先向用户说明影响并等待确认：

- 改变默认音色、默认模型、默认语速或默认接口地址。
- 新增会额外计费的接口调用（如声音克隆、音色设计、异步长文本合成）。
- 放宽只写新文件约束（覆盖或删除已有文件）。
- 改变密钥的读取顺序或来源。
- 调整 `SKILL.md` 一级路由轴、增删透镜或改变目录层级。

## 3. 已实测音色档案入库闸门

往 `catalog/voices/` 新增音色档案或补充新场景条目时，必须全部满足以下条件：

- 经过真实 MiniMax 接口合成并由用户实际听过。
- 用户明确给出了效果评估结论（适用场景、体感评价、可复用边界）。
- 仅凭模型推测生成的参数、或只试听过单句未做效果评估的候选音色，禁止写入档案。
- 档案与策略文档保持通用去项目化，只写抽象场景类型与实测参数规律，不写入具体作品名或私密项目名。
- 每份档案必须按固定结构写清：
  1. `voice_id`、常用别名、已验证模型版本与基线特质。
  2. 已评估场景表（须把 **TTS 参数** 与 **配套后处理起点** 分栏记录，禁止把后期混响或留白效果误记成 TTS 能力）。
  3. 已知边界与未评估声明（明确指出哪些场景尚未实测，须回退通用思路试探）。
- 新增或改名档案后，必须同步更新 `catalog/voices/README.md` 的反查表，确保不产生链外孤立文件。

## 4. 重复副本同步清单

各透镜为保持自包含存在有意重复，修改任一处时必须同步检查全部副本：

| 重复内容 | 涉及文件 |
| --- | --- |
| 密钥读取顺序与配置指引 | `flows/speak.md`、`flows/plan-and-speak.md`、`flows/voices.md`、`flows/check-env.md` |
| 退出码与限流重试口径 | `flows/speak.md`、`flows/plan-and-speak.md`、`flows/voices.md`、`flows/check-env.md`、`scripts/README.md` |
| 模型、情绪、采样率与停顿标记约束 | `scripts/tts.py`、`flows/speak.md`、`flows/plan-and-speak.md` |
| 人声后处理与响度定标口径 | `flows/plan-and-speak.md`、`flows/post-process.md`、`catalog/voices/*.md` |
| 已实测音色索引与文件映射 | `catalog/voices/README.md` 与 `catalog/voices/*.md` |
| 触发词与六条透镜路由信号 | `SKILL.md` 的 `description` 与 `意图识别` 表 |

## 5. 接口变化时

- 接口文档：https://platform.minimax.cn/docs/api-reference/speech-t2a-http
- 模型、情绪、采样率的可选值在 `scripts/tts.py` 顶部常量里，接口新增取值时按第 4 节同步更新全部副本。
- 错误码建议在 `ERROR_HINTS`，限流错误码在 `RETRY_CODES`。

## 6. 改完后的自检（结构自监督 + 代码测试）

### 脚本与契约核对

- 在 `scripts` 目录下运行 `uv run python -m unittest discover -s tests`，离线测试全部通过（不联网、不计费、不读取真实密钥）。
- `flows/speak.md`、`flows/plan-and-speak.md`、`flows/voices.md`、`flows/check-env.md` 中的每条 `tts.py` 命令与参数，均与 `uv run scripts/tts.py <命令> --help` 保持一致。
- 源码里没有删除调用方文件的逻辑，唯一例外是清理本次调用自己创建的临时文件。
- 所有输出和报错中不出现密钥（包含 `check` 与 `check --dry-run`）。
- 依赖本 skill CLI 契约的上游调用方所使用的既有 `speak`、`batch --lines`、`voices` 契约仍向后兼容。

### 索引结构自监督

- **主文档薄且无重复块**：`SKILL.md` 内组织图、意图识别表、防走错提醒与边界说明各解释不同对象，不重复罗列同一组路由条件，单一透镜细则不塞进主文档。
- **路由审计**：`SKILL.md` 仍要求选定透镜后打印选择审计句式，`flows/plan-and-speak.md`、`flows/voices.md` 与 `flows/post-process.md` 反查档案后仍要求打印查档审计句式。
- **单向递进链**：每份执行文档都能从 `SKILL.md` 单向到达，不存在需要并读多份文档才能启动的步骤，也不存在链外孤立执行文档（`scripts/README.md` 保持在执行链外）。
- **命令展示分层与跨平台可用**：
  - `flows/check-env.md` 展开 `check`、`flows/voices.md` 展开 `voices`、`flows/speak.md` 展开 `speak`/`batch`、`flows/post-process.md` 聚焦人声后处理与混音。
  - 示例命令使用单行形式，不使用仅 POSIX 有效的 `\` 续行，避免在 Windows PowerShell 中报错。
  - `ffmpeg` 示例统一加 `-n` 防止静默覆盖或卡死，保证不依赖外部 skill 即可独立跑通完整后处理流程。
- **选档规则单一来源**：已实测音色反查表、双命中规则与未命中兜底规则统一收口在 `catalog/voices/README.md`，不在各透镜重复维护多套副本。
- **通用去项目化与零跨 skill 耦合**：主体执行文档与音色档案只保留通用场景、规则与实测结论，不写入具体作品名、私密项目名、其他 skill 名称、调试流水账或代码考古。
- **列表形态**：多条件、多例外拆成多级列表，不在单个序号或列表项内用中文分号切分并列项。
- **description 校准**：`SKILL.md` 的 `description` 只保留触发条件，不夹带执行步骤。
- **断链检查**：检查 `SKILL.md`、`flows/` 与 `catalog/voices/` 内所有相对链接均有效。
