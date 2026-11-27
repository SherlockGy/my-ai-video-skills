# 音频

命令用 `uv run {scripts}/media.py audio <命令> [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径以便在任意工作目录运行）。

前置条件：ffmpeg 和 ffprobe 都在 PATH 中。缺少时命令报环境缺失、退出码 4，请用户安装完整的 FFmpeg。

通用规则：

- 输入可以是音频文件，也可以是带音轨的视频，命令只处理其中的音轨。
- 音频类输出必须是还不存在的 `.wav`、`.flac`、`.mp3` 或 `.m4a` 文件（需要无损时用 `.wav` 或 `.flac`）。包络数据输出（`audio envelope`）为 `.json` 或 `.npy`。
- 写文件的命令都可以加 `--dry-run` 先检查。加 `--json` 输出固定结构。
- 结果先写在临时位置并核验，通过才移到输出位置。

## 常见节点主动自检闭环

即使没有收到显式质检指令，走到以下任一节点时也应主动按推荐顺序核验，避免把隐性音频问题带入成片：

| 刚完成的节点 | 不查常踩的坑 | 推荐自检动作 |
| --- | --- | --- |
| 刚批量合成完 TTS 配音或录完旁白 | 头尾带不等长静音致排轴慢半拍、不同句响度起伏大、偶发异常长停顿 | 先用 `audio info` / `audio analyze` 检查响度、削波和静音（批量时抽查代表句，排查短头尾静音可加 `--min-silence 0.05`）；确认存在多余头尾静音才用 `audio trim-silence`，需要统一响度才用 `audio loudnorm` 输出新文件，保留有意设计的留白与强弱变化，处理后复查 |
| 拿到 BGM 准备对节奏剪辑或做音画联动 | 盲猜鼓点秒数对不准重拍、原曲暗藏硬削波破音、换旁白后画面节奏联动失效 | 先跑 `audio analyze` 查硬削波、粗略 BPM 与鼓点起振沿落点；需要代码画面跟音乐律动时，用 `audio envelope` 导出帧级 4 通道包络 |
| 刚混完终混音轨，准备合流或交付 | 整体偏轻或偏响、真峰值过顶削波失真、响度跨版本不一致 | 跑 `audio info` 核对综合响度（LUFS）与真峰值（dBTP），跑 `audio analyze` 确认真实硬削波为 0；未达标时用 `audio loudnorm` 定标到新文件 |
| 对混音或单句做了局部改版重出 | 误改动其他时间段电平、静音段混入杂音或总时长漂移导致后续音画错位 | 跑 `audio diff` 逐样本比对新旧两版，确认时长差与显著差异区间只落在预期修改段 |

## 选命令

| 要做的事 | 命令 |
| --- | --- |
| 查时长、采样率、声道、综合响度、真峰值与 LRA | `audio info` |
| 按秒截取一段 | `audio cut` |
| EBU R128 统一到目标响度（优先二遍线性，受限自动回退动态） | `audio loudnorm` |
| 分析能量曲线、削顶破音、静音停顿、BGM 鼓点落点与粗略 BPM | `audio analyze` |
| 去除头尾静音并加防咔哒微淡入淡出（单文件或目录批量） | `audio trim-silence` |
| 只读逐样本对比两版音频或视频音轨，定位显著差异区间与时长差 | `audio diff` |
| 按目标视频帧率导出 4 通道归一化音频包络（`.json` / `.npy`） | `audio envelope` |

## audio info

```bash
uv run {scripts}/media.py audio info --input {音频}
```

综合响度单位是 LUFS，真峰值单位是 dBTP，动态范围 LRA 单位是 LU。

## audio cut

```bash
uv run {scripts}/media.py audio cut --input {音频} --output {输出} --start {起点秒} --duration {长度秒}
```

- 截取范围超出音频长度时拒绝。
- 写出后核验时长，与要求相差超过 0.05 秒时不写出结果。

## audio loudnorm

```bash
uv run {scripts}/media.py audio loudnorm --input {音频} --output {输出} [--target -16]
```

- `--target` 是目标综合响度，-40 到 -5 LUFS，默认 -16。
- 默认优先执行 EBU R128 二遍线性标准化：先按目标测量真实响度与偏移，再施加线性增益以减少动态抽吸。
- 若因真峰值（`-1.5 dBTP`）或动态范围限制触发 FFmpeg 自动回退至动态模式，命令按第二遍实际返回结果如实报告模式。
- 输出报告处理前后的综合响度与真峰值。
- 比对两段声音的音色前，先把两段统一到同一响度再听。

## audio analyze

只读信号分析（纯 numpy 向量化 + ffmpeg，无模型依赖），用于精准定位 BGM 鼓点起振沿、排查硬削波破音和提取旁白气口停顿。

```bash
uv run {scripts}/media.py audio analyze --input {音频} [--window 0.5] [--silence-db -42] [--min-silence 0.35] [--top-drops 5]
```

- 输出整体 RMS dBFS、原声道峰值 dBFS，并区分**真实硬削波失真**（任一声道连续 `>= 3` 样本贴顶 `>= 0.998`）与有损音频常见的单点解码过冲，避免对正常 MP3 误报破音。
- 输出静音停顿区间清单（低于 `--silence-db` 且持续不短于 `--min-silence` 秒），可直接用于旁白切句与字幕排期。
- 对能量曲线做 `-55 dB` 噪声底限钳制并前向校准起振沿，输出低频（20–160Hz）与全频同步抬升的鼓点候选落点与粗略 BPM，避免给 BGM 盲猜切入秒数。
- 加 `--json` 可获得按 `--window` 采样的完整分窗能量与低频占比序列。

## audio trim-silence

确定性裁去音频头尾静音，并在首尾施加余弦微淡入淡出防止切点咔哒爆音，适合 TTS 配音与录屏旁白预处理。

```bash
# 单文件模式
uv run {scripts}/media.py audio trim-silence --input {输入} --output {输出} [--thresh-db -42] [--pad-ms 28] [--fade-ms 8]

# 批量目录模式（扫描输入目录下音频，全部核验通过后统一落盘）
uv run {scripts}/media.py audio trim-silence --in-dir {输入目录} --out-dir {输出目录} [--ext .wav] [--thresh-db -42] [--pad-ms 28] [--fade-ms 8]
```

- 单文件参数与批量目录参数不可混用。
- 整段音频全部低于阈值时拒绝写出。
- 输出报告每个文件的原始时长、裁去开头/结尾毫秒数与净时长（可直接用于时间轴编排）。

## audio diff

只读逐样本对比两段音频（统一解码为 48 kHz 立体声 float32），用于排查混音或重编前后哪些时段发生了变化。

```bash
uv run {scripts}/media.py audio diff --a {音频或视频A} --b {音频或视频B} [--window 0.25] [--rel-threshold -30]
```

- 报告双方样本数、时长差（毫秒）、差值峰值与 RMS（dBFS）、相对信号差值（dB）及归并后的显著差异区间。
- 任意一方在窗口内非静音即参与比较，可检出原本静音处多出杂音的情况。

## audio envelope

按目标视频帧率提取 4 通道归一化音频包络 `[sub, transient, mid, high]`，供 HTML/Canvas/Three.js（`.json`）或 Python/Blender（`.npy`）直接读取驱动画面，也可在更换旁白时冻结包络免重渲画面。

```bash
uv run {scripts}/media.py audio envelope --input {音频或视频} --output {包络.json或.npy} [--fps 60] [--frames {总帧数}] [--release 0.85]
```

- 四通道频段定义：`sub`（20–110 Hz 超低音脉搏）、`transient`（512 采样短窗 60–6000 Hz 正向频谱通量重拍瞬态）、`mid`（180–1600 Hz 中频律动）、`high`（2400–11000 Hz 高频泛音）。
- 每通道按 P99 归一化（上限 1.35）并做按 60fps 参考时间常数换算的指数回落平滑（24/30/60fps 下物理衰减时长一致）。
- 写出前核验 `.npy` 形状 `(frames, 4)` 或 `.json` 帧数一致。
