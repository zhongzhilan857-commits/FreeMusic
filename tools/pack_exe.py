# -*- coding: utf-8 -*-
"""把 build/dist/FreeMusic.exe 组装成可直接发出去的文件夹与 zip。

用法： python tools/pack_exe.py
产物： dist/FreeMusic-<版本>-win64/  与  dist/FreeMusic-<版本>-win64.zip
"""
import io
import os
import re
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, 'build', 'dist', 'FreeMusic.exe')


def _skip_copy(_src, names):
    """复制 static/ 时过滤备份与临时文件（.bak-v16 / .v24.bak / .log ...）。"""
    bad = []
    for n in names:
        low = n.lower()
        if '.bak' in low or low.endswith(('.log', '.tmp', '.pyc')) or '.corrupt' in low:
            bad.append(n)
    return set(bad)


def version():
    try:
        with io.open(os.path.join(ROOT, 'server.py'), encoding='utf-8') as f:
            m = re.search(r'server_version\s*=\s*"FreeMusic/([\d.]+)"', f.read())
            if m:
                return m.group(1)
    except Exception:
        pass
    return 'unknown'


VER = version()
OUT = os.path.join(ROOT, 'dist', 'FreeMusic-%s-win64' % VER)
ZIP = OUT + '.zip'

if not os.path.isfile(EXE):
    print('[!] 没找到 %s，先运行 打包成exe.bat' % EXE)
    sys.exit(1)

if os.path.isdir(OUT):
    shutil.rmtree(OUT)
os.makedirs(OUT)

shutil.copy2(EXE, os.path.join(OUT, 'FreeMusic.exe'))
shutil.copytree(os.path.join(ROOT, 'static'), os.path.join(OUT, 'static'), ignore=_skip_copy)
for fn in ('README.md', '停止服务.bat'):
    p = os.path.join(ROOT, fn)
    if os.path.isfile(p):
        shutil.copy2(p, os.path.join(OUT, fn))

BAT = r'''@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 免费音乐台 FreeMusic
set "PORT=8931"
if exist "data\port.txt" set /p PORT=<data\port.txt
curl -s --max-time 2 "http://127.0.0.1:%PORT%/api/health" 2>nul | findstr /c:"freemusic" >nul
if not errorlevel 1 goto :open
start "" /b "FreeMusic.exe" --no-browser
set /a TRY=0
:wait
timeout /t 1 /nobreak >nul
set /a TRY+=1
if exist "data\port.txt" set /p PORT=<data\port.txt
curl -s --max-time 2 "http://127.0.0.1:%PORT%/api/health" 2>nul | findstr /c:"freemusic" >nul
if not errorlevel 1 goto :open
if %TRY% lss 20 goto :wait
echo [!] 服务没有响应，看看同目录的 server.log
pause
exit /b 1
:open
start "" "http://127.0.0.1:%PORT%/"
'''
# 批处理文件统一用 UTF-8（无 BOM）+ chcp 65001，中文提示在 Windows 10/11 的 cmd 里正常显示
io.open(os.path.join(OUT, '启动.bat'), 'w', encoding='utf-8', newline='\r\n').write(BAT)

LAN_BAT = r'''@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FreeMusic 局域网共享（同一 WiFi 可访问）
echo.
echo   FreeMusic 局域网共享模式（免安装版）
echo   ---------------------------------------------
echo   启动后，同一 WiFi 下的手机 / 平板 / 电脑
echo   用浏览器打开下面显示的「局域网地址」即可。
echo.
set "PORT=8931"
if exist "data\port.txt" set /p PORT=<data\port.txt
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
start "" /b "FreeMusic.exe" --no-browser --host=0.0.0.0
set /a TRY=0
:waitport
timeout /t 1 /nobreak >nul
set /a TRY+=1
if exist "data\port.txt" set /p PORT=<data\port.txt
curl -s --max-time 2 "http://127.0.0.1:%PORT%/api/health" 2>nul | findstr /c:"freemusic" >nul
if not errorlevel 1 goto :ready
if %TRY% lss 20 goto :waitport
echo   [!] 服务 20 秒内没有响应，看看同目录的 server.log。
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
'''
io.open(os.path.join(OUT, '局域网共享.bat'), 'w', encoding='utf-8', newline='\r\n').write(LAN_BAT)

io.open(os.path.join(OUT, '先看我.txt'), 'w', encoding='utf-8-sig').write(
    '免费音乐台 FreeMusic v%s（免安装版）\n'
    '========================================\n\n'
    '1) 双击 启动.bat，浏览器自动打开，就能听歌。\n'
    '2) 停止：双击 停止服务.bat，或任务管理器结束 FreeMusic.exe。\n'
    '3) 想给同一 WiFi 的手机听：\n'
    '   · 双击 局域网共享.bat，窗口里会打印「给别人用」的地址（形如 http://192.168.1.3:8931/）\n'
    '   · 手机 / 电脑浏览器打开这个地址即可（防火墙弹窗点“允许”）\n'
    '   · 如果之前双击过 启动.bat（仅本机模式），先运行 停止服务.bat，再运行 局域网共享.bat\n'
    '4) FreeMusic.exe 和 static 文件夹必须放在一起，别只拷 exe。\n'
    '5) 收藏/歌单在 data 文件夹，升级时保留它就不会丢。\n'
    '6) 首次启动慢 1~2 秒（解包）属正常。\n'
    '7) 本项目仅供学习交流，不得用于商业用途；音乐版权归原权利人所有，请于 24 小时内删除试听/下载内容。\n' % VER
)

files = []
for base, _d, fs in os.walk(OUT):
    for fn in fs:
        files.append(os.path.join(base, fn))

with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED) as z:
    for f in files:
        z.write(f, os.path.join(os.path.basename(OUT), os.path.relpath(f, OUT)))

print('目录:', OUT)
print('文件数:', len(files))
print('zip : %s  (%.1f MB)' % (ZIP, os.path.getsize(ZIP) / 1024 / 1024))
