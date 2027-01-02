@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\声笺.lnk');" ^
  "$lnk.TargetPath = '%APP_DIR%\start.bat';" ^
  "$lnk.WorkingDirectory = '%APP_DIR%';" ^
  "$lnk.IconLocation = '%APP_DIR%\src\ui\app.ico';" ^
  "$lnk.Description = '声笺 · 实时多语种字幕翻译工具';" ^
  "$lnk.Save();"

if errorlevel 1 (
    echo [失败] 创建桌面快捷方式失败。
) else (
    echo [完成] 已在桌面创建「声笺」快捷方式！
)
pause
