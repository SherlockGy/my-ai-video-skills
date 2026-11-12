# 维护本 skill

修改命令、参数、默认值、文档或测试时使用。本文件不在执行链上。

## 1. 改动落在哪里

| 改动内容 | 存放位置 |
| --- | --- |
| 覆盖范围、意图路由 | `SKILL.md` |
| 命令用法、默认值说明、出错处理 | `flows/speak.md` |
| 参数、校验、接口调用、重试、错误码建议 | `scripts/tts.py` |
| 开发、测试说明 | [../scripts/README.md](../scripts/README.md) |

## 2. 确认闸门

下列改动先向用户说明影响并等待确认：

- 改变默认音色、默认模型、默认语速或默认接口地址。
- 新增会额外计费的调用，例如声音克隆、音色设计、异步长文本合成。
- 让任何命令覆盖已有文件或删除文件。
- 改变密钥的读取方式。

## 3. 接口变化时

- 接口文档：https://platform.minimax.cn/docs/api-reference/speech-t2a-http
- 模型、情绪、采样率的可选值在 `tts.py` 顶部的常量里，接口新增取值时同步改常量和 `flows/speak.md` 第 3 节。
- 错误码建议在 `ERROR_HINTS`，限流错误码在 `RETRY_CODES`。

## 4. 改完后的自检

- 测试全部通过：`uv run python -m unittest discover -s tests`，在 `scripts` 目录下执行。测试用假的接口函数，不联网、不计费、不读取真实密钥。
- `flows/speak.md` 里的每条命令和参数，与 `tts.py <命令> --help` 一致。
- 源码里没有删除文件的调用，唯一例外是清理本次调用自己创建的临时文件。
- 输出和报错里不出现密钥。
- `SKILL.md` 的 `description` 只写触发条件。
- 仓库根目录 `README.md` 里本 skill 的一行与当前能力一致。
- 引用本 skill 的其他 skill，例如 `scene-unit-production`，命令和参数仍然有效。
