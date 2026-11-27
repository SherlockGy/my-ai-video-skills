# 视频

命令用 `uv run {scripts}/media.py video <命令> [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径以便在任意工作目录运行）。

前置条件：ffmpeg 和 ffprobe 都在 PATH 中。缺少时命令报环境缺失、退出码 4，请用户安装完整的 FFmpeg，不要改用别的方式读取视频信息。

通用规则：

- 输出视频必须是还不存在的 `.mp4`、`.mov` 或 `.mkv` 文件。图片类输出（`--sheet`、`video frames --output`）按图片扩展名规则。
- 写文件的命令都可以加 `--dry-run` 先检查。加 `--json` 输出固定结构。
- 交付级命令：`trim`、`concat` 走 H.264 CRF 12 + AAC 192k 重编并逐帧核验帧数。
- 合规交付编码命令：`deliver` 按合规预设控制码率上限、固定 GOP、`bt709`、`yuv420p` 与 `+faststart`。
- 审片与体检级命令（`review-clip`、`frames`、`audit`、`diff`）采用快速定位、流式解码或压缩包头读取，适合高频自检。
- 结果先写在临时位置，核验通过才移到输出位置。不一致时不写出结果并报错。
- 帧号从 0 起。

## 常见节点主动自检闭环

制作代码渲染视频、AI 视频或剪辑成片时，即使未收到显式质检指令，也按所处节点执行对应体检，不凭几张静帧草率交付：

| 刚完成的节点 | 不查常踩的坑 | 推荐自检顺序 |
| --- | --- | --- |
| 序列帧准备压片，或独立视频轨准备合流音轨 | 缺帧损坏帧白压片、重编码损画质、音画时长漂移截断片尾 | 序列帧先走 `image check-seq`（见 [image.md](image.md)）再用 `video deliver --seq-dir`；独立成片合流音轨用 `video mux` 自动核验真实单轨时长差 |
| 成片刚导出，准备交付给用户 | 滑窗码率暴涨致播放卡顿、长 GOP 拖进度条卡死、非 `yuv420p`/缺 `faststart`/VFR 无法跨平台播、整屏真死帧、黑白闪、音轨响度或削顶异常 | 先跑 `video audit --sheet {联络表.png}` 一站排查，确认属于码率或编码兼容问题后，用 `video deliver` 输出新文件，再复跑 `video audit` 核对该问题是否解决；死帧、闪帧、音画错位先回到源素材或剪辑排查 |
| 动效、转场或节奏刚调完，需确认实际播放观感，或成片交付前抽查关键片段 | 静态抽帧看不出掉帧、卡顿、节奏拖沓或音画对不上拍 | 用 `video review-clip --spans ... --burn-tc` 批量切带绝对时码的 720p 审片片，用多模态工具亲自看片听音；怀疑某秒跳变时用 `video frames --cut-at {秒}` 看真实相邻两帧变化区与热图 |
| 对成片做了局部修改重渲 | 改动波及非目标时段，或导致后续全部镜头时间轴偏移 | 用 `video diff` 核验变化区间是否严格落在目标时段、非目标段是否只存在编码引起的低幅误差；要求像素完全一致时，比较无损源帧（同步改了音轨时补跑 `audio diff`，见 [audio.md](audio.md)） |

## 选命令

| 要做的事 | 命令 |
| --- | --- |
| 查宽高、帧率、准确帧数、时长、有无音轨 | `video info` |
| 按帧号裁出一段（交付级精确） | `video trim` |
| 按顺序拼接几段（交付级帧与音画对齐） | `video concat` |
| 找出镜头切点，拆解一段参考片 | `video cuts` |
| 快速切出轻量带音轨审片视频（支持批量与烧录绝对时码），供多模态观看 | `video review-clip` |
| 按秒或帧号精准抽帧，或抽取切点真实前后两帧输出跳变集中区与热图 | `video frames` |
| 全片综合体检：滑窗码率暴涨、长 GOP、播放兼容（yuv420p/faststart/VFR）、真卡死死帧、黑白闪、音轨健康与联络表 | `video audit` |
| 无损复制视频轨并合流音轨，落盘前读取单轨真实时长核验对齐 | `video mux` |
| 只读逐帧对比两版视频，定位精确变化时间段与未变化区基线误差 | `video diff` |
| VBV 限流、固定 GOP、bt709、yuv420p 与 faststart 合规交付编码（视频重编或序列帧直压） | `video deliver` |

## video info

```bash
uv run {scripts}/media.py video info --input {视频}
```

帧数是逐帧解码数出来的准确值，长视频会慢一些。

## video trim

按帧号裁切，起止帧都包含在内，画面和声音一起裁。

```bash
uv run {scripts}/media.py video trim --input {视频} --output {输出} --start-frame {起} --end-frame {止}
```

- 结束帧超出视频范围时拒绝，先用 `video info` 看帧数。
- 输出里给出保留的帧数、秒数和对应的起止秒。

## video concat

按 `--input` 给出的顺序拼接，至少 2 段。

```bash
uv run {scripts}/media.py video concat --input {第1段} --input {第2段} ... --output {输出}
```

- 各段的宽高和帧率必须相同，不同时拒绝并指出是哪一段。
- 音轨要么各段都有，要么都没有。混着时拒绝。
- 每段的声音按该段画面长度对齐：短了补静音，长了截掉多出的部分，后面各段不会错位。相差超过 1 帧的段会在输出里列出。
- 写出后核验总帧数，并核验声音与画面等长。
- 拼接点直接相接，不加转场。

## video cuts

检测镜头切点，列出每个镜头的起止帧、起始秒和时长。只读视频，不改它。

```bash
uv run {scripts}/media.py video cuts --input {视频} [--threshold 0.25] [--min-shot 0.5] [--sheet {总览图.png}]
```

- 画面变化分数超过 `--threshold`、且距上一个切点不少于 `--min-shot` 秒的帧，算作新镜头的第一帧。
- 硬切通常在 0.3 以上，淡入淡出类渐变分数较低，需对照总览图确认。
- 漏检硬切时调低 `--threshold`，闪光或快运镜被误判时调高 `--threshold` 或增大 `--min-shot`。
- `--sheet` 写出镜头总览图（每镜头开头、中段、结尾 3 帧），不给 `--sheet` 时不写任何文件。

## video review-clip

快速切出轻量带音轨审片视频，专门给多模态直接观看和听音核验，默认 `720p`、`30fps`、`CRF 22`、`AAC 128k`（不放大原分辨率，不升帧）。

```bash
# 单段模式
uv run {scripts}/media.py video review-clip --input {视频} --output {切片.mp4} --start {起点秒} --duration {长度秒} [--height 720] [--fps 30] [--crf 22] [--burn-tc]

# 批量模式（输出 前缀-01.mp4, 前缀-02.mp4 ...，全部核验通过才统一落盘）
uv run {scripts}/media.py video review-clip --input {视频} --spans {起1:长1,起2:长2} --out-dir {目录} --prefix {前缀} [--height 720] [--fps 30] [--crf 22] [--burn-tc]
```

- `--burn-tc` 在画面左上角烧录原片绝对时码（`HH:MM:SS.mmm`），直接对齐播放器进度条，看片报点不偏秒。
- 单段参数与批量参数不可混用。
- 任意区间超出视频总时长时拒绝执行。

## video frames

四种定位方式严格四选一：按秒抽帧、按精确帧号抽帧、按切点秒数前后对照、按切点帧号前后对照。

```bash
# 按秒或精确帧号抽帧（单帧存原图，多帧自动拼带标注横排对照图，也可 --out-dir 逐张存无损 PNG）
uv run {scripts}/media.py video frames --input {视频} --at {秒1,秒2,...} [--output {图.png}] [--out-dir {目录} --prefix {前缀}] [--height 540]
uv run {scripts}/media.py video frames --input {视频} --frames {帧1,帧2,...} [--output {图.png}] [--out-dir {目录} --prefix {前缀}] [--height 540]

# 转场切点前后真实相邻两帧对比（校验真实 PTS，兼容 VFR；输出像素误差、显著变化集中区与 3 格热图对照）
uv run {scripts}/media.py video frames --input {视频} --cut-at {切点秒} [--output {对照图.png}] [--out-dir {目录} --prefix {前缀}] [--height 540]
uv run {scripts}/media.py video frames --input {视频} --cut-frame {切点帧号} [--output {对照图.png}] [--out-dir {目录} --prefix {前缀}] [--height 540]
```

- `--cut-at` 通过 `copyts + showinfo` 实测每帧真实 PTS，严格挑出跨越切点的真实相邻两帧，不会在 VFR 或非零起时视频上错取同侧两帧。
- 切点模式自动报告显著变化集中区（`x,y,宽,高`），便于一眼区分“整屏换场”与“局部组件跳变”。
- `--cut-at` / `--cut-frame` 不给输出路径时只打印对比指标，不写文件。

## video audit

全片综合体检，一次覆盖交付播放卡顿、跨平台兼容、视觉异常与音轨健康四大维度：

1. **滑窗码率暴涨与长 GOP 监测**：按解码序（DTS）读 `ffprobe` 包头并以 `0.25s` 细步长在完整 `--bitrate-window` 上滑动求和，避免跨整秒边界漏检与尾窗误报。
2. **播放兼容性检查**：自动检测像素格式是否 `yuv420p`、分辨率是否偶数、MP4/MOV 索引头（`moov`）是否 `faststart` 前置、是否疑似 VFR 可变帧率。
3. **动态与真死帧体检**：区分**真卡死死帧**（ROI 内像素变化占比 `< 0.05%` 持续超过 `--static-sec` 秒，列为告警）与**低动态微动段**（如白底光标闪烁/局部打字，仅作信息统计不误报），同步检出纯黑帧与纯白闪帧。
4. **音轨健康体检**：带音轨时默认检查综合响度（过轻/过响/近似无声）、真峰值削顶风险（`> -0.5 dBTP`）与真实音画时长差，纯画面快速巡检可加 `--no-audio-check`。

```bash
uv run {scripts}/media.py video audit --input {视频} [--sample-fps 4.0] [--roi 0,0.08,1,0.76] [--static-threshold 0.35] [--static-sec 2.5] [--bitrate-window 1.0] [--bitrate-limit 25.0] [--bitrate-spike-ratio 3.5] [--max-gop 5.0] [--sheet {总览图.png}] [--no-audio-check]
```

- `--roi` 默认 `0,0.08,1,0.76`，自动避开顶部 HUD 与底部字幕区，查全画幅传 `0,0,1,1`。
- 给 `--sheet` 时写出 4x6 全片体检联络表，每格标注时刻、动态、亮度与该时刻滑窗码率，暴涨段自动标红。

## video mux

视频轨无损复制（`-c:v copy`）并与音频轨合流封装，封装前后均读取单条流的真实时长（兼容 `.mkv` 等流头缺 `duration` 的容器）核验对齐。

```bash
uv run {scripts}/media.py video mux --video {视频} --audio {音频} --output {输出.mp4} [--max-drift 0.25] [--align strict|trim-audio|pad-audio|auto]
```

- `strict`（默认）：音画时长差超过 `--max-drift` 时拒绝写出并报出精确差值。
- `trim-audio`：截短过长音频至视频时长，若音频本身短于视频则前置报错。
- `pad-audio`：对过短音频末尾补静音至视频时长，若音频本身长于视频则前置报错。
- `auto`：音频过长则截齐、过短则末尾补静音，自动对齐视频时长。

## video diff

只读逐帧 RGB 对比两段视频（按单通道最大差判定，避免等亮度换色漏检），用于局部修改重渲后的回归核验，确认只改动了预期时间段且未引起后续帧偏移。

```bash
uv run {scripts}/media.py video diff --a {参考视频A} --b {新版视频B} [--width 480] [--pixel-threshold 12] [--changed-pct 0.05]
```

- 流式双管道解码，不占用整片内存。
- 若两段视频分辨率或帧率不同，会自动缩放对齐并在说明中提示。
- 报告双方准确解码帧数、帧数差、变化区间（起止秒与起止帧、峰值变化像素占比）以及未变化帧的最大基线误差。

## video deliver

面向交付成片的合规编码工具，支持“视频重编限流”与“序列帧直压成片”两种互斥输入模式。各预设保持输入原分辨率，不做隐式缩放。

```bash
# 视频重编（修复码率暴涨、长 GOP、非 yuv420p 或缺 faststart）
uv run {scripts}/media.py video deliver --input {视频} --output {成片.mp4} [--preset web-1080p|master-2k|master-4k|2pass|prores] [--crf {10..32}] [--maxrate {Mbps}] [--bitrate {Mbps}] [--gop-sec 1.0] [--speed fast|medium|slow] [--audio-bitrate {128..320}]

# 序列帧直压（编码前自动运行 image check-seq 拦停缺帧与损坏帧）
uv run {scripts}/media.py video deliver --seq-dir {帧目录} --fps {帧率} --output {成片.mp4} [--pattern {模板}] [--audio {音轨}] [--preset web-1080p]
```

| 预设 | 默认编码规格 |
| --- | --- |
| `web-1080p` | H.264 High@4.2、CRF 18、VBV `maxrate 12M`、`yuv420p`、`bt709`、固定 GOP、`+faststart`、AAC 192k |
| `master-2k` | H.264 High@5.1、CRF 14、VBV `maxrate 55M`、`yuv420p`、`bt709`、固定 GOP、`+faststart`、AAC 320k |
| `master-4k` | H.264 High@5.2、CRF 15、VBV `maxrate 85M`、`yuv420p`、`bt709`、固定 GOP、`+faststart`、AAC 320k |
| `2pass` | 两遍 H.264 High 目标平均码率（`--bitrate`，默认 `8.0` Mbps，VBV 1.5x 上限）、`yuv420p`、`+faststart`、AAC 256k |
| `prores` | ProRes 422 HQ（`yuv422p10le` + `pcm_s24le`），输出扩展名须为 `.mov` |

- 落盘前自动核验像素格式、`faststart`、序列帧总帧数及实测峰值码率与最大 GOP。
- H.264 预设的 Level 会随实际分辨率与帧率自动抬升至最低合规值。
- 序列帧配音模式在编码前先校验音画时长差（超过 `0.5s` 前置拒绝），并按画面精确时长对齐音轨防止末帧被截断。
