@echo off
rem ============================================================
rem  VidSpoiler dev server (frontend, with hot reload)
rem
rem    Double-click this file, then open http://127.0.0.1:5173
rem    Edits under frontend\src show up on refresh (often without
rem    one). /api is proxied to the backend on 127.0.0.1:8765, so
rem    start.bat must be running.
rem
rem    Kept ASCII-only on purpose: cmd.exe re-reads a running batch
rem    file, so non-ASCII text here needs the codepage dance that
rem    build.bat does. English messages dodge that entirely.
rem    Prefer npm when it is on PATH; otherwise run Vite with
rem    whatever node.exe we can find.
rem ============================================================
setlocal
cd /d "%~dp0frontend"

set "VTW_PORT=5173"

if not exist "node_modules\vite\bin\vite.js" (
    echo [ERROR] frontend\node_modules is missing or incomplete.
    echo         Install Node.js, then run "npm install" in frontend.
    pause
    exit /b 1
)

where curl >nul 2>nul
if not errorlevel 1 (
    curl -s -o nul -m 2 "http://127.0.0.1:8765/api/health"
    if errorlevel 1 echo [dev] warning: backend on 8765 is not answering - start it with start.bat
)

where npm >nul 2>nul
if not errorlevel 1 (
    echo [dev] npm found, using "npm run dev"
    call npm run dev
    goto :finish
)

set "VTW_NODE="
for %%n in (node.exe) do if not defined VTW_NODE set "VTW_NODE=%%~$PATH:n"
if not defined VTW_NODE call :probe "C:\Program Files\nodejs\node.exe"
if not defined VTW_NODE call :probe "%LOCALAPPDATA%\Programs\nodejs\node.exe"
if not defined VTW_NODE call :probe "%APPDATA%\nvm\current\node.exe"
if not defined VTW_NODE call :probe "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe"

if not defined VTW_NODE (
    echo [ERROR] npm and node.exe were both not found.
    echo         Install Node.js and run this again.
    pause
    exit /b 1
)

echo [dev] npm not found, running Vite directly with: %VTW_NODE%
echo [dev] open http://127.0.0.1:%VTW_PORT%
"%VTW_NODE%" "node_modules\vite\bin\vite.js" --host 127.0.0.1 --port %VTW_PORT%

:finish
echo.
echo [dev] server stopped.
pause
exit /b 0

:probe
if exist "%~1" set "VTW_NODE=%~1"
exit /b 0
