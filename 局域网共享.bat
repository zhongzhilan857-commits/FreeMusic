@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FreeMusic 局域网共享（同一 WiFi 可访问）
set "FREEMUSIC_HOST=0.0.0.0"

echo.
echo   FreeMusic 局域网共享模式
echo   ---------------------------------------------
echo   启动后，同一 WiFi 下的手机 / 平板 / 电脑
echo   用浏览器打开下面显示的「局域网地址」即可。
echo.

set "PORT="
if exist "data\port.txt" set /p PORT=<data\port.txt
if not defined PORT set "PORT=8931"

rem 已经在跑：确认它监听的是所有网卡（0.0.0.0 / ::），否则提示先停止
curl -s --max-time 2 "http://127.0.0.1:%PORT%/api/health" 2>nul | findstr /c:"freemusic" >nul
if errorlevel 1 goto :start
powershell -NoProfile -Command "$p=%PORT%; $c=Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue; if($c -and ($c | Where-Object { $_.LocalAddress -in @('0.0.0.0','::') })) { exit 0 } else { exit 1 }"
if not errorlevel 1 goto :ready
echo   [!] 端口 %PORT% 上正在运行的是「仅本机」模式的服务。
echo       请先双击「停止服务.bat」，再重新运行本脚本。
echo.
pause
exit /b 1

:start
if exist "data\port.txt" del /q "data\port.txt" >nul 2>nul
start "" /b pythonw "server.py" --no-browser --host=0.0.0.0

set /a TRY=0
:waitport
timeout /t 1 /nobreak >nul
set /a TRY+=1
if exist "data\port.txt" set /p PORT=<data\port.txt
curl -s --max-time 2 "http://127.0.0.1:%PORT%/api/health" 2>nul | findstr /c:"freemusic" >nul
if not errorlevel 1 goto :ready
if %TRY% lss 20 goto :waitport

echo   [!] 服务 20 秒内没有响应，请检查是否安装了 Python。
echo.
pause
exit /b 1

:ready
echo   本机访问: http://127.0.0.1:%PORT%/
for /f "usebackq delims=" %%I in (`powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object -ExpandProperty IPAddress) -join ','"`) do set "IPS=%%I"
for %%I in (%IPS%) do echo   给别人用: http://%%I:%PORT%/
echo.
echo   （Windows 防火墙弹窗请点「允许访问」，否则别人连不上）
echo   关闭本窗口不会停止服务，要停止请运行「停止服务.bat」。
echo.
start "" "http://127.0.0.1:%PORT%/"
timeout /t 8 /nobreak >nul
