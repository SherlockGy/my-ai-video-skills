# media-tools 脚本维护说明

本文件面向维护者，不在执行链上。各命令的用法写在 `flows/` 的对应透镜里。

## 运行与依赖

- 入口 `media.py`，用 `uv run` 运行，文件头声明依赖 Pillow 和 numpy（零重依赖，不引入 scipy 或 AI 模型），首次运行时 uv 自动安装。
- 视频和音频命令另需 ffmpeg 和 ffprobe 在 PATH 中。ffprobe 用来读取固定结构的媒体信息与压缩包头，不用解析 ffmpeg 的日志文字代替。
- Python 3.10 及以上，支持 Windows、macOS 和 Linux。

## 目录

```text
scripts/
├── media.py              入口
├── mediakit/
│   ├── cli.py            参数解析、校验顺序、能力目录 --catalog、输出模式、退出码
│   ├── outputs.py        只写新文件；临时文件核验后再落盘（唯一允许清理临时文件的模块）
│   ├── images.py         图片处理、只读体检（inspect）、序列帧校验（check-seq）、纯色抠像与精灵拆图（chroma-key/split-sprites）
│   ├── av.py             基础视频裁切/拼接/切点与音频信息/截取/二遍响度
│   ├── video_extra.py    审片切片（review-clip）、抽帧跳变对照（frames）、全片体检含码率暴涨（audit）、无损封装（mux）、回归对比（diff）、合规交付编码（deliver）
│   ├── audio_extra.py    音频能量/停顿/鼓点/BPM/削顶分析（analyze）、头尾静音裁切（trim-silence）、回归对比（diff）、帧级包络导出（envelope）
│   └── errors.py
└── tests/
    ├── run_tests.py      带依赖声明的测试入口
    └── test_media.py
```

## 设计约束

- 确定性：同样的输入得到同样的输出，不调用任何模型。
- 只写新文件：输出已存在时拒绝，不覆盖。不提供删除功能。唯一的删除动作是 `outputs.py` 清理本次调用自己在系统临时目录里创建的临时文件。
- 所有写出都先写临时文件再移到目标位置，失败时不留半成品；批量命令（`image split`、`image split-sprites`、`video review-clip --spans`、`audio trim-silence --in-dir`、`video frames --out-dir`）全部核验成功后才统一移入。
- 先核验后落盘：`image replace`、`image composite` 核验改动范围之外逐像素不变；`video trim` 与 `video concat` 核验帧数与音画等长；`video deliver` 核验像素格式、`faststart`、序列帧总帧数与实测码率/GOP；`video mux` 核验封装后音画时长差；`video review-clip`、`audio cut`、`audio trim-silence` 核验输出时长；`audio envelope` 核验输出形状或帧数。核验不通过时不写出结果。
- 区分交付级与审片级：`video trim` / `video concat` 走 CRF 12 逐帧计数重编；`video review-clip` / `video frames --at` / `video audit` 走快速定位与压缩包头读取，保证高频自检秒级返回。
- `video audit` 按解码序（DTS）读 `ffprobe` 包头并以细步长滑动窗口计算码率暴涨与长 GOP，同步体检 `yuv420p` / `faststart` / VFR 播放兼容、整屏真死帧（与局部微动分离）及音轨响度/真峰值健康。
- `video frames --cut-at` 通过 `copyts + showinfo` 实测每帧真实 PTS，严格抽取跨过切点的相邻两帧并报告显著变化集中区 `bbox`。
- `video mux` 封装前后均读取单条流真实时长（对 MKV 等流头缺 `duration` 容器自动扫描末包时间戳），防止静音或时长核验被绕过。
- `audio analyze` 使用分批向量化 STFT + 前缀和滑窗（$O(N)$），以 `-55 dB` 噪声底限与起振沿回溯定位 BGM 鼓点，并按原声道区分连续硬削波失真与有损单点过冲。
- `audio loudnorm` 优先使用 EBU R128 二遍线性模式（先按目标测量真实偏移再施加线性增益），并通过第二遍 `print_format=json` 读取 FFmpeg 实际返回的 `normalization_type` 如实报告线性或动态回退，遇到纯静音等无法线性测量的输入自动回退单遍模式。
- 参数规则：拒绝未知参数、长参数缩写、多余位置参数、单值参数重复；`--help` 只能单独使用；`--version` 只在根命令单独使用；`--catalog` 只在根命令使用（可配 `--json`）。只有 `--input` 和 `--label` 允许重复。
- 范围超出图片、视频或音频边界时拒绝，不自动截断。

## 输出与退出码

- 默认中文可读文本；`--json` 输出 `ok`、`command`、`dry_run`、`data`，失败时输出 `ok: false` 和 `error`。
- 退出码：0 成功，2 参数错误，3 输入或核验不满足，4 环境缺失。

## 测试

```bash
uv run {skill目录}/scripts/tests/run_tests.py
```

图片测试用程序生成的随机与规则像素图，断言到像素与 bbox。音视频测试用 ffmpeg 生成测试画面、高熵噪点码率暴涨片段、硬切测试片、正弦波与低频鼓点跃升测试音频，断言到帧数、码率暴涨检出、切点误差、时长与响度，没有 ffmpeg 和 ffprobe 时跳过。
