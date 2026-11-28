@echo off
rem PhoneMic installation self-check - double-click to run.
rem Tells you which link of the chain is still missing (virtual cable / default
rem mic / firewall / output device), plus the exact fix for each.
rem
rem ASCII-only content on purpose: cmd/PowerShell encodings vary across systems,
rem and non-ASCII here would corrupt the script. Chinese text comes from Python,
rem which is forced to UTF-8 below.

chcp 65001 >nul
setlocal
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "HERE=%~dp0"
set "PY=%HERE%..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

echo.
"%PY%" "%HERE%tests\healthcheck.py" %*
set "CODE=%ERRORLEVEL%"

echo.
echo ---------------------------------------------------------------
if "%CODE%"=="0" (
  echo   All set. On the PC click "start listening", then on the phone click "start sending".
) else (
  echo   Some items need attention - look at the lines marked with an arrow above.
  echo   Simplest order: install VB-Cable, reboot, run this check again.
)
echo ---------------------------------------------------------------
echo.
pause
exit /b %CODE%
