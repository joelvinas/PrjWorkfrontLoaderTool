@echo off
setlocal
cd /d "%~dp0"
title Workfront loader DEMO

rem Starts the tool against the mock Workfront and mock Airtable servers, with fabricated sample data.
rem Nothing leaves this machine and your own config.json and database are not touched.
set "PORT=8780"
set "PY="
for %%C in ("py -3" python python3) do (
  if not defined PY (
    %%~C --version >nul 2>&1 && set "PY=%%~C"
  )
)
if not defined PY (
  echo Python was not found. Install Python 3 or ask IT, then run this again.
  echo.
  pause
  exit /b 1
)

echo Starting the demo on http://127.0.0.1:%PORT%  (close this window or press Ctrl+C to stop)
start "" cmd /c "ping -n 4 127.0.0.1 >nul & start http://127.0.0.1:%PORT%"

%PY% src\server.py --demo
echo.
echo The demo has stopped. Scroll up for any error message.
pause
