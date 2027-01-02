# 本地大模型与推理框架导入教程

**声笺** 支持完全离线的本地大模型翻译，你可以在 **软件界面内一键下载**，也可以手动导入 **`llama-server.exe` + `.gguf` 模型**，或接入已有的 **Ollama / LM Studio** 服务。

> 本仓库不包含任何第三方模型权重或二进制推理程序。所有资源均由用户端直接从官方公开源获取，并遵循各自原始协议（下载及使用前请以对应官方页面条款为准）。

---

## 方式一：界面内一键下载（最推荐）

1. 启动声笺（双击 `start.bat` 或运行 `python main.py`）。
2. 切换到 **「模型与 API」** 标签页，顶部分段开关选择 **「本地轻量模型（离线）」**。
3. 在 **「推理程序」** 行右侧点击 **`下载`**，软件会自动从 `ggml-org/llama.cpp` Releases 拉取最新 Windows x64 **Vulkan** 版（约 30 MB，通吃 NVIDIA / AMD / Intel 显卡）并解压到 `bin\`。
4. 在 **「在线获取」** 行选择你需要的轻量 GGUF 模型，点击 **`一键下载`**：
   - 支持 **断点续传**（`.part` 临时文件）、实时进度条与随时点击 **`取消`**。
   - 优先使用国内高速公开源（ModelScope），失败自动回退 Hugging Face。
5. 下载完成后软件会自动填入路径、保存配置并拉起本地服务；右上角状态变为 **`本地就绪`**（绿色）即可切回 **「字幕控制」** 点击 **`开始识别`**。

---

## 方式二：手动导入 `llama-server.exe` 与任意 `.gguf` 模型

如果网络受限或你想使用不在预设列表里的 GGUF 模型，可以手动导入：

1. **下载并放置推理框架 `llama-server.exe`**
   - 前往 [llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases) 下载 Windows 预编译包：
     - **推荐（Vulkan x64，约 30 MB，支持 N / A / Intel 显卡）**：`llama-bXXXX-bin-win-vulkan-x64.zip`
     - **纯 CPU 环境**：`llama-bXXXX-bin-win-cpu-x64.zip`
     - **NVIDIA CUDA 版**：`llama-bXXXX-bin-win-cuda-12.4-x64.zip`（另需对应 `cudart` 包）
   - 将压缩包内的 **`llama-server.exe` 及同目录全部 `.dll`** 解压到 `<项目目录>\bin\`。
2. **下载并放入目标 `.gguf` 模型**
   - 将任意兼容 `llama.cpp` 的对话/翻译类 `.gguf` 模型放到 `<项目目录>\models\llm\`（放在其他目录也可以）。
   - 也可以运行内置脚本下载指定仓库：
     ```powershell
     python scripts/download_local_llm.py --repo <HF仓库名> --quant Q4_K_M
     ```
3. **在声笺中加载**
   - 打开 **「模型与 API → 本地轻量模型（离线）」**。
   - 在 **「GGUF 模型」** 下拉框中选择文件，或点击 **「浏览」** 手动选中路径；软件会自动重启 `llama-server.exe` 并热切换至新模型。

---

## 方式三：接入 Ollama / LM Studio 等 OpenAI 兼容本地服务

如果你电脑上已经在运行 **Ollama**、**LM Studio** 或自己启动的 **`llama-server` / `vLLM`** 等兼容 OpenAI 接口的本地服务，无需再往 `bin\` 里放 `llama-server.exe`：

### A. 接入 Ollama
1. 确保 Ollama 已安装并正在运行（默认监听 `127.0.0.1:11434`）。
2. 在终端拉取一个轻量模型，例如：
   ```powershell
   ollama pull qwen3:1.7b
   ```
3. 在 **声笺** 中配置：
   - 打开 **「模型与 API」**，切换到 **「云端 / 自定义 API」**。
   - **API Base URL**：`http://127.0.0.1:11434/v1`
   - **API Key**：留空即可（若之前存过云端 Key，点右侧 **「清除 Key」**）。
   - 点击 **「获取模型列表」** 选中模型 → **「保存设置」** → **「测试连通性」**。

### B. 接入 LM Studio
1. 打开 LM Studio，加载任意轻量模型。
2. 切换到左侧 **Developer / Local Server** 页面，点击 **Start Server** 启动本地服务（默认端口 `1234`）。
3. 在 **声笺** 中配置：
   - 打开 **「模型与 API」**，切换到 **「云端 / 自定义 API」**。
   - **API Base URL**：`http://127.0.0.1:1234/v1`
   - **API Key**：留空即可。
   - 点击 **「获取模型列表」** 选中当前已加载模型 → **「保存设置」** → **「测试连通性」**。

### C. 接入其他本地 OpenAI 兼容服务
- 将 **API Base URL** 填为对方提供的 `http://127.0.0.1:<端口>/v1`（建议保留 `/v1` 后缀），获取模型列表、保存并测试连通性即可。
- 使用方式三期间，请保持对应本地服务在后台运行。

---

## 常见问题排查

- **提示「未找到 llama-server.exe」**
  确认 `llama-server.exe` 及同目录全部 `.dll` 已放在 `bin\` 下，或在 **「推理程序」** 中点击 **`下载`** / **`浏览`**。
- **启动超时或退出报错**
  - 检查 `.gguf` 文件是否下载完整（若中断，可重新点 **`一键下载`** 自动断点续传）。
  - 若无独显或老旧显卡遇到 Vulkan 初始化问题，可在 `config/app_config.local.json` 的 `local_llm` 中将 `"n_gpu_layers"` 改为 `0`（使用纯 CPU 推理）。
- **端口被占用**
  在 `config/app_config.local.json` 的 `local_llm` 中修改 `"port"`（如 `18081`），重启软件即可生效。
