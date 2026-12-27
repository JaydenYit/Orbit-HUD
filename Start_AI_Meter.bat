@echo off
cd /d "%~dp0"
for %%A in (%*) do (
    if /i "%%~A"=="--check" goto console
    if /i "%%~A"=="--claude-status-stdin" goto console
    if /i "%%~A"=="--claude-live" goto console
    if /i "%%~A"=="--help" goto console
    if /i "%%~A"=="-h" goto console
)
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe ai_meter.py %*
    exit /b
)
where pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pyw.exe -3 ai_meter.py %*
    exit /b
)
:console
where python.exe >nul 2>nul
if %errorlevel%==0 (
    python -X utf8 ai_meter.py %*
) else (
    py -3 -X utf8 ai_meter.py %*
)
if errorlevel 1 pause
