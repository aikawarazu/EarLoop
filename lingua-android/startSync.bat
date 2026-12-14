@echo off
setlocal
cd /d "%~dp0"

title Lingua LAN Server - langsync.local
color 0B

if not defined LINGUA_PORT set "LINGUA_PORT=31366"
if not defined LINGUA_NAME set "LINGUA_NAME=langsync"
set "PORT=%LINGUA_PORT%"
set "NAME=%LINGUA_NAME%"

rem ---------------------------------------------------------------- 1. Python
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo   [x] Python not found.
  echo       Install Python 3.10+ and tick "Add python.exe to PATH" during setup.
  echo.
  pause
  exit /b 1
)

rem ---------------------------------------------------------------- 2. Port in use
set "BUSY="
for /f "delims=" %%L in ('netstat -ano ^| findstr /c:":%PORT% "') do (
  echo %%L | findstr /i "LISTENING" >nul && set "BUSY=1"
)
if defined BUSY (
  echo.
  echo   [!] Port %PORT% is already in use - a server is probably already running.
  echo       Opening http://127.0.0.1:%PORT%/
  echo.
  start "" "http://127.0.0.1:%PORT%/"
  pause
  exit /b 0
)

rem ---------------------------------------------------------------- 3. Run
set "ROOTARG="
if not "%~1"=="" set "ROOTARG=--root "%~1""
if defined ROOTARG (
  echo   Serving folder: %~1
) else (
  echo   Serving: auto-detected course folders
)

start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 3; Start-Process 'http://127.0.0.1:%PORT%/'"

%PY% -u "..\backend\run.py" --port %PORT% --mdns-name %NAME% %ROOTARG%

echo.
if errorlevel 1 echo   [x] Server exited with an error - see messages above.
pause
