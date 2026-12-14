@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not "%~1"=="" goto args
echo [1] 源码包
echo [2] Windows 64 位免安装包
echo [3] 两种都打包
echo [0] 退出
choice /c 1230 /n /m "请选择 [1/2/3/0] "
if errorlevel 4 exit /b 0
if errorlevel 3 goto both
if errorlevel 2 goto win
if not errorlevel 1 exit /b 1
python tools\pack.py source
goto done
:win
python tools\pack.py win64
goto done
:both
python tools\pack.py all
goto done
:args
python tools\pack.py %*
:done
set "rc=%errorlevel%"
if not "%rc%"=="0" echo 打包失败，请检查上方提示和 Python 环境。
if "%~1"=="" pause
exit /b %rc%
