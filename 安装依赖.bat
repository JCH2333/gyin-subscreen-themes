@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
echo ============================================================
echo   极隐副屏主题套件 - 一键安装 Python 运行依赖
echo ============================================================
echo.

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if defined PY goto :found_py

for /f "delims=" %%i in ('where python 2^>nul') do call :pick_py "%%i"
if defined PY goto :found_py

where py >nul 2>&1
if not errorlevel 1 set "PY=py"
if defined PY goto :found_py

echo [错误] 未检测到 Python 3。
echo 请先前往 https://www.python.org/downloads/ 安装 Python 3.10 或更高版本，
echo 安装时勾选 "Add python.exe to PATH" 后重试。
echo.
pause
exit /b 1

:pick_py
if defined PY goto :eof
echo %~1 | findstr /i "WindowsApps" >nul
if not errorlevel 1 goto :eof
set "PY=%~1"
goto :eof

:found_py
echo 检测到 Python: %PY%
echo 正在安装依赖: PySide6 / psutil / SimConnect ...
echo.
"%PY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo.
  echo [提示] 如果默认源下载缓慢或失败，可以手动使用清华镜像重试：
  echo        "%PY%" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  echo.
  pause
  exit /b 1
)

echo.
echo [完成] 依赖安装成功！现在可以双击启动：
echo        - 启动-模拟飞行副屏.bat
echo        - 启动-AI状态副屏.bat
echo.
pause
endlocal
