# 图片

命令用 `uv run {scripts}/media.py image <命令> [参数]` 执行，`{scripts}` 指本 skill 的 `scripts` 目录。首次运行时 uv 会自动安装 Pillow 和 numpy。

通用规则：

- 输出必须是还不存在的文件，所在目录必须已存在。已存在时命令拒绝执行，换一个文件名。
- 结果先存进临时文件，保存成功后才放到输出位置，失败时不留下半成品。`image split` 全部格子都存成功后才一起放进输出目录。
- 坐标原点在左上角，范围写成 `x,y,宽,高`，单位是像素。范围超出图片时命令拒绝，不自动截断。`--gap`、`--margin` 不能为负。
- 每条命令都可以先加 `--dry-run`，只检查参数和输入、显示将要做什么，不写文件。
- 加 `--json` 输出固定结构，供程序读取。
- 退出码：0 成功，2 参数错误，3 输入或核验不满足，4 环境缺失。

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
- 不知道坐标时，先用读图工具看图，按显示比例换算到原图像素，再裁；裁完看一眼输出确认。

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
uv run {scripts}/media.py image side --input {图1} --input {图2} ... --output {输出} [--height 1024] [--label {标签1} --label {标签2} ...] [--font {字体文件}]
```

- 给 `--label` 时数量必须与图片数相同。标签颜色随底色自动取黑或白。
- 标签含中文时，命令自动找系统里的中文字体；找不到时报环境缺失，用 `--font` 指定字体文件。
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

目标尺寸不是 32 的倍数时命令会提示，因为 MiniMax H3 要求宽高是 32 的倍数。
