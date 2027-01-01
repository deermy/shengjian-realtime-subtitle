# 本地大模型与推理框架导入教程

**声笺** 支持完全离线的本地大模型翻译。本教程介绍如何导入 **`llama-server` 推理框架** 与 **`HY-MT2-1.8B`（GGUF）** 模型，同时也涵盖其他 GGUF 模型及 **Ollama / LM Studio** 接入方式。

> 本仓库不包含任何第三方模型权重或二进制推理程序，请按以下步骤自行获取，并遵循各自原始协议。

---

## 方式一：导入 `llama.cpp` + `HY-MT2-1.8B`（推荐，全离线）

### 第 1 步：下载并放置推理框架 `llama-server.exe`

1. 前往 [llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases) 下载最新 Windows 预编译包：
   - **推荐（体积最小，通吃 N / A / Intel 显卡）**：`llama-bXXXX-bin-win-vulkan-x64.zip`（约 30 MB）
   - **纯 CPU 环境**：`llama-bXXXX-bin-win-cpu-x64.zip`
   - **NVIDIA 显卡 CUDA 版**：`llama-bXXXX-bin-win-cuda-12.4-x64.zip`（另需对应 `cudart` 包，体积较大）
2. 将压缩包内的 **`llama-server.exe` 及同目录全部 `.dll` 文件** 解压到：
   ```text
   <项目目录>\bin\
   ```
   确认路径类似：`D:\Some_dream\subtitle_app\bin\llama-server.exe`。

### 第 2 步：下载 `HY-MT2-1.8B`（`Q4_K_M` 量化，约 1.06 GB）

任选一种方式，将 `.gguf` 文件放到 `<项目目录>\models\llm\`：

- **国内高速下载（ModelScope，推荐）**
  在 PowerShell 中执行：
  ```powershell
  mkdir models\llm -Force
  curl.exe -L -C - -o models\llm\Hy-MT2-1.8B-Q4_K_M.gguf "https://modelscope.cn/models/Tencent-Hunyuan/Hy-MT2-1.8B-GGUF/resolve/master/Hy-MT2-1.8B-Q4_K_M.gguf"
  ```
- **使用内置脚本（Hugging Face）**
  ```powershell
  python scripts/download_local_llm.py
  ```
  如需其他量化精度或仓库，可传参数，例如：
  ```powershell
  python scripts/download_local_llm.py --repo tencent/Hy-MT2-1.8B-GGUF --quant Q6_K
  ```

### 第 3 步：在软件中启用

1. 启动声笺（双击 `start.bat` 或运行 `python main.py`）。
2. 切换到 **「模型与 API」** 标签页。
3. 点击顶部分段开关选择 **「本地轻量模型（离线）」**。
   - 若文件不在默认目录，点 **「浏览」** 手动选择 `llama-server.exe` 与 `.gguf` 文件。
4. 软件会自动后台拉起 `llama-server.exe`（端口 `127.0.0.1:18080`），右上角状态胶囊变为 **`本地就绪`**（绿色）即可切回 **「字幕控制」** 点击 **「开始识别」**。

---

## 方式二：使用其他 GGUF 模型（同样基于 `llama-server.exe`）

如果想换用其他 `.gguf` 量化模型（例如 **`TranslateGemma-4B`** 或 **`Qwen3-1.7B / 4B`**），**同样需要 `llama-server.exe` 作为推理框架**，按下面 3 步操作即可：

1. **确保推理框架已就位**
   - 如果已按方式一放好 `bin\llama-server.exe`（及同目录 `.dll`），跳过此步。
   - 如果还没放，先从 [llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases) 下载 `llama-bXXXX-bin-win-vulkan-x64.zip`（约 30 MB），将里面的 `llama-server.exe` 和全部 `.dll` 解压到 `bin\` 目录。
2. **下载并放入目标 `.gguf` 模型**
   - 推荐备选：
     - **`TranslateGemma-4B`（`Q4_K_M`）**：约 2.5～3 GB，语种更广（55 种），长句更稳。
     - **`Qwen3-1.7B` / `Qwen3-4B`（`Q4_K_M`）**：通用能力强，中日韩表现出色。
   - 将下载好的 `.gguf` 文件放入 `<项目目录>\models\llm\`（放在其他路径也可以）。
3. **在声笺中切换加载**
   - 打开 **「模型与 API」**，切换到 **「本地轻量模型（离线）」**。
   - 在 **「GGUF 模型」** 下拉框中选择新模型，或点击 **「浏览」** 选中文件。
   - 选择后软件会自动重启 `llama-server.exe` 并热切换至新模型，右上角状态变为 **`本地就绪`** 即可使用。

---

## 方式三：接入 Ollama / LM Studio 等 OpenAI 兼容本地服务

如果你电脑上已经在运行 **Ollama**、**LM Studio** 或自己启动的 **`llama-server` / `vLLM`** 等兼容 OpenAI 接口的本地服务，无需再往 `bin\` 里放 `llama-server.exe`，直接按下面步骤接入即可：

### A. 接入 Ollama
1. 确保 Ollama 已安装并正在运行（默认监听 `127.0.0.1:11434`）。
2. 在终端拉取并运行一个轻量翻译/对话模型，例如：
   ```powershell
   ollama pull qwen3:1.7b
   ```
   （也可选 `qwen2.5:3b`、`translategemma` 等。）
3. 在 **声笺** 中配置：
   - 打开 **「模型与 API」**，切换到 **「云端 / 自定义 API」**。
   - **API Base URL**：`http://127.0.0.1:11434/v1`
   - **API Key**：留空即可（如果之前存过云端 Key，点右侧 **「清除 Key」** 或忽略）。
   - 点击 **「获取模型列表」**，选中 `qwen3:1.7b`（或你拉取的模型名）。
   - 点击 **「保存设置」** → **「测试连通性」**，看到成功提示后即可切回 **「字幕控制」** 开始识别。

### B. 接入 LM Studio
1. 打开 LM Studio，加载任意轻量翻译/对话模型（如 `HY-MT2-1.8B`、`Qwen3-1.7B`）。
2. 切换到左侧 **Developer / Local Server** 页面，点击 **Start Server** 启动本地服务（默认端口 `1234`）。
3. 在 **声笺** 中配置：
   - 打开 **「模型与 API」**，切换到 **「云端 / 自定义 API」**。
   - **API Base URL**：`http://127.0.0.1:1234/v1`
   - **API Key**：留空即可。
   - 点击 **「获取模型列表」** 选择当前已加载的模型 → **「保存设置」** → **「测试连通性」**。

### C. 接入其他本地 OpenAI 兼容服务
- 若你自己手动运行了 `llama-server`、`vLLM`、`LocalAI` 等服务，只需将 **API Base URL** 填为对方提供的 `http://127.0.0.1:<端口>/v1`，然后获取模型列表、保存并测试连通性即可。
- **小提示**：
  - URL 末尾通常需要带 **`/v1`**，不要写成 `/v1/chat/completions`（虽然声笺会自动补全，规范写法更稳妥）。
  - 使用方式三期间，需保持 **Ollama / LM Studio** 处于后台运行状态；关闭它们会导致翻译失败。

---

## 常见问题排查

- **提示「未找到 llama-server.exe」**
  确认 `llama-server.exe` 及同目录 `.dll` 已完整放在 `bin\` 下，或在 **「推理程序」** 中点击 **「浏览」** 手动指定路径。
- **启动超时或退出报错**
  - 检查 `models\llm\` 里的 `.gguf` 文件是否下载完整（约 1.06 GB）。
  - 若使用无独显或老旧显卡遇到 Vulkan 初始化问题，可在 `config/app_config.local.json` 的 `local_llm` 中将 `"n_gpu_layers"` 改为 `0` 以使用纯 CPU 推理。
- **下载速度慢或中断**
  使用上文 **ModelScope** 的 `curl.exe -C -` 命令支持断点续传；已存在的 `.part` 文件可继续拉取。
- **端口被占用**
  可在 `config/app_config.local.json` 的 `local_llm` 中修改 `"port"`（例如改为 `18081`），重启软件即可生效。
