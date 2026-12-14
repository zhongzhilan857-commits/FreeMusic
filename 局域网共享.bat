@echo off
chcp 65001 >nul
echo 仅在可信网络中共享，同一网络内的设备可访问并修改你的歌单。
call "%~dp0启动.bat" --host=0.0.0.0 %*
if errorlevel 1 exit /b 1
if not defined FREEMUSIC_NONINTERACTIVE pause
exit /b 0
