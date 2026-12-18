@echo off
chcp 65001 >nul
setlocal EnableExtensions

if not defined LINGUA_PORT set "LINGUA_PORT=31366"
if not defined LINGUA_STUDIO_PORT set "LINGUA_STUDIO_PORT=8790"

echo === 启动 EarLoop 服务 ===
call "%~dp0start-hub.bat"
if errorlevel 1 goto :fail
call "%~dp0start-studio.bat"
if errorlevel 1 goto :fail

echo [OK] 所有服务已就绪。
echo      Hub      http://127.0.0.1:%LINGUA_PORT%/
echo      Studio   http://127.0.0.1:%LINGUA_STUDIO_PORT%/
exit /b 0

:fail
echo [x] 有服务启动失败，请查看上面的输出。
exit /b 1
