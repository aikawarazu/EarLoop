@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
if not defined LINGUA_PORT set "LINGUA_PORT=31366"
if not defined LINGUA_STUDIO_PORT set "LINGUA_STUDIO_PORT=8790"

echo === 重启 EarLoop 服务 ===

call :check_port "%LINGUA_PORT%" "backend\run.py" "EarLoop Hub"
if errorlevel 1 exit /b 1
call :check_port "%LINGUA_STUDIO_PORT%" "lrc-studio\server.py" "LRC Studio HTTP"
if errorlevel 1 exit /b 1

call :stop_port "%LINGUA_PORT%" "backend\run.py" "EarLoop Hub"
if errorlevel 1 exit /b 1
call :stop_port "%LINGUA_STUDIO_PORT%" "lrc-studio\server.py" "LRC Studio HTTP"
if errorlevel 1 exit /b 1

call "%ROOT%\start-all.bat"
if errorlevel 1 (
  echo [x] 重启后启动失败。
  exit /b 1
)
echo [OK] 重启完成。
exit /b 0

:check_port
set "PORT=%~1"
set "MARKER=%~2"
set "NAME=%~3"
call :find_pid
if not defined PID (
  echo [OK] %NAME% 未运行，端口 %PORT% 空闲。
  exit /b 0
)
call :is_ours
if defined OWNER (
  echo [OK] %NAME% 正在运行：PID=%PID% 端口=%PORT%
  exit /b 0
)
call :cmdline
echo [x] 端口 %PORT% 已被其他进程占用：PID=%PID%
echo      %CMDLINE%
echo      为避免误杀，已停止；请处理该进程或修改端口后重试。
exit /b 1

:stop_port
set "PORT=%~1"
set "MARKER=%~2"
set "NAME=%~3"
call :find_pid
if not defined PID (
  echo [OK] %NAME% 未运行，无需停止。
  exit /b 0
)
call :is_ours
if not defined OWNER (
  call :cmdline
  echo [x] 端口 %PORT% 上的进程不是 %NAME%，已跳过：PID=%PID%
  echo      %CMDLINE%
  exit /b 1
)
echo [..] 停止 %NAME%：PID=%PID%
taskkill /PID %PID% /F >nul 2>&1
set /a TRIES=0
:wait_stop
call :find_pid
if not defined PID (
  echo [OK] %NAME% 已停止。
  exit /b 0
)
set /a TRIES+=1
if %TRIES% GEQ 10 (
  echo [x] %NAME% 未能停止：PID=%PID%
  exit /b 1
)
ping -n 2 127.0.0.1 >nul
goto :wait_stop

:find_pid
set "PID="
for /f "tokens=5" %%P in ('netstat -ano -p TCP ^| findstr /i /c:"LISTENING" ^| findstr /r /c:":%PORT% "') do set "PID=%%P"
exit /b

:is_ours
set "OWNER="
for /f "usebackq delims=" %%C in (`powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%PID%'; $m='%MARKER%' -replace '\\','/'; if ($p -and (($p.CommandLine -replace '\\','/') -like ('*' + $m + '*'))) { 'YES' }"`) do set "OWNER=%%C"
exit /b

:cmdline
set "CMDLINE="
for /f "usebackq delims=" %%C in (`powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%PID%'; if ($p) { $p.CommandLine }"`) do set "CMDLINE=%%C"
exit /b
