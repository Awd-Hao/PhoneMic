@echo off
rem PhoneMic installation self-check (double-click to run).
rem Shows why the phone cannot connect yet, if anything is missing.
rem ASCII-only on purpose: PowerShell/cmd encoding varies across systems.

chcp 65001 >nul
setlocal
set "HERE=%~dp0"
set "PY=%HERE%..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

echo.
"%PY%" "%HERE%tests\healthcheck.py" %*
set "CODE=%ERRORLEVEL%"
echo.
if "%CODE%"=="0" (
  echo All checks passed. Start "listening" on the PC, then "start sending" on the phone.
) else (
  echo Some items need attention - see the [needs work] lines above.
)
echo.
pause
exit /b %CODE%
