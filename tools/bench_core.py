#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核心逻辑冷/热耗时对比：python tools/bench_core.py [server模块路径] [--fav]

不启动 HTTP 服务，直接加载指定版本的 server.py，在隔离的临时数据目录里调用核心函数。
"""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import time

args = [a for a in sys.argv[1:] if not a.startswith("--")]
with_fav = "--fav" in sys.argv[1:]
path = args[0] if args else os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")
tmp = tempfile.mkdtemp(prefix="fm-bench-")
os.environ["FREEMUSIC_DATA"] = tmp

spec = importlib.util.spec_from_loader("fm_server", importlib.machinery.SourceFileLoader("fm_server", path))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def bench(name, fn):
    t = time.perf_counter()
    try:
        r = fn()
        err = ""
    except Exception as e:  # noqa: BLE001
        r = None
        err = "%s: %s" % (type(e).__name__, e)
    dt = time.perf_counter() - t
    info = ""
    if isinstance(r, dict):
        items = r.get("items")
        if items is not None:
            info = "items=%d sources=%s" % (len(items), r.get("sources") or "-")
            if items and "mid" in items[0]:
                info += " empty_mid=%d" % sum(1 for x in items if not x.get("mid"))
        elif "url" in r:
            info = "url=%s" % ("yes" if r.get("url") else "no")
        else:
            info = "keys=%s" % ",".join(list(r)[:4])
    print("%-30s %7.2fs  %s %s" % (name, dt, info, err))


print("== module:", path)
bench("search_all('晴天') cold", lambda: m.search_all("晴天", 30))
bench("search_all('晴天') warm", lambda: m.search_all("晴天", 30))
bench("search_all('周杰伦') cold", lambda: m.search_all("周杰伦", 12))
bench("recommend(12) empty", lambda: m.recommend(12))
bench("daily_songs(12) empty", lambda: m.daily_songs(12))
bench("radio_songs('study')", lambda: m.radio_songs("study"))
bench("Chart.fetch('hot',60) cold", lambda: m.Chart.fetch("hot", 60))
bench("Chart.fetch('hot',60) warm", lambda: m.Chart.fetch("hot", 60))

if with_fav:
    try:
        hot = m.Chart.fetch("hot", 10)["items"][0]
        m.Store.add(hot)
    except Exception as e:  # noqa: BLE001
        print("Store.add failed:", e)
    bench("recommend(12) fav1 cold", lambda: m.recommend(12))
    bench("recommend(12) fav1 warm", lambda: m.recommend(12))
    bench("daily_songs(12) fav1 cold", lambda: m.daily_songs(12))
