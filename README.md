# AI 视频技能

用于角色短片的参考素材分析、分镜制作、视频入口选择和本地配音。每项技能的操作顺序、参考模板和脚本保存在对应目录。

## 技能

| 技能 | 输入与产物 | 运行依赖 |
| --- | --- | --- |
| [角色拟人与电影分镜](skills/character-mv-storyboard/SKILL.md) | 角色设定、参考图或视频 → 人物主体图、场景资产、分镜和关键帧 | Codex 内置生图，视频阶段按选定工作流准备依赖 |
| [本地声音克隆与合成](skills/local-voice-clone/SKILL.md) | 音频或视频 → 可复用的 `.safetensors` 音色，音色与台词 → WAV | 本机 Apple Silicon、MLX Audio 0.6.4、Qwen3-TTS 12Hz 1.7B Base，提取音色时使用 FFmpeg。 [本机环境与权重恢复](skills/local-voice-clone/references/model-setup.md) |

## 安装与调用

安装需要当前机器具备此私有仓库的读取权限。可在 Codex 中输入这条指令。

```text
用 $skill-installer 从 SherlockGy/my-ai-video-skills 安装 skills/character-mv-storyboard 和 skills/local-voice-clone。
```

安装后可用 `$character-mv-storyboard` 或 `$local-voice-clone` 调用。更新已有技能时，按目录同步 `SKILL.md`、参考文档和脚本。

## 配套仓库

- ComfyUI 的可运行工作流、模型与节点清单、项目输入和实发提示词。 [工作流与项目记录](https://github.com/SherlockGy/my-ai-video-workflows)
- 跨项目复用的角色、服装、画风、场景和音色。 [AI 视频素材库](https://github.com/SherlockGy/my-ai-video-assets)
