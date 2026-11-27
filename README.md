# AI 视频技能

用于角色短片的参考素材分析、分镜制作、视频入口选择和本地配音。每项技能的操作顺序、参考模板和脚本保存在对应目录。

## 技能

| 技能 | 适用类型 | 输入与产物 | 运行依赖 |
| --- | --- | --- | --- |
| [场景单元的分镜、资产与镜头生成](skills/scene-unit-production/SKILL.md) | 参考素材驱动的 AI 生视频（非代码渲染） | 一场戏的剧本或参考片段、角色与场景素材 → 分镜表、空间设计、角色与场景资产、多参考生成的各段镜头视频和质检记录 | Codex 内置生图，小云雀作为生图兜底。视频阶段使用本地 ComfyUI 的 MiniMax H3 工作流。配套脚本用 uv 运行，抽帧需要 FFmpeg，裁切、拼接、对照图调用 media-tools |
| [图片、视频、音频的确定性处理](skills/media-tools/SKILL.md) | 通用媒体处理与质检（生成式、代码渲染均可用） | 图片、视频、音频 → 裁切、切分、拼板、并排对照、逐像素对比、区域替换、按像素合成、缩放；视频按帧裁切、拼接与镜头切点检测；音频截取与响度统一 | uv 运行，依赖 Pillow、numpy；音视频命令需要 FFmpeg 和 ffprobe |
| [MiniMax 云端语音合成](skills/minimax-tts/SKILL.md) | 云端配音（跨制作路线） | 台词或旁白文本 → WAV、MP3 或 FLAC 配音，按行批量合成并输出时长清单；系统音色查询。默认音色温柔学姐 | uv 运行，只用 Python 标准库；需要 `MINIMAX_API_KEY`（环境变量或用户 `~/.config/minimax/.env`），合成消耗 MiniMax 账户额度 |
| [本地声音克隆与合成](skills/local-voice-clone/SKILL.md) | 本地声音克隆与配音（跨制作路线） | 音频或视频 → 可复用的 `.safetensors` 音色，音色与台词 → WAV | 本机 Apple Silicon、MLX Audio 0.6.4、Qwen3-TTS 12Hz 1.7B Base，提取音色时使用 FFmpeg。 [本机环境与权重恢复](skills/local-voice-clone/references/model-setup.md) |

## 安装与调用

安装需要当前机器具备此私有仓库的读取权限。可在 Codex 中输入这条指令。

```text
用 $skill-installer 从 SherlockGy/my-ai-video-skills 安装 skills/scene-unit-production、skills/media-tools、skills/minimax-tts 和 skills/local-voice-clone。
```

安装后可用 `$scene-unit-production`、`$media-tools`、`$minimax-tts`、`$local-voice-clone` 调用。`scene-unit-production` 调用 `media-tools` 的命令，两者需要一起安装，并放在同一个 skills 目录下。更新已有技能时，按目录同步 `SKILL.md`、参考文档和脚本。

## 配套仓库

- ComfyUI 的可运行工作流、模型与节点清单、项目输入和实发提示词。 [工作流与项目记录](https://github.com/SherlockGy/my-ai-video-workflows)
- 跨项目复用的角色、服装、画风、场景和音色。 [AI 视频素材库](https://github.com/SherlockGy/my-ai-video-assets)
