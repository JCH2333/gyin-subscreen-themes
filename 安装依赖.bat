@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   极隐副屏主题套件 - 一键安装 Python 运行依赖
echo ============================================================
echo.

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if "%PY%"=="" (
  where python >nul 2>&1 && set "PY=python"
)
if "%PY%"=="" (
  where py >nul 2>&1 && set "PY=py -3"
)
if "%PY%"=="" (
  echo [错误] 未检测到 Python 3。请先从 https://www.python.org/downloads/ 安装 Python 3.10+
  echo        安装时请勾选 "Add python.exe to PATH"。
  pause
  exit /b 1
)

echo 使用 Python: %PY%
echo 正在安装 PySide6 / psutil / SimConnect ...
%PY% -m pip install --upgrade pip
%PY% -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo.
  echo [提示] 如果下载缓慢，可尝试清华源：
  echo        %PY% -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  pause
  exit /b 1
)

echo.
echo [完成] 依赖安装成功！现在可以双击：
echo        - 启动-模拟飞行副屏.bat
echo        - 启动-AI状态副屏.bat
echo.
pause
