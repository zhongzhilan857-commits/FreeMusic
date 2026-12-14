@echo off
chcp 65001 >nul
title 停止免费音乐台
cd /d "%~dp0"

set "PORT=8931"
if exist "data\port.txt" set /p PORT=<data\port.txt

powershell -NoProfile -Command "$p=%PORT%; $c=Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue; if($c){$c|ForEach-Object{Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue}; Write-Host ('已停止服务，端口 '+$p)} else {Write-Host ('端口 '+$p+' 上没有服务在运行')}"
del /q "data\port.txt" >nul 2>nul
timeout /t 2 >nul