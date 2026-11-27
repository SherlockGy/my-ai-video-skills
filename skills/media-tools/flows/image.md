# 图片

命令用 `uv run {scripts}/media.py image <命令> [参数]` 执行，`{scripts}` 为本 skill 根目录下的 `scripts` 目录（相对本文件为 `../scripts`，建议拼成绝对路径以便在任意工作目录运行）。首次运行时 uv 会自动安装 Pillow 和 numpy。

通用规则：

- 输出必须是还不存在的文件，所在目录必须已存在。已存在时命令拒绝执行，换一个文件名。
- 结果先存进临时文件，保存成功后才放到输出位置，失败时不留下半成品。批量命令（`image split`、`image split-sprites`）全部结果存成功后才一起放进输出目录。
- 坐标原点在左上角，范围写成 `x,y,宽,高`，单位是像素。范围超出图片时命令拒绝，不自动截断。`--gap`、`--margin` 不能为负。
- 写文件的命令都可以先加 `--dry-run`，只检查参数和输入、显示将要做什么，不写文件。只读命令（`image inspect`、`image check-seq`）不支持 `--dry-run`。
- 加 `--json` 输出固定结构，供程序读取。
- 退出码：0 成功，2 参数错误，3 输入或核验不满足，4 环境缺失。

## 常见节点主动自检闭环

即使没有收到显式质检指令，走到以下任一节点时也应先按推荐顺序跑完体检，再进入下一步或交付：

| 刚完成的节点 | 不查常踩的坑 | 推荐自检动作 |
| --- | --- | --- |
| 渲染完一批序列帧，准备压片 | 断渲缺帧、0 字节或截断 PNG/JPEG、分辨率不统一、隐性全黑帧 | 压片前先跑 `image check-seq --check-black`，拿到规范模板后再交 `video deliver --seq-dir` |
| 局部修图、局部替换或重做格板其中一格 | 改动波及目标区域之外的脸部、背景或邻格像素 | 跑 `image diff --region {改动区}` 确认区域外逐像素一致，必要时出 `--heatmap` 或 `image side` 并排复核 |
| 纯绿/品红/纯色底素材抠像或拆分精灵拼版 | 抠穿主体内部绿色区域、半透明边缘残绿/白边、四周留白不均或拆漏精灵 | 用 `image chroma-key` 去底（主体含亮绿时加 `--keep-interior`）→ `image split-sprites` 拆单张 → `image inspect` 查透明占比与主体 bbox，必要时 `image side` 并排目检 |
| 准备把参考图、Logo 或关键帧交给视频模型或前端 UI | 尺寸不是 32 倍数被模型拒收或裁切、透明留白过大导致居中偏移、主色取偏 | 先跑 `image inspect` 核对 32 倍数、有效主体 bbox 与主色 HEX，按需用 `image crop` / `image fit` 规整 |

## 选命令

| 要做的事 | 命令 |
| --- | --- |
| 从一张图里取一块 | `image crop` |
| 把格板的每一格都切成单张 | `image split` |
| 多张图拼成一张格板 | `image grid` |
| 几张图并排对照查看 | `image side` |
| 判断两张图是否相同、差在哪里 | `image diff` |
| 把一张图的一块原样换进另一张图 | `image replace` |
| 把带透明的图叠加到另一张图上 | `image composite` |
| 缩放到指定尺寸 | `image fit` |
| 查尺寸、32倍数、透明占比、主体精确 bbox、四周留白与主色 | `image inspect` |
| 校验渲染序列帧编号连续、文件头尾完整、分辨率一致与可选黑帧抽检 | `image check-seq` |
| 对纯绿/品红/纯色底原图做边界漫水抠像、去溢色与紧致裁边 | `image chroma-key` |
| 按透明通道连通域自动拆出精灵或道具拼版 | `image split-sprites` |

## image crop

从一张图里取一块。三种给范围的方式，只能用一种：

```bash
# 按坐标
uv run {scripts}/media.py image crop --input {输入} --output {输出} --box {x},{y},{宽},{高}
# 按格板第几行第几列，从 1 起；格间隔和外边距按格板实际情况给
uv run {scripts}/media.py image crop --input {输入} --output {输出} --grid {行数},{列数} --cell {行},{列} [--gap {间隔}] [--margin {边距}]
# 按宽高比居中取最大范围
uv run {scripts}/media.py image crop --input {输入} --output {输出} --ratio {宽}:{高}
```

- 输出里会写出实际裁切范围，记下来便于复现。
- 不知道坐标时，先用读图工具看图，按显示比例换算到原图像素再裁，裁完看一眼输出确认。

## image split

把格板按行列全部切开，输出 `{前缀}-r{行}c{列}.png`。任何一个输出已存在时整批拒绝。

```bash
uv run {scripts}/media.py image split --input {格板} --out-dir {已存在的目录} --prefix {前缀} --grid {行数},{列数} [--gap {间隔}] [--margin {边距}]
```

格宽不是整数时，命令按四舍五入分配每格边界，输出里列出每格的实际范围。

## image grid

多张图拼成格板。`--input` 按从左到右、从上到下的顺序重复给出，至少 2 张。

```bash
uv run {scripts}/media.py image grid --input {图1} --input {图2} ... --output {输出} --cols {列数} [--cell {宽}x{高}] [--gap 16] [--bg "#808080"]
```

- 格子尺寸默认取第一张图的尺寸。尺寸不同的图等比缩放后居中放入，输出里列出被缩放的是第几张。
- 默认中性灰底、16 像素间隔，格内不加任何文字。

## image side

几张图缩到同一高度后并排，用于对照查看，例如把视频抽帧与脸部定妆放在一起检查。

```bash
uv run {scripts}/media.py image side --input {图1} --input {图2} ... --output {输出} [--height 1024] [--gap 16] [--bg "#808080"] [--label {标签1} --label {标签2} ...] [--font {字体文件}]
```

- 给 `--label` 时数量必须与图片数相同。标签颜色随底色自动取黑或白。
- 标签含中文时，命令自动查找系统中的中文字体，找不到时报环境缺失，此时用 `--font` 指定字体文件。
- 这张图只用于查看，不要作为生成的参考输入。

## image diff

逐像素对比两张同尺寸的图，只读输入，不改它们。

```bash
uv run {scripts}/media.py image diff --a {图A} --b {图B} [--region {x},{y},{宽},{高}] [--tolerance 0] [--heatmap {热图输出.png}]
```

- 输出：平均误差、最大误差、PSNR、超出容差的像素数和比例。完全相同时 PSNR 显示「无穷大」。
- 给 `--region` 时分别报告区域内和区域外，并给出「区域外是否一致」。用来证明只改了指定区域。
- `--tolerance` 是单个通道差值超过多少算不同，默认 0，表示逐像素完全一致。
- `--heatmap` 输出差异热图，越亮差得越多，必须是 PNG 等无损格式。
- 两张图尺寸不同时拒绝，先用 `image crop` 或 `image fit` 统一尺寸。

## image replace

把来源图的一个矩形区域原样换进底图，不做任何混合。用于格板只重做一格时合版。

```bash
uv run {scripts}/media.py image replace --base {底图} --source {来源图} --output {输出.png} --box {x},{y},{宽},{高} [--from {来源x},{来源y}]
```

- `--box` 是底图里被替换的范围，`--from` 是来源图里对应范围的左上角，默认与 `--box` 相同。
- 输出必须是 PNG 等无损格式。
- 命令写出结果后会重新读取，逐像素核验替换范围之外与底图一致，不一致时不写出结果并报错。

## image composite

按像素合成：底图不透明时，结果等于「底图 × (1 − α) + 叠加图 × α」，α 由叠加图的透明通道、遮罩和不透明度相乘得到。底图本身半透明时，按标准的叠加算法同时计算颜色和透明度。

```bash
uv run {scripts}/media.py image composite --base {底图} --overlay {叠加图} --output {输出.png} --at {x},{y} [--mask {灰度遮罩}] [--opacity 1]
```

- `--at` 是叠加图左上角在底图里的位置，叠加图必须整块落在底图范围内。
- 叠加图没有透明通道且不给遮罩、不透明度为 1 时，叠加范围被整块覆盖。
- `--mask` 尺寸必须与叠加图相同，白色处显示叠加图，黑色处保留底图，灰色按比例混合。
- 输出必须是 PNG 等无损格式。命令会核验叠加范围之外与底图逐像素一致。
- 合成只保证像素运算正确，光线、透视和边缘是否自然需要看图判断。

## image fit

缩放到目标尺寸，三种方式三选一，默认 contain：

```bash
uv run {scripts}/media.py image fit --input {输入} --output {输出} --size {宽}x{高} [--mode contain|cover|stretch] [--bg "#808080"]
```

| 方式 | 结果 |
| --- | --- |
| contain | 等比缩放到完全放进目标尺寸，空出的部分补底色 |
| cover | 等比缩放到填满目标尺寸，居中裁掉多出的部分 |
| stretch | 直接拉伸到目标尺寸，比例不同时会变形，命令会提示 |

目标尺寸不是 32 的倍数时命令会提示，因为部分视频与图像生成模型要求宽高为 32 的倍数。

## image inspect

只读体检图片元信息、透明留白与主色，不写任何文件。

```bash
uv run {scripts}/media.py image inspect --input {图片} [--bg-tolerance 12] [--top-colors 5]
```

- 报告宽高、宽高比、是否 32 倍数、格式、颜色模式、文件字节与透明像素占比。
- 自动计算有效主体边界框 `x,y,w,h` 与四周留白像素：有透明像素时按透明通道判定，无透明通道且四角底色一致时按 `--bg-tolerance` 判定。输出的主体范围可直接传给 `image crop --box` 去边。
- 在不透明像素上提取 Top-K 主色 HEX 与占比，便于 UI 配色或品牌视觉对齐。

## image check-seq

只读校验渲染序列帧目录，快速发现缺帧、0 字节、截断 PNG/JPEG、分辨率不一致与可选全黑帧。

```bash
uv run {scripts}/media.py image check-seq --in-dir {帧目录} [--pattern {模板或通配}] [--expected-count {总帧数}] [--start-index {起号}] [--size {宽}x{高}] [--min-bytes 64] [--check-black] [--black-luma 4.0]
```

- 默认仅读取二进制文件头与文件尾（PNG 检查 `IHDR` 与 `IEND` 块，JPEG 检查 `SOI` 与 `EOI` 标记），上千帧秒级完成。
- 自动识别统一补零的 FFmpeg 序列模板（如 `frame_%05d.png`），可直接交给 `video deliver --seq-dir` 使用。
- `--check-black` 开启后对每帧缩略图测平均亮度，低于 `--black-luma` 记入警告列表，不判为文件损坏。

## image chroma-key

面向纯绿底、纯品红底或指定纯色底（`#RRGGBB`）素材的确定性数学抠像，不适用于自然背景照片。

```bash
uv run {scripts}/media.py image chroma-key --input {原图} --output {输出.png} [--key green|magenta|#RRGGBB] [--low {下阈值}] [--high {上阈值}] [--strong {强背景阈值}] [--edge-band 4] [--trim-pad {留白像素}] [--keep-interior]
```

- 采用边界 4 连通漫水策略识别背景。
- `green` / `magenta` 模式默认同时穿透高纯度封闭绿幕孔洞（如提手镂空），主体内部有亮绿/亮品红元素需保留时加 `--keep-interior`。
- `green` / `magenta` 模式自动执行边缘溢色钳制，`#RRGGBB` 纯色模式自动对半透明边缘执行背景色反混去白边/黑边。
- 给 `--trim-pad` 时自动按有效透明通道紧致裁边并保留指定像素留白。
- 输出必须为 `.png`、`.webp`、`.tif` 或 `.tiff`。

## image split-sprites

按透明通道 4 连通域自动拆出道具或角色拼版，逐个屏蔽邻近精灵边缘像素并原子落盘。`--prefix` 与 `--names` 二选一。

```bash
# 按序号命名（前缀-01.png, 前缀-02.png ...）
uv run {scripts}/media.py image split-sprites --input {透明拼版.png} --out-dir {已存在的目录} --prefix {前缀} [--alpha-thresh 40] [--min-area 200] [--pad 6] [--row-band {行聚类像素}]

# 按显式名称命名（名称数必须与检出精灵数严格一致）
uv run {scripts}/media.py image split-sprites --input {透明拼版.png} --out-dir {已存在的目录} --names {名1,名2,...} [--alpha-thresh 40] [--min-area 200] [--pad 6] [--row-band {行聚类像素}]
```

- 输入必须已有透明背景（非透明原图先用 `image chroma-key` 去底）。
- 按从上到下、从左到右自动聚类排序。
- 给 `--names` 时名称数必须与检出精灵数严格一致，否则拒绝写出且不留任何文件。
