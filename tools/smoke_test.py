#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FreeMusic 冒烟测试：python tools/smoke_test.py --port 8952 [--auth user:pass]

对运行中的服务做端到端校验（搜索 / 推荐 / 每日 / 电台 / 解析 / 缓存头 / gzip / ETag /
鉴权 / 参数边界 / POST 限额 / 并发单飞），并打印每个接口耗时。
"""
import argparse
import gzip
import http.client
import json
import sys
import threading
import time
import urllib.parse

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8931)
ap.add_argument("--auth", default="")
ap.add_argument("--legacy", action="store_true", help="只测耗时，不校验新功能")
A = ap.parse_args()

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("  [%s] %-46s %s" % ("PASS" if ok else "FAIL", name, detail))


def call(path, method="GET", body=None, headers=None, timeout=40, auth=None):
    c = http.client.HTTPConnection("127.0.0.1", A.port, timeout=timeout)
    h = dict(headers or {})
    if auth:
        import base64
        h["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % auth).encode()).decode()
    if body is not None and not isinstance(body, (bytes, bytearray)):
        body = json.dumps(body).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    t = time.perf_counter()
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    hdrs = r.getheaders()
    dt = time.perf_counter() - t
    c.close()
    return r.status, hdrs, data, dt


def H(hdrs, name):
    return [v for k, v in hdrs if k.lower() == name.lower()]


def jget(path, auth=None, timeout=40):
    st, hd, body, dt = call(path, auth=auth, timeout=timeout)
    try:
        d = json.loads(body.decode("utf-8"))
    except Exception:
        d = {}
    print("  %-44s %5d %6.2fs" % (path[:44], st, dt))
    return st, d, dt


def q(kw):
    return urllib.parse.quote(kw)


auth = tuple(A.auth.split(":", 1)) if A.auth else None

print("== 1. health / 基础")
st, d, _ = jget("/api/health")
check("health ok", st == 200 and d.get("ok") is True, str(d))

print("== 2. 搜索")
st, d, dt = jget("/api/search?kw=" + q("晴天") + "&n=30")
items = d.get("data") or []
srcs = d.get("sources") or {}
if not A.legacy:
    check("search returns items", st == 200 and len(items) >= 10, "n=%d sources=%s" % (len(items), srcs))
    check("search items all have mid", all(x.get("mid") for x in items),
          "empty=%d" % sum(1 for x in items if not x.get("mid")))
    check("search has migu/kuwo fallback", ("migu" in srcs or "kuwo" in srcs), str(srcs))
    check("search cold fast (<4.5s)", dt < 4.5, "%.2fs" % dt)
    st2, d2, dt2 = jget("/api/search?kw=" + q("晴天") + "&n=30")
    check("search warm cached (<0.3s)", dt2 < 0.3 and len(d2.get("data") or []) == len(items), "%.2fs" % dt2)

print("== 3. 空收藏时：推荐 / 每日 / 电台")
st, rec0, dt = jget("/api/recommend?limit=12")
if not A.legacy:
    check("recommend empty -> 12 items", st == 200 and len((rec0.get("data") or {}).get("items") or []) == 12,
          "n=%d" % len((rec0.get("data") or {}).get("items") or []))
    check("recommend empty fast (<2s)", dt < 2.0, "%.2fs" % dt)
st, daily0, dt = jget("/api/daily?limit=12")
it0 = (daily0.get("data") or {}).get("items") or []
if not A.legacy:
    check("daily empty -> >=12 items", len(it0) >= 12, "n=%d" % len(it0))
    check("daily items have mid", all(x.get("mid") for x in it0))
    check("daily fast (<4.5s)", dt < 4.5, "%.2fs" % dt)
st, radio, dt = jget("/api/radio?scene=study&limit=20")
rit = (radio.get("data") or {}).get("items") or []
if not A.legacy:
    check("radio study -> >=8 items", len(rit) >= 8, "n=%d" % len(rit))
    check("radio items have mid", all(x.get("mid") for x in rit))
    check("radio fast (<4.5s)", dt < 4.5, "%.2fs" % dt)
    st, radio2, dt = jget("/api/radio?scene=sleep&limit=20")
    check("radio sleep -> >=8 items", len((radio2.get("data") or {}).get("items") or []) >= 8,
          "n=%d" % len((radio2.get("data") or {}).get("items") or []))

print("== 4. 收藏一首后：个性化推荐 / 每日")
st, hot, _ = jget("/api/hot?kind=hot&limit=10")
hot_items = (hot.get("data") or {}).get("items") or []
chosen = hot_items[0] if hot_items else {"mid": "test", "name": "晴天", "artist": "周杰伦", "dur": 269}
st, _, fav, _ = call("/api/favorite", "POST", {"action": "add", "song": chosen})
check("favorite add", st == 200, json.loads(fav.decode()).get("ok") and "")
st, rec1, dt = jget("/api/recommend?limit=12")
rd = rec1.get("data") or {}
ritems = rd.get("items") or []
if not A.legacy:
    check("recommend personalized", rd.get("personalized") is True and rd.get("favCount") == 1, str(rd.get("favCount")))
    check("recommend fav -> 12 items", len(ritems) == 12, "n=%d" % len(ritems))
    check("recommend has reason", bool(ritems) and all(x.get("reason") for x in ritems),
          str(ritems[0].get("reason") if ritems else ""))
    check("recommend excludes favorited", all(x.get("mid") != chosen.get("mid") for x in ritems))
    check("recommend fav cold (<5s)", dt < 5.0, "%.2fs" % dt)
st, daily1, dt = jget("/api/daily?limit=12")
dd = daily1.get("data") or {}
if not A.legacy:
    check("daily personalized w/ seed", dd.get("personalized") is True and bool(dd.get("seeds")), str(dd.get("seeds")))
    check("daily fav -> >=12 items", len(dd.get("items") or []) >= 12, "n=%d" % len(dd.get("items") or []))
    check("daily fav cold (<5s)", dt < 5.0, "%.2fs" % dt)

print("== 5. 榜单 / 解析 / 其他")
st, d, dt = jget("/api/hot?kind=hot&limit=60")
if not A.legacy:
    # QQ 热歌榜本身最多约 50 首，这里只要求数量充足即可
    check("hot -> >= 40 items", len((d.get("data") or {}).get("items") or []) >= 40,
          "n=%d" % len((d.get("data") or {}).get("items") or []))
song = (d.get("data") or {}).get("items", [{}])[0] or {}
qs = urllib.parse.urlencode({"mid": song.get("mid") or "", "name": song.get("name") or "",
                             "artist": song.get("artist") or "", "dur": song.get("dur") or 0})
st, res, dt = jget("/api/resolve?" + qs, timeout=60)
if not A.legacy:
    u = str(res.get("url", ""))
    check("resolve ok", st == 200 and res.get("ok") is True and (u.startswith("http") or u.startswith("/api/")),
          "%s %s url=%s" % (res.get("source"), res.get("quality"), u[:40]))
st, d, dt = jget("/api/hot?kind=hot&limit=abc")
check("bad limit falls back", st == 200 and len((d.get("data") or {}).get("items") or []) > 0)
st, d, dt = jget("/api/daily?limit=-5")
if not A.legacy:
    check("negative limit clamped", st == 200 and len((d.get("data") or {}).get("items") or []) == 12)
st, d, dt = jget("/api/suggest?kw=" + q("周杰伦"))
check("suggest 200", st == 200)
st, d, dt = jget("/api/singers?area=all&n=10")
if not A.legacy:
    check("singers -> >= 10", len(d.get("data") or []) >= 10, "n=%d" % len(d.get("data") or []))
st, d, dt = jget("/api/discover/list?key=cat:136&n=6")
check("discover list", st == 200)

if not A.legacy:
    print("== 6. 静态资源：gzip / ETag / Cache-Control")
    st, hd, raw, _ = call("/app.js")
    etag = (H(hd, "ETag") or [""])[0]
    check("app.js 200", st == 200 and len(raw) > 10000, "raw=%d" % len(raw))
    check("app.js ETag present", bool(etag), etag)
    check("app.js Cache-Control single", len(H(hd, "Cache-Control")) == 1, str(H(hd, "Cache-Control")))
    st, hd, gz, _ = call("/app.js", headers={"Accept-Encoding": "gzip"})
    ce = (H(hd, "Content-Encoding") or [""])[0]
    ok_gz = ce == "gzip" and gzip.decompress(gz) == raw
    check("app.js gzip smaller + identical", ok_gz, "gzip=%d raw=%d" % (len(gz), len(raw)))
    check("Vary: Accept-Encoding", "Accept-Encoding" in (H(hd, "Vary") or [""])[0])
    st, hd, body, _ = call("/app.js", headers={"If-None-Match": etag})
    check("If-None-Match -> 304", st == 304 and not body, "status=%d" % st)
    st, hd, body, _ = call("/index.html")
    check("index.html no-cache", (H(hd, "Cache-Control") or [""])[0] == "no-cache", str(H(hd, "Cache-Control")))
    st, hd, body, _ = call("/app.js?v=26")
    check("versioned asset immutable", "immutable" in (H(hd, "Cache-Control") or [""])[0], str(H(hd, "Cache-Control")))
    st, hd, rawj, _ = call("/api/hot?kind=hot&limit=60", headers={"Accept-Encoding": "gzip"})
    check("json gzip", (H(hd, "Content-Encoding") or [""])[0] == "gzip" and gzip.decompress(rawj).startswith(b"{"))

    print("== 7. 封面：Cache-Control 不重复")
    if song.get("cover"):
        st, hd, body, dt = call("/api/cover?u=" + q(song["cover"]))
        check("cover 200", st == 200 and len(body) > 500, "bytes=%d %.2fs" % (len(body), dt))
        check("cover Cache-Control single", len(H(hd, "Cache-Control")) == 1, str(H(hd, "Cache-Control")))
        check("cover 24h cache", "max-age=86400" in (H(hd, "Cache-Control") or [""])[0])

    print("== 8. POST 限额 / 非对象 JSON / OPTIONS")
    st, hd, body, _ = call("/api/favorite", "POST", b'{"action":"add"}',
                           {"Content-Type": "application/json", "Content-Length": str(5 * 1024 * 1024)})
    check("oversized body -> 413", st == 413, "status=%d" % st)
    st, hd, body, _ = call("/api/favorite", "POST", b"[1,2,3]")
    check("non-object JSON -> 400", st == 400, "status=%d" % st)
    st, hd, body, _ = call("/api/favorite", "OPTIONS")
    check("OPTIONS -> 204", st == 204)
    st, hd, body, _ = call("/api/favorite", "POST", b"{bad")
    check("bad JSON -> 400", st == 400)

    print("== 9. 并发单飞：同一个未缓存关键词 8 个并发请求")
    kw = "测试单飞%d" % int(time.time())
    out = []

    def hit():
        s, h, b, t = call("/api/search?kw=" + q(kw) + "&n=20")
        out.append((s, t))
    ts = [threading.Thread(target=hit) for _ in range(8)]
    t0 = time.perf_counter()
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wall = time.perf_counter() - t0
    check("8 concurrent all 200", all(s == 200 for s, _ in out), "wall=%.2fs max=%.2fs" % (wall, max(t for _, t in out)))
    check("concurrent wall < 5s (single-flight)", wall < 5.0, "%.2fs" % wall)

print("\n==== %d passed, %d failed ====" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:", ", ".join(FAIL))
    sys.exit(1)
