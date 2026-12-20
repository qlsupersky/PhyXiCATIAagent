@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "python=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%python%" set "python=python"
set "node=node.exe"
if defined PHYXI_PTC_NODE set "node=%PHYXI_PTC_NODE%"
set "backends=%USERPROFILE%\.codex\phyxi-code-mode\backends.json"
if defined PHYXI_PTC_BACKENDS set "backends=%PHYXI_PTC_BACKENDS%"
"%python%" direct_web.py --shortcuts-only --backends "%backends%" --node "%node%"
if errorlevel 1 pause
