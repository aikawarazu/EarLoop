@echo off
chcp 65001 >nul
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 goto nopython

start "" pythonw "%~dp0app.py"
exit /b 0

:nopython
where python >nul 2>nul
if errorlevel 1 (
  echo 找不到 Python。请安装 Python 3.10 或更新版本，并勾选 Add to PATH。
  pause
  exit /b 1
)
start "" python "%~dp0app.py"
