# 步骤 4：多参考生视频

把分镜表切成段，每段用 MiniMax H3 的参考生视频入口一次生成多个镜头。这是默认路线。分镜表「路线」列不是「多参考」的镜头不在本步骤生成，转入 [fallback.md](fallback.md)。

前置条件：进度台账「进度」表步骤 1、2、3A、3B 均为「已确认」。提交视频渲染按本次任务的授权和暂停状态执行。

本文件的命令用配套脚本执行：`uv run {scripts}/scene.py <命令>`，`{scripts}` 指本 skill 的 `scripts` 目录。第一次进入本步骤时执行 `progress set --step 4 --status 进行中`。

提示词的写法依据 MiniMax H3 官方的两份提示词指南：参考模式的六节结构，以及基础模式里镜头、运镜、说话人、对白和声音的通用格式。

## 1. 固定配置

| 项目 | 取值 |
| --- | --- |
| 入口 | 本地 ComfyUI，节点 `MiniMaxH3ReferenceToVideo` |
| 扩散模型 | Ref2VA BF16 权重。文件名、文本编码器和 VAE 以配套工作流仓库 my-ai-video-workflows 的模型清单为准 |
| 加速 LoRA | 不启用，工作流里的 Lightning LoRA 开关保持关闭 |
| 采样步数 | 20 |
| 引导 | `BasicGuider`，`cfg` 为 1，没有负面提示词 |
| `ref_image_size` | `match` |
| 帧率 | 24 |
| 宽高 | 进度台账「基本信息」里的画幅，宽和高都是 32 的倍数 |
| `vae` 和 `audio_vae` | 都接入 `MiniMaxH3ReferenceToVideo`。不接 `vae` 时参考图只作用于文本编码器，不产生参考条件 |
| 风格 LoRA | 不使用。项目必须使用时强度不超过 0.5 |

提交前在工作流里核对实际加载的模型、编码器、VAE、节点版本和输入文件与上表一致，用运行日志核对 GPU 后端。只有步骤 5 的重跑规则可以改动 `ref_image_size`，其他项不改。

## 2. 分段

一段是一次生成。按下面的规则把 `分镜表.md` 切成段：

- 段内镜头在分镜表中连续，段边界落在镜头切点。
- 每段 1 到 4 个镜头，合计时长不超过 15 秒。合计不足 5 秒时按 5.17 秒生成，定为成片时裁到需要的帧数。
- 「路线」列不是「多参考」的镜头单独成段。
- 段内所需参考图超过 9 张时，把段拆小，减少段内的机位数。

每段执行一次：

```bash
uv run {scripts}/scene.py video plan --scene {场景目录} --shots S01-S03 --durations 4,4,4.25 [--route {路线}]
```

- 命令算出段名、合法帧数、切点时间和各镜的帧范围，登记进度台账的分段表，并建立 `提示词/视频/{段名}.md`。
- 段名按镜号范围命名：`段-S01-S03`，只有一个镜头时为 `段-S04`。
- `--route` 不写时为多参考。其他路线的段在步骤 6 处理。
- 合法帧数是 17 的倍数加 5，在 124 到 362 之间，命令取不小于「合计秒数 × 24」的最小值，多出的帧归入最后一个镜头。
- 输出里的帧数填进工作流的 `length`，切点时间用于提示词，各镜帧范围用于质检抽帧。
- 合计超过 15.08 秒、镜头数和时长个数不一致、镜头已经属于别的段时，命令拒绝执行。

段需要拆小时，用 `--split-from {原段名}` 为每个部分重新执行 `video plan`，原段自动标为已拆分。

## 3. 分配参考位

每段只接这一段的镜头用得到的图。按下面的固定顺序接入 `ref_image_1` 到 `ref_image_9`，接入顺序就是提示词里 `<Picture N>` 的编号。

| 顺序 | 图 | 接入条件 |
| --- | --- | --- |
| 1 | 每个出镜角色的脸部定妆 | 始终接入 |
| 2 | 该角色的人物主体图 | 段内该角色有中近景、中景、全景或远景镜头 |
| 3 | 段内用到的每个机位的空景，按机位字母顺序 | 始终接入 |
| 4 | 段内角色所在位置的定位图 | 始终接入 |
| 5 | 分格参考板 | 只在步骤 5 的重跑规则要求时接入 |

- 按资产台账的「镜头覆盖」表确定本段每个镜头需要的资产。
- 只用先验或已确认的当前版本。同一属性不接两个版本的图。
- 不接段内没有镜头用到的图。参考图越多，图与图之间的细小矛盾越多，身份越不稳。
- 音色参考接 `ref_audios`，见第 5 节。

## 4. 写提示词

H3 的参考模式提示词由六节组成，按顺序是 `subject_definitions`、`summary`、`retention_analysis`、`detailed_description`、`overall_soundscape`、`non_diegetic_music`。全文用英文写，对白和画面内可见的文字保持原语言。

`detailed_description` 的总体要求：

- 每个镜头按分镜表这一镜的逐秒节拍，按时间顺序写成一段连贯的英文，不跳过任何一秒。H3 对指令的跟随较好，节拍里的动作、镜头、位置和声音可以几乎逐条写进去。
- 写这一镜所用机位的空间锚点：关键陈设在画面里的位置、角色在画面里的位置、主光来自画面哪一侧。原样取自 `空间设计.md` 的机位表。
- 写具体的画面和声音，不用 beautiful、amazing 这类空泛的形容词。
- 各镜描述的总时长与这一段的帧数对应，切点时间用 `video plan` 输出的值。

### 模板

~~~text
subject_definitions:
<Subject 1> is {角色的简短描述} whose face comes from <Picture 1> and whose body proportions, hairstyle, and outfit come from <Picture 2>: {发型}, {服装}, {标志特征}. {画风卡的角色造型句}
<Picture 2> is a four-panel reference sheet of <Subject 1> on a flat grey background: a large front half-body view on the left, then full-body front, side, and back views from left to right. The face area of the small full-body front view is left blank on the sheet; the face of <Subject 1> always follows <Picture 1>.
<Subject 2> is the {场景名} environment. <Picture 3> shows it from camera position A, {该机位可见的陈设}. <Picture 4> shows the same room from camera position B, {该机位可见的陈设}.
<Picture 5> is a blocking reference for [Shot 1], defining where <Subject 1> {sits/stands} and {her/his} distance to {陈设}.

summary:
[reference generation] The target video shows <Subject 1> in <Subject 2> across {镜头数} shots: {用一两句概括各镜头的先后内容}.

retention_analysis:
<Subject 1> (appears in [Shot 1], [Shot 2], ...): fully_preserved - the face of <Picture 1>, the hairstyle, and the outfit are retained in every shot.
<Picture 2> (reference sheet for body and outfit): partially_preserved - body proportions, hairstyle, and outfit are retained; the face always follows <Picture 1>.
<Subject 2> (appears in [Shot 1], [Shot 2], ...): fully_preserved - {锚定陈设}, the wall color, and the {主光描述} are retained from each camera position.
<Picture 5> (blocking reference for [Shot 1]): fully_preserved - position, posture, and distance to {陈设} are retained.

detailed_description:
{画风卡的画风开场句} {画风卡的表演强度句}
[Shot 1] {景别} from camera position {机位}, matching the view of <Picture {N}>; {这个机位的空间锚点：陈设在画面里的位置、主光来自哪一侧}. {角色首次出现：特征、画面里的位置、用陈设描述的位置、当前动作}. {画风卡的面部光线句} {起始状态}. {镜内变化}. {结束状态并保持到切点}. {运镜}. {同步声音}.
[Shot 2] At {MM:SS.mmm}, the camera cuts to {景别} from camera position {机位}, matching the view of <Picture {N}>. {……}

overall_soundscape:
{1 到 4 句，环境声和动作声}

non_diegetic_music:
{1 到 3 句配乐描述，没有配乐写 N/A}
~~~

### 各节的写法

- `subject_definitions`
  - 只用来定义角色或场景外观的图不单列条目，写进对应的 `<Subject N>` 定义里。
  - 多格的人物主体图和定位图各自单列一条 `<Picture N>`。分格参考板同样单列，并逐格写明内容和顺序。
  - 定位图的条目列出段内角色处在该位置的所有镜头，只定义位置、姿态和与陈设的距离，不定义视角。视角由各镜头指向的机位空景决定。
  - 同一角色、同一场景的定义句，在本场景的所有段里逐字相同。
  - 一段不接人物主体图时，删去 `<Picture 2>` 相关的句子，其余编号顺延。
- `summary`
  - 以方括号里的任务类型开头。只有参考图时写 `[reference generation]`，接了音色参考写 `[reference generation + audio reference]`。
  - 只使用已定义的标签。
- `retention_analysis`
  - 每个标签一行，写保留了什么，不写说话人编号。
- `detailed_description`
  - 开头先写画风开场句，紧接着写表演强度句，再写 `[Shot 1]`。两句都从画风卡原样取。
  - `[Shot 1]` 不写时间。之后每镜以 `[Shot N] At MM:SS.mmm, the camera cuts to` 开头。
  - 切点时间是该镜之前各镜时长的累加，严格递增，小于本段时长，只写单一时间点。
  - 每镜按固定顺序写：景别与机位并指明对应的空景，空间锚点，角色位置，按逐秒节拍写起始状态、镜内变化和结束状态，运镜，同步声音。
  - 角色首次出现时写出外观特征、位置和动作，并附上角色造型句和面部光线句。之后的镜头只用标签。
  - 回到用过的机位时，写明与之前哪一镜是同一位置和姿态。
  - 全节 350 到 500 个英文单词。写不下时把段拆小。
- 只写要出现的内容，不写禁止项。禁止类的写法会把不想要的概念带进画面。
- 中近景及更近的镜头写 `a shallow depth of field keeps the background softly blurred`。

### 表情的写法

- 按眉、眼、嘴、面颊的顺序写具体动作，一镜只有一个主要变化。
- 到达终点表情后写 `holds the expression until the cut`。
- 幅度大的表情同时写出保持不变的造型，用画风卡角色造型句里的五官描述：
  - 游戏 CG，例如 `her eyes curve into crescents while keeping their large clear shape`、`her cheeks lift and stay round and smooth`。
  - AI 数字人，例如 `her eyes curve while keeping their natural almond shape`、`her skin stays flawless and smooth`。
- 照分镜表写目标表情的实际幅度，强弱用五官动作表达，不单独加削弱或放大幅度的形容词。全段的强度由画风开场句之后的表演强度句统一约束，按画风卡的档位取。
- 没有对白的镜头写清嘴的状态，例如 `her lips remain closed`。
- 不写 tears、teardrops、crying、glistening eyes 这类词，否定的写法也不写：`tears that do not fall` 照样会生成泪滴。只有分镜表明确要求流泪的镜头才写，并写清泪水在哪里、什么时候出现。
- 一段里没有流泪的镜头时，在表演强度句之后加一句：`{Her/His} eyes stay clear and bright and {her/his} cheeks stay clean and dry in every shot.`
- 相邻镜头里相近的情绪，例如嫌弃与委屈，用不同的头部姿态写开：嫌弃写抬下巴、从鼻尖往下看，委屈写低头、眼神垂向一侧。

### 运镜词

| 分镜表 | 提示词 |
| --- | --- |
| 固定 | `The camera holds a static shot` |
| 轻微晃动 | `shakes slightly` |
| 推近、拉远 | `pushes in`、`pulls out` |
| 左摇、右摇 | `pans left`、`pans right` |
| 上摇、下摇 | `tilts up`、`tilts down` |
| 左移、右移 | `trucks left`、`trucks right` |
| 升、降 | `pedestals up`、`pedestals down` |
| 环绕 | `moves in an arc shot around` |
| 跟随 | `follows in a tracking shot` |
| 幅度小、大 | `with small amplitude`、`with large amplitude` |
| 速度慢、快 | `at slow speed`、`at fast speed` |

中等幅度和常速不写。运镜写成镜头内的一句自然英语，不在句末堆标签。

声音两节和对白的写法见第 5 节。

### 示例

场景为后台化妆间，一段 3 个镜头，时长 4 秒、4 秒、4.25 秒，`length` 取 294。接入顺序为脸部定妆、人物主体图、机位 A 空景、机位 B 空景、定位图。画风卡为游戏 CG 类别、外放档，这一段没有接表情板。

~~~text
subject_definitions:
<Subject 1> is the young woman whose face comes from <Picture 1> and whose body proportions, hairstyle, and outfit come from <Picture 2>: long dark hair in a low ponytail, a cream knit cardigan over a white camisole, and small pearl earrings. She keeps the designed facial proportions of <Picture 1>: large clear eyes with bright irises, a small soft nose, a small neat mouth, and smooth rounded cheeks with gentle shading.
<Picture 2> is a four-panel reference sheet of <Subject 1> on a flat grey background: a large front half-body view on the left, then full-body front, side, and back views from left to right. The face area of the small full-body front view is left blank on the sheet; the face of <Subject 1> always follows <Picture 1>.
<Subject 2> is the backstage dressing-room environment. <Picture 3> shows it from camera position A, with the east wall and a clothes rack behind the chair. <Picture 4> shows the same room from camera position B, with the right side of the bulb-lit mirror and the east wall.
<Picture 5> is a blocking reference for [Shot 1], defining where <Subject 1> sits and her distance to the dressing table.

summary:
[reference generation] The target video shows <Subject 1> in <Subject 2> across three shots: she notices the camera with mild surprise, breaks into a wide smile in close-up, then switches to a mock-angry stare and relaxes.

retention_analysis:
<Subject 1> (appears in [Shot 1], [Shot 2], [Shot 3]): fully_preserved - the face of <Picture 1>, the hairstyle, and the outfit are retained in every shot.
<Picture 2> (reference sheet for body and outfit): partially_preserved - body proportions, hairstyle, and outfit are retained; the face always follows <Picture 1>.
<Subject 2> (appears in [Shot 1], [Shot 2], [Shot 3]): fully_preserved - the bulb-lit mirror, the dressing table, the chair, the clothes rack, the wall color, and the warm key light are retained from each camera position.
<Picture 5> (blocking reference for [Shot 1]): fully_preserved - seat position, posture, and distance to the dressing table are retained.

detailed_description:
The target video is a high-end 3D CG game cinematic. The character has a designed, stylized face, while skin shading, hair strands, fabric, metal, the set, lighting, and depth of field are rendered with realistic detail. Each emotion is played out fully: one or two features lead it while her eyes stay open with life and her jaw line and lip shape stay intact.
[Shot 1] A medium close-up from camera position A, matching the view of <Picture 3>; a shallow depth of field keeps the clothes rack and the east wall softly blurred. <Subject 1>, the young woman with long dark hair in a low ponytail and a cream knit cardigan, sits on the chair in front of the dressing table as placed in <Picture 5>, her body turned toward the mirror and her face toward the camera. Soft, wrapping key light from the mirror bulbs falls on her face with gentle shadow transitions. She begins with a blank, bored look, chin resting on her right hand, eyes lowered. Her eyes lift and find the camera, her eyebrows rise slightly, and her lips part in mild surprise, then close; she holds the look until the cut. The camera holds a static shot and shakes slightly.
[Shot 2] At 00:04.000, the camera cuts to a close-up from camera position B, matching the view of <Picture 4>, with the lit mirror bulbs glowing out of focus at the right edge of the frame. <Subject 1> faces the camera at a three-quarter angle. Her eyebrows lift, her eyes curve into crescents while keeping their large clear shape, the corners of her mouth rise into a wide closed-lip smile, and her cheeks lift and stay round and smooth. She holds the smile until the cut. The camera pushes in with small amplitude at slow speed.
[Shot 3] At 00:08.000, the camera cuts back to a medium close-up from camera position A, matching the view of <Picture 3>. <Subject 1> sits on the same chair in the same posture as in Shot 1. Her smile drops; her eyebrows draw together and lower, her eyes narrow slightly while staying large and clear, and her lips press into a firm line as she stares at the camera in mock anger. After a beat her shoulders drop and her face relaxes to neutral, lips closed. The camera holds a static shot.

overall_soundscape:
Quiet backstage room tone with a faint electrical hum from the mirror bulbs continues throughout. Fabric rustles softly as she shifts on the chair.

non_diegetic_music:
N/A
~~~

## 5. 台词与配音

段内有对白、画外音或非语言人声时执行本节。

### 准备

1. 核准台词。
   - 从用户文本或参考片段核准逐字台词，记录说话人、语言、起止时间和该镜实际保留时长。
   - 字幕与转写互相核对，专名和短句单独确认。
   - 对白语言取进度台账「基本信息」里的对白语言，不翻译台词。
2. 正式角色对白由 H3 随画面联合生成。独立合成整句再贴音轨，只用于修复、替换或用户指定的后期配音。同一句话不同时用 H3 原生声音和外部合成声音。
   - 预先合成整条人声轨再让 H3 照着对口型，口型、表情和呼吸容易与声音脱节，听感不自然，只作为临时修复手段，不作为常规配音路线。
   - 嫌 H3 的声音平时，先按第 3 条重做音色参考。
3. 音色参考。
   - 每个说话人一段获授权的清晰 WAV，在资产台账里是先验或已确认的声音类资产，用 `--ref` 和图片一起登记进提示词档案。
   - 时长 10 到 20 秒，包含这个角色会用到的多种情绪，例如开心、疑问、委屈、生气、笑，句间留约 0.4 秒停顿。只有一种平稳语气的短参考，生成的声音也会偏平。
   - 一个说话人只用一段音色参考，说话人多时才能分清谁在说。
   - 手头是 `$local-voice-clone` 导出的 `.safetensors` 音色向量时，先按上一条的要求合成参考 WAV：每种情绪一句，每句合成 3 到 5 遍挑最有情绪的一遍，按句拼成一段 WAV，句间留约 0.4 秒停顿。由用户指定为先验资产后再用。
   - 工作流里音频接 `ref_audios`，并确认 `audio_vae` 已接入。图片编号与音频编号互相独立，视频自带的音轨先编号，独立音频接着编号。

### 提示词里的写法

音色参考提供音色，也会影响说话方式：H3 会跟随参考里的音色和语气起伏，但不会照搬参考里的台词。每一句的语气、语速、情绪仍然要写在提示词里，参考的起伏越大，提示词写的情绪越容易被演出来。

- `subject_definitions` 为每段音色参考加一行，说话人编号跟着目标视频里的说话人走：

  ```text
  <Audio 1> is the voice-timbre reference for <Subject 1> (S1).
  ```

- `summary` 的任务类型写 `[reference generation + audio reference]`。
- `retention_analysis` 加一行，用 `reference`，表示参考音色和说话方式、不复制原音频：

  ```text
  <Audio 1>: reference - the dialogue of <Subject 1> follows the voice timbre and expressive delivery of <Audio 1> without copying the original signal or its words.
  ```

  `retention_analysis` 里不写说话人编号。
- `detailed_description` 里的对白：
  - 说话人编号 `(S1)`、`(S2)` 按目标视频里实际开口的先后分配一次，之后每次开口都用同一个编号。从不出声的角色不分配编号。两人齐声说话写 `(S1,S2)`。
  - 说话人第一次开口时，在 `<d>` 前写清这个声音的稳定特征：角色类型、年龄感、性别、是否在画面中、音高、音色、语速、口音。之后再开口时只写这一句的语气变化。
  - 动作、语气和说话方式写在 `<d>` 外面。`<d>` 里只有语言标签和逐字台词，例如 `<d>[Chinese] 你看什么看。</d>`。
  - 台词里的句末标点只用句号、问号、感叹号，在 `</d>` 之前结束。不用省略号、波浪号和表情符号。听不清的部分写 `[unclear]`。
  - 停顿、拖长音、笑出声、叹气写在 `<d>` 外面，作为动作描述。
  - 台词绑定在画面里可见的动作上，例如「她放下手、看向镜头后说」，不只靠时间码。
  - 说话的镜头写口型动作，并保持脸部造型，例如 `speaking with small, neat mouth movements`。不说话的镜头写 `her lips remain closed`。
  - 一句台词跨过切点时，在前后两处的这句话都加 `<scenetrans>`，并写明声音延续，例如 `continues seamlessly across the cut`。
  - 台词被这一段的结尾截断时加 `<cutoff>`。按步骤 1 的拆镜规则，切点和段尾应落在句间停顿，正常情况下不出现。
- 画外音固定写法：

  ```text
  <Subject 1> (S1) says in an off-screen voiceover: <d>[Chinese] {逐字台词}</d> while her lips remain completely closed.
  ```

### 声音描述用词

按下表各维度挑需要的写，写在 `<d>` 前面。第一次开口写全稳定特征，之后只写变化的维度。

| 维度 | 英文写法示例 |
| --- | --- |
| 音高 | `a high, light voice`、`a low, warm voice` |
| 音色 | `a clear, bright voice`、`a soft, breathy voice`、`a slightly husky voice` |
| 语速 | `at a slow, unhurried pace`、`in quick, clipped phrases`、`at a measured pace` |
| 音量 | `in a near whisper`、`softly`、`loudly`、`shouts` |
| 情绪 | `with mock annoyance`、`in a teasing tone`、`with barely held-back laughter`、`with a tearful tremble` |
| 语调 | `with a rising, questioning intonation`、`in a flat, deadpan tone`、`drawing out the last word` |
| 呼吸与停顿 | `takes a short breath before speaking`、`pauses briefly after the first phrase` |

示例，同一说话人第一次和第二次开口：

```text
<Subject 1> (S1), a young woman with a clear, bright voice, a slightly high pitch, and a quick, playful pace, using the voice timbre referenced from <Audio 1>, lowers her hand from her mouth, looks into the lens, and says in a teasing tone, speaking with small, neat mouth movements, <d>[Chinese] 你还在拍啊？</d> Her lips close into a small smile.
...
<Subject 1> (S1) drops her voice to a near whisper with mock seriousness, leaning toward the lens, <d>[Chinese] 这段要剪掉。</d> Her lips remain closed afterwards.
```

### 声音两节

- `overall_soundscape` 写 1 到 4 句：整段的环境声、物理动作声和非语言人声。对白和随某一镜发生的声音写在 `detailed_description` 对应的镜头里，不在这里重复。只有用户要求全程静音才写 `N/A`。
- `non_diegetic_music` 只写角色听不到的配乐，1 到 3 句，写乐器、速度和强弱变化，不写情绪形容词。
- 生成结果里出现多余的人声时，在这两节里都把想要的声音明确写出。

### 配乐

按进度台账「基本信息」里的配乐方式写。H3 输出的是一条混好的立体声音轨，生成时带进去的配乐事后无法单独换掉或压低；每段又是分别生成的，各段的配乐会在切点处断开。所以除场景内音乐外，生成时都不让 H3 出配乐。

| 配乐方式 | `non_diegetic_music` | 其他写法 |
| --- | --- | --- |
| 拼接时统一加 | `N/A` | 无 |
| 场景内音乐 | `N/A` | 音乐作为场景里的声音，写进 `detailed_description` 对应镜头：来源、在画面哪里、音量、是否跨切点延续。跨切点时在前后两镜都写明继续播放 |
| 卡点 | `N/A` | 见下 |

配乐的来源：

- 用户想要参考片段里那种配乐时，不仿制原曲。原曲多半有版权，仿到旋律相近就有侵权风险。
- 记录原曲的速度、调性、配器类型和能量走向，交给用户：用户自己选曲，或用这些要素生成一首同风格的原创曲。
- 用于拼接的配乐必须是不含人声的独立音频文件。从参考片段里降噪或分离出来的配乐，会残留人声杂音，不用。

卡点方式：

1. 按这一段在整场里的位置截取配乐主音轨。
   - 起点是分镜表里这一段第一个镜头之前所有镜头的时长之和，长度是这一段的合计时长。
   - 截取命令：`uv run {media}/media.py audio cut --input {主音轨} --output {截取后的 WAV} --start {起点秒} --duration {长度秒}`，`{media}` 指仓库里 media-tools skill 的 `scripts` 目录，与本 skill 同级。截取后的文件只给工作流加载，不登记为资产。
2. 登记提示词时用 `--ref "{配乐主音轨资产名}@{版本}=节拍参考"` 留存完整主音轨，`--config-diff` 写明「音频参考截取主音轨 {起点} 到 {终点} 秒」。按这两项可以原样复现。
3. 提示词里写：

   ```text
   subject_definitions 增加：
   <Audio N> is the beat and rhythm reference for the target video. The actions, expression changes, and cuts follow its beat.

   retention_analysis 增加：
   <Audio N>: reference - the actions, expression changes, and cuts follow the beat and rhythm of <Audio N> without copying the signal.
   ```

   `summary` 的任务类型写 `[reference generation + audio reference]`。`detailed_description` 里把动作和表情变化写在对应的节拍上。
4. 拼接时铺上完整的配乐主音轨，从这场戏的第 0 秒对齐。

### 先试一句

先试含一句完整台词的段：

- 用字幕和转写核字，回放检查说话人、口型和剪接处有无截字。
- 比对音色时，用 media-tools 的 `audio loudnorm` 把参考与生成结果里的同一句统一到同一响度后回听。
- 多人对白出现说话人错位时，先把台词改绑到更明确的可见动作上重跑。仍然错位时，改为每个说话人单独生成音频，用 `fully_copy` 或 `partially_copy` 作为参考接入，这属于后期配音，须用户同意。
- 台词容不下时，调整说话时点、语速或镜头时长，再跑整段。

## 6. 登记提示词并生成

1. 提示词全文存成一个文本文件，登记提示词版本：

   ```bash
   uv run {scripts}/scene.py prompt video --scene {场景目录} --segment {段名} --text-file {提示词文件} \
     --ref "{资产名}@{版本}={职责}" --ref "..." \
     --source "{按步骤 4 的模板新写，或复用 段名@P版本}" --change "{相对上一版的改动，首版写无}" --config-diff "{与固定配置的差异，没有写无}"
   ```

   - `--ref` 按接入工作流的顺序给出，图片、音频按实际接入顺序写。命令按扩展名分别编出 `<Picture N>`、`<Audio N>`，输出里核对与提示词里用的标签一致。
   - 命令拒绝不是先验或已确认当前版本的输入，并把每个输入留存到 `提示词/参考文件/`。
   - 只换种子重跑时不需要新的提示词版本。
2. 选第一段试跑。按下面的顺序取第一个存在的：
   - 含拍摄镜子镜头的段。
   - 含幅度最大表情的段。
   - 含对白的段。
   - 第一段。

   试跑用独立预览或工作流副本，只把这一段连接到输出。
3. 工作流里加载 `提示词/参考文件/` 里的留存文件，`length` 填 `video plan` 输出的帧数。每段每轮生成 2 个版本，种子不同，其余输入完全相同。
4. 提交后保留任务标识并等待结果，不重复提交。
5. 每生成一个视频，登记为该段的新版本：

   ```bash
   uv run {scripts}/scene.py video submit --scene {场景目录} --segment {段名} --file {生成的视频} --prompt {提示词版本} --seed {种子} --round {轮次}
   ```

   文件复制进 `待审片/`，命名为 `{段名}_v{两位版本号}`，进度台账该段的版本表和提示词档案的产出表各加一行。
6. 两个版本都登记后，打印选择审计句式，读取 [qc.md](qc.md)。试跑段的审片结论经用户确认后，再回到本节生成其余各段。

试跑之后的生成顺序：

- 按分镜顺序逐段处理，一段定为成片后再开始下一段。
- 遇到路线不是多参考的段，打印选择审计句式，读取 [fallback.md](fallback.md) 处理这一段，定为成片后回到本节继续。
- 全部段定为成片后，按步骤 5 第 9 节做整场检查。

所有段使用相同的画幅和帧率。

视频文件的三个目录：

| 目录 | 放什么 |
| --- | --- |
| `待审片/` | 已生成、等待质检和用户审片的版本 |
| `成片/` | 用户确认要用的版本，每段只有一个当前成片 |
| `废片/` | 质检不通过、用户不要、落选或被新成片取代的版本 |

文件只在步骤 5 用户审片后由命令移出 `待审片/`。`废片/` 里的视频及其截帧不得作为首帧、关键帧或参考视频使用，也不删除。

用户只要配置、不要实跑时，完成提示词登记后停止，用 `log add` 记下这些段待实跑。

## 7. 记录的位置

| 内容 | 位置 | 谁写 |
| --- | --- | --- |
| 提示词全文、参考输入、配置差异、各提示词版本的产出 | `提示词/视频/{段名}.md` | `prompt video`、`video submit`、`video review` |
| 提示词的有效版本和当前成片 | `提示词/提示词索引.md` | 同上 |
| 分段表、每段的版本表（轮次、提示词版本、种子、所在目录、硬性项、总分、结论、用户意见） | 进度台账「视频生成与质检」 | `video plan`、`video submit`、`video review` |
| 每次生成、审片的流水 | 进度台账「流水」 | 同上 |

- 一个提示词版本指一套参考输入、一份提示词全文和与固定配置的差异，有任何改动就是新版本。
- 复用：给另一段写提示词时，先在提示词索引里找状态为已确认的视频提示词，以它的全文为起点，角色和场景的定义句逐字沿用，只改镜头内容，并在 `--source` 写明复用了哪一段的哪个版本。
- 进度台账里不写提示词正文。
