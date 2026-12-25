@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYW="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if "%PYW%"=="" (
  for /f "delims=" %%i in ('where pythonw 2^>nul') do (
    if "%PYW%"=="" set "PYW=%%i"
  )
)
if "%PYW%"=="" (
  for /f "delims=" %%i in ('where pyw 2^>nul') do (
    if "%PYW%"=="" set "PYW=%%i"
  )
)
if "%PYW%"=="" (
  echo [错误] 未找到 pythonw.exe，请先安装 Python 3.10+ 并运行「安装依赖.bat」。
  pause
  exit /b 1
)

start "" "%PYW%" "%~dp0window_host.py" --theme flight %*
