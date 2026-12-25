@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

set "PYW="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if defined PYW goto :launch

for /f "delims=" %%i in ('where pythonw 2^>nul') do call :pick_pyw "%%i"
if defined PYW goto :launch

where pyw >nul 2>&1
if not errorlevel 1 set "PYW=pyw"
if defined PYW goto :launch

echo [错误] 未找到 pythonw.exe，无法启动模拟飞行副屏。
echo 请先安装 Python 3.10+ 并运行「安装依赖.bat」。
echo.
pause
exit /b 1

:pick_pyw
if defined PYW goto :eof
echo %~1 | findstr /i "WindowsApps" >nul
if not errorlevel 1 goto :eof
set "PYW=%~1"
goto :eof

:launch
start "" "%PYW%" "%~dp0window_host.py" --theme flight %*
endlocal
