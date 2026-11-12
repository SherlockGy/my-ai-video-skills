# 关键帧固定

在多参考的基础上，把一张已确认的静帧固定到时间轴的某个时间点，视频在那一刻经过这张画面。角色和场景的参考图照常接入。

## 入口

| 项目 | 取值 |
| --- | --- |
| 工作流 | 多帧参考工作流，对应官方模板 `video_minimax_h3_multiframe_reference` |
| 节点 | `MiniMaxH3ReferenceToVideo` 加串联的 `MiniMaxH3AddGuide` |
| ComfyUI 版本 | 0.34.0 及以上 |
| 权重与采样 | Ref2VA BF16、20 步、不启用加速 LoRA，其余同步骤 4 的固定配置 |

## 准备关键帧

1. 关键帧必须是成品画面。白模截图和草图不能直接固定，先做成静帧。
2. 用 `asset add` 登记这张关键帧，命名为 `镜头-S{镜号}-关键帧`，有多张时加时间点作细分，类型文件写 `shot-still.md`。
3. 打印选择审计句式后读取 [../assets/README.md](../assets/README.md)，进入镜头静帧制作。用户验收、文件进入 `已确认/` 后才能接入。
4. 关键帧的画幅和分辨率与成片完全相同。

## 接线

1. `MiniMaxH3ReferenceToVideo` 输出的 `positive` 和 latent 接入 `MiniMaxH3AddGuide`。
2. 关键帧接 `MiniMaxH3AddGuide` 的 `image`，并接入 `vae`。
3. `frame_idx` 填「时间点秒数 × 24」取整。负值表示从结尾倒数。
4. `frame_idx` 加上关键帧的帧数必须在生成时长之内。
5. 多个关键帧时串联多个 `MiniMaxH3AddGuide`，`positive` 依次相连，最后接入 `BasicGuider`。
6. 只接到 `MiniMaxH3AddGuide` 的图，文本编码器看不到。把同一张关键帧也接进 `ref_images` 的一个空位，提示词才能用 `<Picture N>` 引用它。
7. 工作流加载的是 `prompt video` 留存在 `提示词/参考文件/` 里的那一份。

常用位置：

| 目的 | `frame_idx` |
| --- | --- |
| 固定镜头第一帧 | 0 |
| 固定镜头中途某一刻 | 该时刻秒数 × 24 |
| 固定镜头最后一帧 | -1 |

## 提示词

沿用步骤 4 的六节结构，做三处改动。

`subject_definitions` 给关键帧单列一条：

~~~text
<Picture {N}> is the first frame of [Shot 1], showing <Subject 1> {位置与姿态}.
<Picture {N}> is the keyframe of [Shot 1] at {MM:SS.mmm}, showing <Subject 1> {该时刻的表情与姿态}.
<Picture {N}> is the last frame of [Shot 1], showing <Subject 1> {终点表情与姿态}.
~~~

`summary` 的任务类型改为 `[keyframe completion + reference generation]`。

`retention_analysis` 加一行，`detailed_description` 在对应位置用自然语句引用：

~~~text
<Picture {N}> ([Shot 1] first frame): fully_preserved - composition, position, posture, and lighting are retained.

the shot begins from <Picture {N}>
the shot's keyframe corresponds to <Picture {N}>
the shot ends on <Picture {N}>
~~~

镜头描述要写清从上一状态怎样过渡到关键帧，以及经过关键帧之后怎样继续。

## 质检重点

- 关键帧所在时间点的画面与关键帧一致。
- 关键帧前后各 6 帧没有跳变、闪烁和身份突变。
- 关键帧之外的时间段，身份和画风仍与脸部定妆一致。
