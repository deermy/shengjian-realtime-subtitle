# 声笺（ShengJian）

本地优先的 Windows 实时多语种字幕翻译工具。将电脑播放的声音实时转化为透明置顶双语字幕，支持 **离线语音识别 + 本地轻量大模型翻译**（可在界面内一键从官方公开源下载），也兼容任意 **OpenAI 格式云端 / 自定义 API**。

## 核心功能

- **实时系统音频采集**：基于 Windows **WASAPI Loopback** 捕获电脑播放音频，内置重采样缓存与环形缓冲，队列满时优先丢弃过期草稿、保护正式断句。
- **离线语音识别（VAD + ASR）**：集成 **Silero VAD** 断句（含能量检测回退）与 **SenseVoiceSmall** 离线识别（支持中 / 日 / 英 / 粤 / 韩与自动检测），切换语言免重载模型，过滤常见幻觉与纯标点噪音；说话时先实时出原文字幕，断句确认后精修定稿。
- **界面内一键下载本地模型与推理框架**：在 **「模型与 API → 本地轻量模型」** 中可一键拉取最新 `llama.cpp`（Windows Vulkan x64，通吃 N / A / Intel 显卡）及多种轻量 **GGUF** 翻译/对话模型（支持断点续传、实时进度与随时取消）。模型与二进制文件均由用户端直链从官方公开源获取，本仓库不托管、不打包任何第三方权重。
- **本地 / 云端互斥切换**：顶部分段开关一键切换 **本地轻量模型（离线）** 与 **云端 / 自定义 API**（OpenCode Go、Ollama、LM Studio、DeepSeek 等）；切换即自动启停本地服务并同步状态机，支持 **SSE 流式逐字输出**、草稿多次迭代修正、上下文滑窗与术语表优先。
- **现代极简 UI 与置顶悬浮字幕窗**：
  - 主面板采用冷白墨蓝设计系统（铜色表示正在监听、绿色表示本地就绪），固定底栏操作区，**实时字幕**与**可折叠运行日志**分离，内置多尺寸矢量图标。
  - 悬浮字幕窗支持**深海蓝黑微渐变**、**0% 透明底自适应文字投影**、**动态多行历史逐级淡出**（随窗口宽高、字号 `10–26 px` 与显示模式自动增减行数）、**原文/译文等字号等字重**、**双语 / 仅原文 / 仅译文** 切换、**多屏边界校正**与「重置位置」。
  - 悬浮窗右上角配备独立**矢量小锁按钮**，开启鼠标穿透后仍可直接点击解锁，也支持全局快捷键 **`Ctrl+Shift+L`**。
- **安全与导出**：API Key 加密存储至 **Windows 凭据管理器**（输入框中间脱敏、仅未保存编辑时显示眼睛图标、防误存掩码）；配置原子写入；停止或关窗时按需提示保存，支持导出排序且防重叠的双语 **`.srt`** 字幕（翻译失败也保留原文）。

## 系统与硬件要求

- **操作系统**：Windows 10 / 11（64 位，需支持 WASAPI 音频回环）
- **Python 环境**：Python 3.10+（推荐 3.11 / 3.12）
- **磁盘空间**：
  - 仅使用在线 API：约 **500 MB**（依赖库 + 离线语音识别模型 `~230 MB`）
  - 启用本地离线大模型：额外预留 **1.2～3 GB**（取决于所选 GGUF 模型体积）
- **内存与显卡**：
  - **在线 API 模式**：任意双核以上 CPU、**4 GB 内存** 即可流畅运行（无显卡要求）
  - **本地轻量模型（`1.7B–1.8B Q4_K_M`）**：
    - 推荐：支持 **Vulkan** 的独显或核显（≥ 2 GB 显存）+ **8 GB 内存**，翻译延迟通常约 0.5～1.5s/句
    - 最低：纯 CPU（4 核以上）+ **8 GB 内存**（可在 `config/app_config.local.json` 将 `n_gpu_layers` 设为 `0`）
  - **本地进阶模型（`4B Q4_K_M`）**：推荐 ≥ 4 GB 显存独显 + **16 GB 内存**

> **网络说明**：首次下载语音识别模型及本地大模型需要联网；在线 API 模式需保持网络畅通；本地模型下载完成后可**完全断网离线使用**。

## 快速开始

### 1. 安装依赖

```powershell
cd D:\Some_dream\subtitle_app
pip install -r requirements.txt
```

### 2. 下载本地语音识别模型（ONNX）

```powershell
python scripts/download_models.py
```

脚本采用 `.part` 临时文件原子写入，自动下载到 `models/`：
- `silero_vad.onnx`
- `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/`

### 3. 启动程序

双击 `start.bat`，或运行：

```powershell
python main.py
```

- **命令行模式**：`python main.py --cli --profile default_ja_zh`
- **测试 API 连通性**：`python main.py --test-api`

### 4. 配置翻译后端（二选一）

- **离线本地模型（推荐）**：打开 **「模型与 API」** → 切换至 **「本地轻量模型（离线）」** → 点击 **`下载`** 获取 `llama-server.exe`，再从下拉框选择轻量 GGUF 模型点击 **`一键下载`**，完成后自动启动。手动导入与 **Ollama / LM Studio** 接入详见：[本地大模型与推理框架导入教程](docs/LOCAL_LLM_GUIDE.md)。
- **云端 / 自定义 API**：切换至 **「云端 / 自定义 API」**，填写 `API Base URL`、模型名与 API Key（留空可用于本地服务），保存并测试连通性即可。

## 运行测试

```powershell
python -m unittest discover -s tests -v
```

覆盖幻觉与标点过滤、`normalize_chat_base_url`、重采样缓存与环形缓冲、翻译器客户端引用计数线程安全、配置原子写入与坏预设容错、SRT 排序防重叠与失败句保留、以及 `stop()` 尾句排空。

## 目录结构

```text
main.py                    # 程序入口（GUI / CLI / API 测试）
config/
  app_config.json          # 全局默认配置（本地覆盖写入被忽略的 app_config.local.json）
  profiles/                # 场景与软件预设
src/
  core/                    # 数据契约、原子配置写入、凭据管理与多线程流水线
  audio/                   # WASAPI Loopback 采集、重采样缓存与进程枚举
  asr/                     # Silero VAD + SenseVoiceSmall (sherpa-onnx)
  translate/               # 统一接口、LocalLLMManager、官方源下载器、OpenAI 兼容客户端
  ui/                      # PySide6 设计系统、矢量图标、控制面板与悬浮字幕窗
scripts/                   # 语音模型与本地 LLM 下载脚本
docs/                      # 本地大模型与推理框架导入教程
tests/                     # 单元测试套件
```

## 致谢与第三方声明

- **核心依赖**：`PySide6`（LGPL-3.0）、`sherpa-onnx`（Apache-2.0）、`numpy`（BSD-3-Clause）、`httpx`（BSD-3-Clause）、`keyring`（MIT）、`pyaudiowpatch`（MIT）。
- **外部推理框架与模型**：本仓库不包含任何第三方模型权重或可执行推理程序；用户在界面内一键下载或按教程自行获取的资源均来自各自官方公开源，并遵循各自原始协议（如 `llama.cpp` MIT、`Silero VAD` MIT、`SenseVoiceSmall` FunASR / Apache-2.0，以及用户自选 GGUF 模型对应的原始协议）。

## 开源协议

本项目源代码采用 **[GNU GPL-3.0](LICENSE)** 协议开源。
