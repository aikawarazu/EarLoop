@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 调试模式：窗口内右键可打开开发者工具。关闭窗口即退出。
python "%~dp0app.py" --debug
pause
