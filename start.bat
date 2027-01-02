@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 声笺 启动器

where python >nul 2>&1
if errorlevel 1 (
    echo.
    echo [错误] 未检测到 Python 环境。
    echo 请先安装 Python 3.10 或更高版本（安装时请勾选 "Add Python to PATH"）：
    echo https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

python -c "import PySide6, sherpa_onnx, pyaudiowpatch, httpx, keyring, numpy" >nul 2>&1
if errorlevel 1 (
    echo.
    echo [提示] 检测到缺少声笺运行所需的 Python 依赖。
    echo 即将执行：python -m pip install -r requirements.txt
    echo.
    set /p CONFIRM="是否立即自动安装依赖？[Y/n]: "
    if /i "%CONFIRM%"=="n" (
        echo 已取消启动。你也可以稍后手动运行：pip install -r requirements.txt
        pause
        exit /b 1
    )
    echo.
    echo [正在安装] 正在补齐依赖，请稍候，请勿关闭此窗口...
    echo.
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [失败] 依赖安装失败。请检查网络连接后重试。
        echo 提示：国内网络可尝试使用镜像源：
        echo python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
        echo.
        pause
        exit /b 1
    )
    echo.
    echo [完成] 依赖已补齐，正在启动声笺...
    timeout /t 1 /nobreak >nul
)

start "" pythonw main.py
