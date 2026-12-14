@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 打包给别人
echo.
echo   正在打包 FreeMusic（不含你的收藏/日志）...
echo.
python "tools\pack.py"
if errorlevel 1 (
  echo.
  echo   [!] 打包失败：请确认已安装 Python 并已加入 PATH。
  pause
  exit /b 1
)
echo.
echo   把 dist 文件夹里的 zip 发给别人即可。
explorer "dist"
pause
