@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
if not defined LINGUA_STUDIO_PORT set "LINGUA_STUDIO_PORT=8790"
if not defined LINGUA_STUDIO_HOST set "LINGUA_STUDIO_HOST=127.0.0.1"
set "PORT=%LINGUA_STUDIO_PORT%"
set "HOST=%LINGUA_STUDIO_HOST%"
set "SERVICE=LRC Studio HTTP"
set "MARKER=lrc-studio\server.py"
set "LOG=.logs\studio.log"
set "URL=http://127.0.0.1:%PORT%/"

if not exist "%ROOT%\.logs" mkdir "%ROOT%\.logs" >nul 2>&1

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [x] 找不到 Python 3，请先安装并加入 PATH。
  exit /b 1
)

call :find_pid
if defined PID (
  call :is_ours
  if defined OWNER (
    echo [OK] %SERVICE% 已在运行：PID=%PID% 端口=%PORT%
    echo      %URL%
    exit /b 0
  )
  call :cmdline
  echo [x] 端口 %PORT% 已被其他进程占用：PID=%PID%
  echo      %CMDLINE%
  echo      请停止该进程或设置 LINGUA_STUDIO_PORT 后重试。
  exit /b 1
)

echo [..] 启动 %SERVICE% ...
start "" /MIN /D "%ROOT%" cmd /c "%PY% -u lrc-studio\server.py --host %HOST% --port %PORT% >> %LOG% 2>&1"

set /a TRIES=0
:wait
call :find_pid
if defined PID goto :started
set /a TRIES+=1
if %TRIES% GEQ 10 goto :failed
ping -n 2 127.0.0.1 >nul
goto :wait

:started
call :is_ours
if defined OWNER (
  echo [OK] %SERVICE% 已启动：PID=%PID% 端口=%PORT%
  echo      %URL%
  echo      日志：%ROOT%\%LOG%
  exit /b 0
)
call :cmdline
echo [x] 端口 %PORT% 被其他进程占用：PID=%PID%
echo      %CMDLINE%
exit /b 1

:failed
echo [x] %SERVICE% 启动超时，请查看日志：%ROOT%\%LOG%
exit /b 1

:find_pid
set "PID="
for /f "tokens=5" %%P in ('netstat -ano -p TCP ^| findstr /i /c:"LISTENING" ^| findstr /r /c:":%PORT% "') do set "PID=%%P"
exit /b

:is_ours
set "OWNER="
for /f "usebackq delims=" %%C in (`powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%PID%'; if ($p -and $p.CommandLine -like '*%MARKER%*') { 'YES' }"`) do set "OWNER=%%C"
exit /b

:cmdline
set "CMDLINE="
for /f "usebackq delims=" %%C in (`powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%PID%'; if ($p) { $p.CommandLine }"`) do set "CMDLINE=%%C"
exit /b
