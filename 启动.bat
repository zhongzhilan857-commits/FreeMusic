@echo off
chcp 65001 >nul
title 免费音乐台 FreeMusic
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 goto nopython

set "PORT="
if exist "data\port.txt" set /p PORT=<data\port.txt
if defined PORT (
  curl -s --max-time 1 "http://127.0.0.1:%PORT%/api/health" | findstr /c:"freemusic" >nul
  if not errorlevel 1 goto open
)

del /q "data\port.txt" >nul 2>nul
echo 正在启动免费音乐台 ...
start "" /b pythonw server.py --no-browser

set /a N=0
:waitfile
if exist "data\port.txt" goto readport
set /a N+=1
if %N% GEQ 20 goto fallback
timeout /t 1 >nul
goto waitfile

:readport
set /p PORT=<data\port.txt
if not defined PORT goto fallback
goto waithealth

:fallback
set "PORT=8931"

:waithealth
set /a N=0
:wh
curl -s --max-time 1 "http://127.0.0.1:%PORT%/api/health" | findstr /c:"freemusic" >nul
if not errorlevel 1 goto open
set /a N+=1
if %N% GEQ 15 goto failed
timeout /t 1 >nul
goto wh

:failed
echo [!] 服务没有响应，端口 %PORT%
echo     先直接运行 python server.py 看看报什么错
pause
exit /b 1

:nopython
echo [x] 没有找到 Python，请先安装 Python 3.9+ 并勾选 Add to PATH
pause
exit /b 1

:open
echo 打开 http://127.0.0.1:%PORT%/
start "" "http://127.0.0.1:%PORT%/"
echo 已启动。关闭本窗口不会停止服务；要停止请运行 停止服务.bat
timeout /t 3 >nul