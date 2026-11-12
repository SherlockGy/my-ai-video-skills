# 参考视频

把一段视频作为参考接入，让镜头跟随它的运镜、切镜节奏或表演。角色和场景的参考图照常接入，外观仍由图片提供。

## 入口

| 项目 | 取值 |
| --- | --- |
| 节点 | `MiniMaxH3ReferenceToVideo`，参考视频接 `ref_video_1` 到 `ref_video_3` |
| 权重与采样 | Ref2VA BF16、20 步、不启用加速 LoRA，其余同步骤 4 的固定配置 |
| 数量 | 最多 3 段参考视频 |

## 参考视频的来源

| 来源 | 借用的内容 |
| --- | --- |
| 要复刻的源片片段 | 运镜轨迹、切镜节奏、动作与表演节拍 |
| 用户自己录制的表演 | 面部表演和头部动作 |
| 白模预演的渲染视频 | 机位、走位和运镜 |

## 准备参考视频

参考视频要先成为资产：用 `asset add --type-file 用户提供 --status 待用户提供` 登记，例如 `镜头-S06-参考视频-表演`，用户给出或确认后用 `asset prior` 存入。登记提示词时用 `--ref` 给出，命令按扩展名编为 `<Video N>`。

- 帧率转换为 24。节点按 24 帧每秒读取，不读元数据。
- 每段 2 到 15 秒，不少于 5 帧。超出 `length` 的帧会被裁掉。
- 只截取要借用的那一段，不带无关内容。
- 参考视频自带的声音默认不使用。需要用它的音轨时，把音轨接到同编号的 `ref_video_audio_N`，并确认 `vae` 和 `audio_vae` 都已接入。

## 提示词

沿用步骤 4 的六节结构和画风卡固定句。按借用的内容选择写法。

只借运镜和切镜节奏，包括白模预演：

~~~text
subject_definitions 增加：
<Video 1> is the camera-movement and cut-timing reference for the target video. It provides camera position, blocking, and camera movement only.

retention_analysis 增加：
<Video 1> (camera movement and cut timing): weak_reference - only the camera path, blocking, and the timing of cuts are followed.

detailed_description 的对应镜头里写：
the camera follows the {推近、环绕等} path of <Video 1>
~~~

借动作或表演：

~~~text
subject_definitions 把角色定义改为：
<Subject 1> is {角色的简短描述} whose face comes from <Picture 1>, whose body proportions, hairstyle, and outfit come from <Picture 2>, and whose {facial performance and head motion / walking motion} come from <Video 1>. {画风卡的角色造型句}

retention_analysis 的角色一行改为：
<Subject 1> (appears in [Shot 1]): fully_preserved - the face of <Picture 1>, the hairstyle, and the outfit are retained, and the performance timing of <Video 1> is followed.
~~~

- `summary` 的任务类型仍为 `[reference generation]`。
- 参考视频里的人物外观不在定义里引用，角色的脸、服装和画风只来自图片参考。
- 借表演时，角色造型句必须保留，并在镜头里写出「保持造型」的短语。真人表演的嘴型和面部阴影容易把画风带向真人。

## 质检重点

- 运镜、切点或表演节拍与参考视频一致。
- 参考视频里的人物外观、服装和背景没有被带进画面。
- 借真人表演时，重点检查 H2 画风：嘴角拉开的幅度、鼻唇沟和眼下阴影。
