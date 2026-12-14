@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if exist "server.py" goto source
if not exist "FreeMusic.exe" goto missing
".\FreeMusic.exe" --launch %*
goto done
:source
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto nopython
python server.py --launch %*
:done
if errorlevel 1 goto failed
exit /b 0
:missing
echo 请先完整解压 FreeMusic 压缩包。
goto failed
:nopython
echo 请安装 Python 3.10 或更高版本并加入 PATH，或下载 Windows 免安装包。
:failed
if not defined FREEMUSIC_NONINTERACTIVE pause
exit /b 1
