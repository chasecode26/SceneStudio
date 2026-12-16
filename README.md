# 小刘工坊

面向短剧剪辑和小说推文的本地分镜工作台。使用 Python、SQLite、原生浏览器界面和 FFmpeg。项目资料存放在 `data/`，模型配置放在 `settings.json`。

## Windows 启动

安装 Python 3.12 或更新版以及带 libx264、AAC、libass 的 FFmpeg。将 FFmpeg 和 FFprobe 放到 PATH，或在设置中填写两个可执行文件的绝对路径。

```powershell
cd D:\ai\SceneStudio
Copy-Item settings.example.json settings.json  # 首次配置时执行
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m studio.server
```

打开 http://127.0.0.1:8765。已有 Python 和 FFmpeg 时可以直接运行 `python -m studio.server`，手动编辑和无旁白的导出只需要标准库和 FFmpeg。默认只监听本机，服务终端用 Ctrl+C 停止。

## 创作

- **短剧剪辑**。新建项目，导入一集或多集视频，为每集挂载对应 SRT。配置文本模型后点击「生成脚本」。检查镜头的字幕依据、入出点和音频模式，再拖动分镜调整顺序。也可手动选择原片与时间点。
- **小说推文**。新建项目并粘贴准备改编的片段。生成脚本后在镜头设置中预览提示词。可上传画面，或选择参考图后调用豆包。生成结果会加入素材库，在「画面素材」中选择并预览。推荐先将主角参考图加入素材库，跨镜头复用。
- **导出**。检查每镜画面和旁白后点击「导出 MP4」。默认输出 1080×1920、30 fps，宽画幅素材使用模糊填充保留主体。项目可选本地配乐。旁白使用 Edge TTS，并按返回的时间生成字幕。若旁白长于计划时长，镜头会延长；视频用末帧补齐，长段建议改写旁白或更换画面。精确播放效果以导出的成片预览为准。

## 模型设置

- 文本使用 OpenAI 兼容服务，`llm_base_url` 通常以 `/v1` 结尾，`llm_model` 填服务实际提供的模型 ID，密钥填在 `llm_api_key`。
- 豆包网页接入依赖安装在 `integrations/doubao-web-mcp`。首次双击 `doubao-login.cmd`，在打开的豆包窗口内扫码或按网页提示登录。需要重新登录时再运行一次。回到「设置 → 大模型 → 豆包图片与视频」，可自行填写生图和生视频模型。内置服务可留空 MCP 服务脚本和 Python。
- 登录会话保存在当前 Windows 用户的 `%LOCALAPPDATA%\SceneStudio\Doubao\accounts.json`。该文件用于本机授权，请勿分享。网页 MCP 的使用范围见上游 README。[doubao-web-mcp](https://github.com/sanshidi/doubao-web-mcp)
- `voice` 是 Edge TTS 声音名称。原声镜头可以复用挂载的 SRT，`source_captions` 可关闭原声字幕，适用于原片已有压制字幕的素材。
- 运行期间的生成和导出状态会保存。重启会将执行中的任务标为中断，请先核对上游有没有产出，再决定是否再次提交。

首次从 Git 克隆小刘工坊后，如需豆包生图或生视频，在项目目录安装上游依赖。

```powershell
git clone https://github.com/sanshidi/doubao-web-mcp.git integrations/doubao-web-mcp
git -C integrations/doubao-web-mcp checkout --detach c8f2c15532709469f7c1fb8ac077ea5b9a9f94a6
python -m venv integrations/doubao-web-mcp/.venv
.\integrations\doubao-web-mcp\.venv\Scripts\python.exe -m pip install -r integrations/doubao-web-mcp/requirements.txt
```

本版短剧自动选段使用 SRT，浏览器能预览哪些原片格式取决于其解码器。项目可导出 MP4。

## 本地语音工作台

在项目目录运行 `powershell -ExecutionPolicy Bypass -File .\start-all.ps1`。脚本会启动工作台和本地语音服务，已在运行的服务会继续使用。显存吃紧时，可在 SenseVoice 未运行的情况下用 `-CpuAsr` 启动 CPU 转写，或用 `-SkipIndex` 只启动字幕服务。可在「设置 → 字幕与导出」检测服务连接。后台启动日志存放在 `data/logs/`。

`models/` 和 `services/` 中的 Windows 目录联接指向本机已安装的模型和运行环境。迁移到另一台电脑时，需要重新安装本地推理依赖并重建联接。

- 「设置 → 大模型」配置文本接口、模型 ID、API Key 以及豆包 MCP。保存后的 Key 不会回显。
- 「设置 → 配音」默认 Edge TTS。选择 IndexTTS 2.5 后，可批量上传参考音频、试听、设置默认参考音频、情绪强度和语速。每个镜头还可以覆盖这些配音选项。音色模仿建议用干净的单人语音。
- 有音轨的素材可用「本地转写」。完成后可以编辑或下载 SRT，再点击「保存并挂载」。SenseVoice 返回有效时间轴时使用模型原生时间戳，缺失时按停顿补齐并提示人工检查。局部识别错误也可直接编辑。
- 若需要更精细的词级时间轴，可测试 [WhisperX](https://github.com/m-bain/whisperX) 的强制对齐。如果主要问题是识别错字，可先用同一段短剧对比 SenseVoice 和 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) large-v3。设置中的兼容服务需要本地 `/v1/audio/transcriptions` 接口，并返回带秒级起止值的 `segments`。
