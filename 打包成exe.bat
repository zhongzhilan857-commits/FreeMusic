@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 打包成 exe（对方不用装 Python）
echo.
echo   第一次打包会联网安装 PyInstaller，可能要 1~3 分钟。
echo.

python -c "import PyInstaller" 2>nul
if errorlevel 1 (
  echo   正在安装 PyInstaller ...
  python -m pip install --upgrade pip
  python -m pip install pyinstaller
  if errorlevel 1 (
    echo.
    echo   [!] 安装失败。可改用「打包给别人.bat」，对方装 Python 即可。
    pause
    exit /b 1
  )
)

echo.
echo   正在编译 FreeMusic.exe ...
python -m PyInstaller --noconfirm --clean --onefile --name FreeMusic ^
  --distpath "build\dist" --workpath "build\work" --specpath "build" ^
  "server.py"
if errorlevel 1 (
  echo.
  echo   [!] 编译失败。常见原因：Python 版本太新，PyInstaller 还没跟上。
  echo       换个 Python 3.12 / 3.13 再试，或直接发「打包给别人.bat」的源码包。
  pause
  exit /b 1
)

echo.
echo   正在组装发布文件夹 ...
python "tools\pack_exe.py"
if errorlevel 1 (
  pause
  exit /b 1
)

echo.
echo   完成。把 dist 里的 FreeMusic-*-win64.zip 发给别人即可：
echo     · 对方解压，双击 启动.bat
echo     · 不需要装 Python
explorer "dist"
pause
