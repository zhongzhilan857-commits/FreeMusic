"""生成 FreeMusic 源码包或 Windows 免安装包。"""
import argparse
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r'^APP_VERSION = "([^"]+)"', (ROOT / "server.py").read_text("utf-8"), re.M)[1]
REPO = "https://github.com/zhongzhilan857-commits/FreeMusic/raw/refs/heads/main/"
RUNTIME = ["启动.bat", "停止服务.bat", "局域网共享.bat"]
STATIC = ["index.html", "app.js", "style.css", "immersive.css", "waves.jpg", "favicon.svg"]


def build_exe():
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize <= 2**32:
        sys.exit("请在 Windows x64 上使用 64 位 Python 打包。")
    build = ROOT / "build"
    env = build / "pack-env"
    python = env / "Scripts/python.exe"
    if not python.exists():
        subprocess.run([sys.executable, "-m", "venv", env], check=True)
    subprocess.run([python, "-m", "pip", "install", "--disable-pip-version-check",
                    "pyinstaller==6.22.3"], check=True)
    subprocess.run([python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
                    "--log-level", "WARN", "--name", "FreeMusic", "--distpath", build / "dist",
                    "--workpath", build / "work", "--specpath", build / "spec",
                    ROOT / "server.py"], check=True, cwd=build)
    exe = build / "dist/FreeMusic.exe"
    if subprocess.check_output([exe, "--version"], text=True).strip() != f"FreeMusic {VERSION}":
        sys.exit("免安装版版本校验失败")
    return exe


def package(out, kind):
    name = f"FreeMusic-{VERSION}-{kind}"
    files = {path: ROOT / path for path in RUNTIME + ["static/" + s for s in STATIC]}
    if kind == "source":
        for path in ("server.py", "打包发布.bat", "tools/pack.py"):
            files[path] = ROOT / path
        requirement = "需要 Python 3.10 或更高版本，并将 python 加入 PATH。"
    else:
        files["FreeMusic.exe"] = build_exe()
        requirement = "适用于 Windows x64，无需安装 Python。"
    guide = f"""FreeMusic v{VERSION}
{requirement}
请完整解压后双击「启动.bat」。用「停止服务.bat」关闭服务。
切换到共享前先停止服务，仅在可信网络使用「局域网共享.bat」。
升级前停止旧版，备份并复制 data 文件夹到新版目录。
仅供个人学习交流，请尊重音乐版权。
"""
    readme = (ROOT / "README.md").read_text("utf-8")
    for prefix in ('src="', ']('):
        readme = readme.replace(prefix + "docs/", prefix + REPO + "docs/")
    out.mkdir(parents=True, exist_ok=True)
    target = out / (name + ".zip")
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel, source in files.items():
                archive.write(source, f"{name}/{rel}")
            archive.writestr(f"{name}/先看我.txt", guide.encode("utf-8-sig"))
            archive.writestr(f"{name}/README.md", readme)
        with zipfile.ZipFile(path) as archive:
            if archive.testzip():
                raise ValueError("压缩包校验失败")
        path.replace(target)
        print(f"已生成 {target}")
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", nargs="?", choices=("source", "win64", "all"), default="source")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    for kind in ("source", "win64") if args.kind == "all" else (args.kind,):
        package(args.out, kind)
