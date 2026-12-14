#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FreeMusic 单元测试（离线，不访问外网）：缓存单飞 / SWR / 负缓存 / QQ 熔断 / 合成 mid。

运行：python tools/test_units.py
"""
import importlib.util
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["FREEMUSIC_DATA"] = tempfile.mkdtemp(prefix="fm-unit-")
spec = importlib.util.spec_from_file_location("fm_server", os.path.join(ROOT, "server.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("  [%s] %-44s %s" % ("PASS" if ok else "FAIL", name, detail))


print("== 1. _cached single-flight（并发同 key 只算一次）")
calls = {"n": 0}


def slow():
    calls["n"] += 1
    time.sleep(0.35)
    return {"items": [1, 2, 3], "who": calls["n"]}


res = []
ts = [threading.Thread(target=lambda: res.append(m._cached("sf-key", 60, slow))) for _ in range(12)]
t0 = time.perf_counter()
for t in ts:
    t.start()
for t in ts:
    t.join()
dt = time.perf_counter() - t0
check("fn called exactly once", calls["n"] == 1, "calls=%d" % calls["n"])
check("all callers got same result", all(r == res[0] for r in res) and len(res) == 12)
check("wall ~ one slow call", 0.3 < dt < 0.9, "%.2fs" % dt)

print("== 2. stale-while-revalidate（过期先返回旧值，后台只刷一次）")
calls2 = {"n": 0}


def make_val():
    calls2["n"] += 1
    v = {"items": [calls2["n"]], "round": calls2["n"]}
    if calls2["n"] >= 2:
        time.sleep(0.45)
    return v


v1 = m._cached("swr-key", 0.15, make_val, stale=5)
time.sleep(0.25)
held, times = [], []


def hit_stale():
    t = time.perf_counter()
    held.append(m._cached("swr-key", 0.15, make_val, stale=5))
    times.append(time.perf_counter() - t)


ts = [threading.Thread(target=hit_stale) for _ in range(6)]
for t in ts:
    t.start()
for t in ts:
    t.join()
check("stale returned immediately", all(h == v1 for h in held) and max(times) < 0.15,
      "max=%.3fs" % max(times))
time.sleep(0.60)                      # 等后台那次慢刷新（0.45s）完成
check("background refresh ran once", calls2["n"] == 2, "calls=%d" % calls2["n"])
with m._cache_lock:
    v3 = m._cache["swr-key"][1]
check("new value cached after refresh", v3.get("round") == 2, str(v3))
v4 = m._cached("swr-key", 0.15, make_val, stale=5)
check("still returns refreshed value", v4.get("round") == 2)

print("== 3. 负缓存（空结果只缓存很短时间）")
m._cached("neg-key", 600, lambda: {"items": []})
with m._cache_lock:
    stored_ttl = m._cache["neg-key"][2]
check("empty items -> short ttl", stored_ttl <= 20, "ttl=%s" % stored_ttl)

print("== 4. QQ 搜索熔断")
orig_query, orig_musicu = m.QQ._query, m.QQ._query_musicu
orig_dead = m.QQ._dead_until
try:
    m.QQ._dead_until = 0.0
    hit_count = {"n": 0}
    m.QQ._query = lambda *a, **k: (hit_count.__setitem__("n", hit_count["n"] + 1) or [])
    m.QQ._query_musicu = lambda *a, **k: []
    r = m.QQ.search("abc")
    check("failed search returns []", r == [] and hit_count["n"] >= 1)
    check("breaker opened", m.QQ._dead_until > time.time() + 500, "%.0fs left" % (m.QQ._dead_until - time.time()))
    before = hit_count["n"]
    r = m.QQ.search("def")
    check("open breaker short-circuits", r == [] and hit_count["n"] == before, "calls=%d" % hit_count["n"])
    m.QQ._dead_until = time.time() - 1          # 熔断到期 -> half-open 试探
    m.QQ._query = lambda *a, **k: [{"mid": "qq1", "name": "x", "artist": "y"}]
    r = m.QQ.search("abc")
    check("half-open probe succeeds", len(r) == 1)
    check("breaker closed after success", m.QQ._dead_until == 0.0, str(m.QQ._dead_until))
finally:
    m.QQ._query, m.QQ._query_musicu, m.QQ._dead_until = orig_query, orig_musicu, orig_dead

print("== 5. search_all 合成 mid + 跨源去重（离线桩数据）")
om, ok_, oqqa, oqqd = m.Migu.search, m.Kuwo.search, m.QQ.available, m.QQ._dead_until
try:
    m.QQ._dead_until = time.time() + 999            # 模拟 QQ 熔断中
    m.Migu.search = lambda kw: [
        {"cid": "600001", "name": "晴天", "artist": "周杰伦", "album": "叶惠美", "dur": 269, "cover": "http://x/c.jpg"},
        {"cid": "600002", "name": "七里香", "artist": "周杰伦", "album": "七里香", "dur": 299, "cover": ""},
    ]
    m.Kuwo.search = lambda kw: [
        {"rid": "900001", "name": "晴天", "artist": "周杰伦", "dur": 269},       # 与咪咕重复，应被去重
        {"rid": "900002", "name": "稻香", "artist": "周杰伦", "dur": 223},
    ]
    got = m.search_all("合成测试%d" % time.time(), 20)
    items = got["items"]
    mids = [x["mid"] for x in items]
    check("three unique items after dedupe", len(items) == 3, "n=%d mids=%s" % (len(items), mids))
    check("migu mid synthesized", "migu:600001" in mids)
    check("kuwo mid synthesized", "kuwo:900002" in mids)
    check("no empty mid", all(mids))
    check("sources reported", got["sources"].get("migu") == 2 and got["sources"].get("kuwo") == 2, str(got["sources"]))
finally:
    m.Migu.search, m.Kuwo.search, m.QQ.available, m.QQ._dead_until = om, ok_, oqqa, oqqd

print("== 6. 推荐/每日/电台 离线桩数据（不访问外网）")
osearch, ochart = m.search_all, m.Chart.fetch
try:
    def fake_search(kw, limit=30):
        seed = abs(hash(kw)) % 100000
        items = []
        for i in range(1, 22):
            artist = "周杰伦" if kw.startswith("周杰伦") else "歌手%s" % (chr(65 + seed % 26))
            items.append({"mid": "s%d_%d" % (seed, i), "name": "热歌%d" % i, "artist": artist,
                          "album": "", "dur": 200, "cover": "", "vip": 0, "source": "migu"})
        return {"items": items, "sources": {"migu": len(items)}}

    def fake_chart(kind="hot", limit=60):
        return {"kind": kind, "name": kind, "desc": "", "update_time": "x",
                "items": [{"mid": "c%d" % i, "name": "榜%d" % i, "artist": "歌手%d" % i, "dur": 180,
                           "cover": "", "vip": 0, "rank": i + 1, "heat": 100 - i}
                          for i in range(1, 61)]}

    m.search_all, m.Chart.fetch = fake_search, fake_chart
    m.Store.add({"mid": "fav1", "name": "晴天", "artist": "周杰伦", "dur": 269, "cover": ""})
    rec = m.recommend(12)
    check("recommend uses fav artist + fills chart", rec["personalized"] and len(rec["items"]) == 12,
          "n=%d" % len(rec["items"]))
    check("recommend reasons present", all(x.get("reason") for x in rec["items"]))
    check("recommend artist capped at 2", sum(1 for x in rec["items"] if x.get("reason") == "因为你收藏了 周杰伦") == 2,
          str([x.get("reason") for x in rec["items"][:3]]))
    check("recommend excludes favorite", all(x["mid"] != "fav1" for x in rec["items"]))
    dl = m.daily_songs(12)
    check("daily builds 12", len(dl["items"]) == 12 and dl["personalized"] and dl["seeds"] == ["周杰伦"], str(dl["seeds"]))
    rd = m.radio_songs("study", 20)
    check("radio builds 20", len(rd["items"]) == 20, "n=%d" % len(rd["items"]))
    check("radio items have mid", all(x.get("mid") for x in rd["items"]))
    rd2 = m.radio_songs("study", 20)
    check("radio deterministic in same day", [x["mid"] for x in rd["items"]] == [x["mid"] for x in rd2["items"]])

    print("== 7. 推荐管理（隔离数据目录）")
    settings = m.Recommendations.settings()
    pinned = {"mid": "pin", "name": "首页主推", "artist": "精选歌手"}
    second = {"mid": "second", "name": "第二首", "artist": "搭档 / 精选歌手"}
    mixed = m.Recommendations.save(dict(settings, songs=[pinned, second, pinned]))
    songs = m.recommend(12)["items"]
    check("mixed pins then fills", len(songs) == 12 and [s["mid"] for s in songs[:2]] == ["pin", "second"])
    check("duplicate pin removed", len(mixed["songs"]) == 2)
    manual = m.Recommendations.save(dict(mixed, mode="manual"))
    check("manual only", len(m.recommend(12)["items"]) == 2)
    blocked = m.Recommendations.save(dict(manual, blockedArtists=["精选歌手"]))
    check("artist block covers collaborations", not m.recommend(12)["items"])
    restored = m.Recommendations.save(dict(blocked, blockedArtists=[], blockedSongs=[dict(pinned, mid="other")]))
    check("track block matches across sources", [s["mid"] for s in m.recommend(12)["items"]] == ["second"])
    auto = m.Recommendations.save(dict(restored, mode="auto", interval="manual", weights=[0, 0, 100]))
    fixed = m.recommend(12)
    check("auto ignores pins and disabled sources", fixed["pinned"] == 0 and all(s["mid"].startswith("c") for s in fixed["items"]))
    m.Chart.fetch = lambda *args: {"items": []}
    check("manual update persists pool", m.recommend(12)["items"] == fixed["items"])
    m.Chart.fetch = fake_chart
    for label, payload in [("stale revision", restored), ("zero weights", dict(auto, weights=[0, 0, 0])),
                           ("too many pins", dict(auto, songs=[pinned] * 13))]:
        try:
            m.Recommendations.save(payload)
            check(label, False)
        except ValueError:
            check(label, m.Recommendations.settings() == auto)
    m.Library.history_add(dict(pinned, artist="周杰伦"))
    updated = m.Recommendations.save(dict(auto, weights=[0, 100, 0], renew=True))
    recent = m.recommend(12)["items"]
    check("history weight and refresh", updated["refresh"] == 1 and bool(recent) and
          all(s["reason"] == "最近听过 周杰伦" for s in recent))
    pid = m.Library.create("推荐测试")
    m.Recommendations.save(dict(updated, playlists=[dict(id=pid, name="推荐测试", local=True)]))
    m.Library.rename(pid, "改名")
    check("featured playlist rename", m.Recommendations.settings()["playlists"][0]["name"] == "改名")
    m.Library.delete(pid)
    check("deleted playlist removed", not m.Recommendations.settings()["playlists"])
finally:
    m.search_all, m.Chart.fetch = osearch, ochart

print("\n==== %d passed, %d failed ====" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:", ", ".join(FAIL))
    sys.exit(1)
