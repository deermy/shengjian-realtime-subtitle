# 声笺（ShengJian）

本地优先的 Windows 实时多语种字幕翻译工具。将电脑播放的声音实时转化为悬浮双语字幕，支持 **完全离线本地推理（SenseVoiceSmall + HY-MT2-1.8B）**，也兼容任意 **OpenAI 格式云端 / 自定义 API**。

## 核心功能

- **实时系统音频采集**：基于 Windows **WASAPI Loopback** 捕获系统音频，内置重采样缓存与环形缓冲。
- **离线语音识别（VAD + ASR）**：**Silero VAD** 断句（含能量检测回退）+ **SenseVoiceSmall** 离线识别（中 / 日 / 英 / 粤 / 韩与自动检测），切换语言免重载模型，并过滤常见幻觉与纯标点噪音。
- **本地轻量大模型翻译（离线即用）**：内置 `LocalLLMManager` 托管 `bin/llama-server.exe`（Vulkan x64），默认支持 **`HY-MT2-1.8B` (`Q4_K_M`, ~1.06 GB)** 流式翻译，无需云端 API Key。
- **兼容云端 / 自定义 API**：支持 OpenAI 兼容 `/chat/completions` 接口（OpenCode Go、Ollama、llama-server、DeepSeek 等），支持 **SSE 流式逐字输出**、上下文滑窗与术语表优先。
- **情景预设与软件联动**：内置多套翻译预设，支持按运行中的应用进程自动匹配切换。
- **置顶双语悬浮字幕窗**：半透明无边框置顶窗口，支持自由拖动与边缘缩放、字号/透明度实时调节、鼠标穿透锁定（全局快捷键 **`Ctrl+Shift+L`** 一键切换）及静音 8 秒自动清屏。
- **安全与导出**：API Key 加密存储至 **Windows 凭据管理器**；UI 偏好与窗口位置自动持久化；日志上限 1000 行；支持导出时间轴防重叠的双语 **`.srt`** 字幕。

## 快速开始

### 1. 安装依赖

```powershell
cd D:\Some_dream\subtitle_app
pip install -r requirements.txt
```

### 2. 准备语音模型（ONNX）

```powershell
python scripts/download_models.py
```

自动下载到 `models/`：
- `silero_vad.onnx`
- `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/`

### 3. 准备本地翻译模型（可选，推荐）

- 将 `llama.cpp` Windows 发行版中的 `llama-server.exe`（及 DLL）放到 `bin/`。
- 将 `Hy-MT2-1.8B-Q4_K_M.gguf` 放到 `models/llm/`（或运行 `python scripts/download_local_llm.py` 下载）。
- 完整图文步骤（含 **ModelScope 国内高速下载**、其他 GGUF 模型与 **Ollama / LM Studio** 接入）见：[本地大模型与推理框架导入教程](docs/LOCAL_LLM_GUIDE.md)。

### 4. 启动程序

- 双击 `start.bat`，或运行：
  ```powershell
  python main.py
  ```
- 无界面命令行模式：
  ```powershell
  python main.py --cli --profile default_ja_zh
  ```
- 测试云端 API 连通性：
  ```powershell
  python main.py --test-api
  ```

## 目录结构

- `config/app_config.json`：全局默认配置（本地覆盖写入被忽略的 `config/app_config.local.json`）
- `config/profiles/`：场景与软件预设
- `src/core/`：数据契约与多线程流水线
- `src/audio/`：WASAPI Loopback 采集与 Windows 进程枚举
- `src/asr/`：Silero VAD + SenseVoiceSmall (`sherpa-onnx`)
- `src/translate/`：统一翻译接口、`LocalLLMManager` 与 OpenAI 兼容客户端
- `src/ui/`：`PySide6` 现代浅色控制面板与透明置顶悬浮字幕窗
- `scripts/`：模型下载脚本

## 致谢与第三方声明

- 核心依赖：`PySide6`（LGPL-3.0）、`sherpa-onnx`（Apache-2.0）、`numpy`（BSD-3-Clause）、`httpx`（BSD-3-Clause）、`keyring`（MIT）、`pyaudiowpatch`（MIT）。
- 外部推理框架与模型权重均由用户自行下载获取，遵循各自原始协议：`llama.cpp`（MIT）、`Silero VAD`（MIT）、`SenseVoiceSmall`（FunASR / Apache-2.0）、`HY-MT2-1.8B`（Tencent Hunyuan Community License）。

## 开源协议

本项目采用 **[GNU GPL-3.0](LICENSE)** 协议开源。
