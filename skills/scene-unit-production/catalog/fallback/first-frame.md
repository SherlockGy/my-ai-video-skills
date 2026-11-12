# 首帧与首尾帧

整个镜头从一张已确认的静帧出发，需要时在结尾落到另一张静帧。这个入口不接角色和场景参考图，身份和画风完全来自首帧。

## 入口

| 项目 | 取值 |
| --- | --- |
| 节点 | `MiniMaxH3ImageToVideo`，`first_frame` 接首帧，`last_frame` 接可选的尾帧 |
| 权重 | FL2VA 的 BF16 权重，与多参考使用的 Ref2VA 不是同一个文件 |
| 采样 | 20 步，不启用加速 LoRA |
| 镜头数 | 一段只做一个镜头 |

## 准备静帧

1. 用 `asset add` 登记首帧和需要的尾帧，命名为 `镜头-S{镜号}-首帧`、`镜头-S{镜号}-尾帧`，类型文件写 `shot-still.md`。打印选择审计句式后读取 [../assets/README.md](../assets/README.md)，进入镜头静帧制作。用户验收、文件进入 `已确认/` 后才能接入。
2. 首帧和尾帧的宽高与成片完全相同。
   - `first_frame` 会被拉伸到画布，不保持比例。
   - `last_frame` 是居中裁切。
   - 比例不一致时夹角和站位会改变，提交前对齐比例和画面边缘。尺寸不对时用 `uv run {media}/media.py image fit --size {宽}x{高} --mode cover` 生成一个符合尺寸的新版本，经用户确认后再用。`{media}` 指仓库里 media-tools skill 的 `scripts` 目录，与本 skill 同级。
3. 尾帧只在终点表情、姿态或剪接位置必须对齐时才加。允许自然收束时，把结尾动作写进提示词。
4. 尾帧从已认可的首帧做局部编辑得到，首尾共用画幅和场景关系。

## 帧数

这个入口的帧数规则和多参考相同，`video plan` 输出的帧数可以直接用。下面是这个节点的额外行为。

- `MiniMaxH3ImageToVideo` 会把请求长度向上对齐到 17 的倍数加 5，尾帧条件放在模型的最后一帧。例如请求 40 帧会对齐到 56 帧，裁回 40 帧时只保留开头一段。
- 要让成片保留尾帧所在的位置，让该镜头的输出长度等于合法帧数，再从其他镜头调整总时长。
- 只要求剪接点时可以按目标裁切，在预览里核对动作终点。
- 采样长度与成片保留帧数分开记录。输出秒数等于实际帧数除以 24。
- 极短的切入反应可以把同一张静帧重复到目标帧数，不做视频生成。静帧先缩放到成片尺寸再重复。

## 提示词

全文英文。第一行是固定的对齐指令，空一行后写三节。

只有首帧：

~~~text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] 3D CG, cinematic, {角色} shown in <Picture 1> remains {位置}, preserving {her/his} appearance, clothing, position, and the room layout. {画风卡的角色造型句} {画风卡的面部光线句} {从首帧状态接下去的动作}. {中间变化}. {结束状态}. {运镜}.

overall_soundscape: {1 到 4 句}

non_diegetic_music: {1 到 3 句，没有配乐写 N/A}
~~~

首帧加尾帧，`{S.SS}` 是有效时长，保留两位小数：

~~~text
How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {S.SS}-second mark of the target video.

integrated_multimodal_description: [Shot 1] 3D CG, cinematic, {角色} begins in the position and framing established by Picture 1. {画风卡的角色造型句} {从首帧到尾帧的可见变化，按先后写} and settles into the expression, pose, and composition established by Picture 2 at the end of the shot. {运镜}.

overall_soundscape: {1 到 4 句}

non_diegetic_music: {1 到 3 句，没有配乐写 N/A}
~~~

写法规则：

- 首帧写的是画面里已经存在的状态，动作从下一拍开始。例如已经握住道具，就写握紧、抬起或放下。
- 短镜头把关键动作放在前段。
- 接了尾帧时，写清中间怎样过渡到终点，不重复描述两张静态画面。
- 写明要保持的脸、服装、场景和光向。
- 表情的写法、运镜词和声音两节的规则同步骤 4。

## 质检重点

- 第一帧与首帧一致，接了尾帧时最后一帧与尾帧一致。
- 镜头后半段的脸仍与脸部定妆是同一张脸，画风没有偏离。这个入口没有参考图，后半段最容易漂移。
- 与前后相邻段的接点连续。
