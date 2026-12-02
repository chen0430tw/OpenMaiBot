@echo off
chcp 65001 >nul
REM 麦麦控制台：把 NapCat / Adapter / 麦麦 收进一个窗口管理
cd /d "%~dp0"
if not exist "runtime\python31211\bin\pythonw.exe" (
    echo 找不到一键包自带的 Python：runtime\python31211\bin\pythonw.exe
    pause
    exit /b 1
)
start "" "runtime\python31211\bin\pythonw.exe" "launcher_gui.py"
