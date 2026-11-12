# media-tools 脚本维护说明

本文件面向维护者，不在执行链上。各命令的用法写在 `flows/` 的对应透镜里。

## 运行与依赖

- 入口 `media.py`，用 `uv run` 运行，文件头声明依赖 Pillow 和 numpy，首次运行时 uv 自动安装。
- 视频和音频命令另需 ffmpeg 和 ffprobe 在 PATH 中。ffprobe 用来读取固定结构的媒体信息，不用解析 ffmpeg 的日志文字代替。
- Python 3.10 及以上，macOS 和 Windows。

## 目录

```text
scripts/
├── media.py           入口
├── mediakit/
│   ├── cli.py         参数解析、校验顺序、输出模式、退出码
│   ├── outputs.py     只写新文件；临时文件核验后再落盘
│   ├── images.py      图片命令
│   ├── av.py          视频和音频命令
│   └── errors.py
└── tests/
    ├── run_tests.py   带依赖声明的测试入口
    └── test_media.py
```

## 设计约束

- 确定性：同样的输入得到同样的输出，不调用任何模型。
- 只写新文件：输出已存在时拒绝，不覆盖。不提供删除功能。唯一的删除动作是 `outputs.py` 清理本次调用自己在系统临时目录里创建的临时文件。
- 所有写出都先写临时文件再移到目标位置，失败时不留半成品；`image split` 全部格子存好后才统一移入。
- 先核验后落盘：`image replace`、`image composite` 重新读取输出核验改动范围之外逐像素不变；`video trim` 重新数帧；`video concat` 重新数帧并核验声音与画面等长；`audio cut` 核验时长。核验不通过时不写出结果。
- `video concat` 把每段声音按该段画面长度补静音或截断，防止某段音画不等长导致后续错位。
- `video cuts` 只读视频：画面变化分数由 ffmpeg 写进本次调用自己的临时文件再解析，不解析日志文字；总览图的帧从管道读回，不落临时图片。
- 参数规则：拒绝未知参数、长参数缩写、多余位置参数、单值参数重复；`--help` 只能单独使用；`--version` 只在根命令单独使用。只有 `--input` 和 `--label` 允许重复。
- 范围超出图片时拒绝，不自动截断。

## 输出与退出码

- 默认中文可读文本；`--json` 输出 `ok`、`command`、`dry_run`、`data`，失败时输出 `ok: false` 和 `error`。
- 退出码：0 成功，2 参数错误，3 输入或核验不满足，4 环境缺失。

## 测试

```bash
uv run {skill目录}/scripts/tests/run_tests.py
```

图片测试用程序生成的随机像素图，断言到像素。音视频测试用 ffmpeg 生成测试画面和正弦波，断言到帧数和时长，没有 ffmpeg 和 ffprobe 时跳过。

已验证：Windows 11、Python 3.12、uv 0.9、ffmpeg 8.0.1 与 ffprobe 9.0.2（均为 gyan.dev essentials 构建）上 32 个测试全部通过，没有跳过。`video cuts` 在一段 34 秒、15 个镜头的竖屏参考片上检出的切点，与人工逐帧核对的结果一致。
