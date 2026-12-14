# -*- coding: utf-8 -*-
r"""把 FreeMusic 打成可以发给别人的 zip / 文件夹。

用法： python tools/pack.py [--out 目录]
产物： dist/FreeMusic-<版本>-<日期>.zip
"""
import argparse
import os
import re
import shutil
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 要带上的东西（其它一律不带：data 收藏、日志、备份都不该发给别人）
WANT_FILES = [
    "server.py",
    "README.md",
    "启动.bat",
    "停止服务.bat",
    "局域网共享.bat",
    "打包给别人.bat",
]
WANT_DIRS = ["static"]
SKIP_NAME = (".bak", ".log", ".pyc", ".corrupt", ".tmp")
SKIP_DIR = {"data", "docs", "dist", "tools", "build", "__pycache__", ".git"}


def skip_file(fn):
    low = fn.lower()
    return any(k in low for k in SKIP_NAME)


def version():
    try:
        with open(os.path.join(ROOT, "server.py"), encoding="utf-8") as f:
            m = re.search(r'server_version\s*=\s*"FreeMusic/([\d.]+)"', f.read())
            if m:
                return m.group(1)
    except Exception:
        pass
    return "unknown"


def copy_tree(src, dst):
    for base, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR and d != "__pycache__"]
        rel = os.path.relpath(base, src)
        target = os.path.join(dst, rel) if rel != "." else dst
        os.makedirs(target, exist_ok=True)
        for fn in files:
            if skip_file(fn):
                continue
            shutil.copy2(os.path.join(base, fn), os.path.join(target, fn))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--no-zip", action="store_true", help="只生成文件夹")
    args = ap.parse_args()

    ver = version()
    stamp = time.strftime("%Y%m%d")
    name = "FreeMusic-%s-%s" % (ver, stamp)
    stage = os.path.join(args.out, name)

    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage, exist_ok=True)

    missing = []
    for fn in WANT_FILES:
        src = os.path.join(ROOT, fn)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(stage, fn))
        else:
            missing.append(fn)
    for dn in WANT_DIRS:
        src = os.path.join(ROOT, dn)
        if os.path.isdir(src):
            copy_tree(src, os.path.join(stage, dn))
        else:
            missing.append(dn + "/")

    # 给对方的第一句话
    with open(os.path.join(stage, "先看我.txt"), "w", encoding="utf-8-sig") as f:
        f.write(
            "免费音乐台 FreeMusic v%s\n"
            "========================================\n\n"
            "【怎么用】\n"
            "1. 先装 Python 3.10 或更新版本：https://www.python.org/downloads/\n"
            "   安装时一定要勾上 “Add python.exe to PATH”。\n"
            "2. 双击 启动.bat，浏览器会自动打开（默认 http://127.0.0.1:8931/）。\n"
            "3. 想给同一 WiFi 下的手机听：双击 局域网共享.bat，用手机打开它显示的地址。\n\n"
            "【不想装 Python？】\n"
            "让发给你的人用「打包成exe.bat」生成 exe 版本，双击就能开。\n\n"
            "【注意】\n"
            "· 首次启动 Windows 防火墙会弹窗，点“允许”才能被别人访问。\n"
            "· data 文件夹是你自己的收藏/歌单，升级时不要删；本安装包里不带 data。\n"
            "· 音源来自公开接口，个别歌曲可能匹配到翻唱或只有片段。\n"
            "· 本项目仅供学习交流，不得用于商业用途；音乐版权归原权利人所有，请于 24 小时内删除试听/下载内容。\n" % ver
        )

    print("版本 %s  缺少: %s" % (ver, ", ".join(missing) if missing else "无"))

    if args.no_zip:
        print("目录:", stage)
        return 0

    zip_path = os.path.join(args.out, name + ".zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(stage):
            for fn in files:
                full = os.path.join(base, fn)
                z.write(full, os.path.join(name, os.path.relpath(full, stage)))
    size = os.path.getsize(zip_path)
    print("打包完成: %s  (%.1f MB)" % (zip_path, size / 1024 / 1024))
    print("内含 %d 个文件" % sum(len(fs) for _b, _d, fs in os.walk(stage)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
