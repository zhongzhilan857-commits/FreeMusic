#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FreeMusic —— 本地音乐播放器（仅供学习交流，纯标准库，无需 pip 安装任何依赖）
本程序不提供、不分发任何音频内容，相关数据来自第三方公开接口，版权归原权利人所有。

能力：
  1) 热歌榜 / 新歌榜，支持「热度 / 更新时间」两种排序
  2) 多源搜索（曲库、封面、时长等信息来自公开接口）
  3) 收藏 / 取消收藏 / 我的收藏（落盘到 data/favorites.json，重启不丢）
  4) 基于收藏行为的推荐：提歌手权重 → 拉该歌手热门 + 榜单同歌手曲目，并注明推荐理由
  5) 播放：多音源并行解析，本地代理透传 Range

启动：python server.py          （默认 http://127.0.0.1:8931/）
      python server.py --port 9000 --no-browser
"""
import base64
import datetime
import glob
import gzip
import hashlib
import hmac
import http.client
import json
import os
import queue
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("FREEMUSIC_PORT", "8931"))
DEFAULT_HOST = os.environ.get("FREEMUSIC_HOST", "127.0.0.1")
def _base_dir():
    """源码运行用 __file__，PyInstaller 打包后要跟着 exe 走。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


HERE = _base_dir()
STATIC = os.path.join(HERE, "static")
DATA = os.environ.get("FREEMUSIC_DATA") or os.path.join(HERE, "data")
APP_TAG = "freemusic"
APP_VERSION = "2.6"
INSTANCE = hashlib.sha256(os.fsencode(os.path.normcase(os.path.realpath(DATA)))).hexdigest()[:24]
AUTH_CREDS = None          # (user, pass)；None 表示不启用登录保护
MAX_BODY = 1024 * 1024     # POST 请求体上限 1MB

UA_DESK = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

ALLOW_HOSTS = (
    "qq.com", "qqmusic.qq.com", "stream.qqmusic.qq.com", "music.126.net",
    "kuwo.cn", "kwcdn.kuwo.cn", "sycdn.kuwo.cn", "bdcdn.kuwo.cn",
    "migu.cn", "nf.migu.cn", "freest.nf.migu.cn", "freetyst.nf.migu.cn",
    "bilivideo.com", "bilivideo.cn", "bilibili.com", "hdslb.com",
    "qpic.cn", "gtimg.cn", "y.qq.com",
)

os.makedirs(DATA, exist_ok=True)


# --------------------------------------------------------------------------- #
# 基础 HTTP
# --------------------------------------------------------------------------- #
class Resp:
    __slots__ = ("status", "headers", "body", "url")

    def __init__(self, status, headers, body, url):
        self.status, self.headers, self.body, self.url = status, headers, body, url

    def json(self):
        txt = self.body.decode("utf-8", "ignore").strip()
        txt = re.sub(r"^[\w$.]+\((.*)\)$", r"\1", txt, flags=re.S)   # jsonp 解包
        return json.loads(txt)

    def text(self):
        return self.body.decode("utf-8", "ignore")


def http_get(url, headers=None, timeout=12, data=None, method=None):
    h = {"User-Agent": UA_DESK, "Accept": "*/*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Resp(r.getcode(), dict(r.headers), r.read(), r.geturl())
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        return Resp(e.code, dict(e.headers or {}), body, url)
    except Exception as e:
        return Resp(-1, {}, str(e).encode(), url)


def norm(s):
    s = (s or "").lower()
    # 「我怀念的-《某剧》主题曲」这类尾巴先砍掉，再走括号与标点清洗
    s = re.sub(r"[-–—]\s*《.*$", "", s)
    s = re.sub(r"[-–—]\s*(电视剧|电影|动画|片头|片尾|主题曲|插曲|推广曲|宣传曲).*$", "", s)
    s = re.sub(r"[\(（\[【〔].*?[\)）\]】〕]", "", s)
    s = re.sub(r"[\s\-_·,，.。!！?？'\"“”‘’/\\|&+]", "", s)
    return s


def parse_dur(v):
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v or "").strip()
    if s.isdigit():
        n = int(s)
        return n // 1000 if n > 10000 else n
    parts = [p for p in re.split(r"[:：]", s) if p.strip().isdigit()]
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def mmss(sec):
    sec = int(sec or 0)
    return "%d:%02d" % (sec // 60, sec % 60)


# --------------------------------------------------------------------------- #
# 音源匹配打分
# --------------------------------------------------------------------------- #
HARD_VARIANT_RE = re.compile(
    r"(\d\.\d+\s*x|伴奏|ktv|karaoke|卡拉ok|翻唱|翻自|cover|翻奏|纯音乐|钢琴|吉他|尤克里里|"
    r"古筝|二胡|陶笛|葫芦丝|萨克斯|口琴|琴谱|曲谱|弹唱|指弹|教学|教程|光遇|"
    r"dj|慢摇|喊麦|咚鼓|混音|remix|串烧|铃声|片段|试听|清唱|消音|和声|八音盒|音乐盒|"
    r"变速|加速|降调|升调|变调|变声|童声|男声版|女声版|demo|instrumental|acoustic|"
    r"unplugged|reaction|切片|改编|双声道|电音|合集|循环|歌单|谱|bass|贝斯|架子鼓|和弦)", re.I)
SOFT_VARIANT_RE = re.compile(
    r"(live|现场|演唱会|巡回|好声音|蒙面|综艺|舞台|纯享|摇滚|粤语|国语|日语|英文版)", re.I)
BRACKET_RE = re.compile(r"[\(（\[【〔].*?[\)）\]】〕]")


def score_title(text, ref_name, ref_artist, ref_dur, dur=0):
    """给一条候选标题打分：同名、去变体、歌手、时长四项加权。"""
    raw = text or ""
    nt, nname = norm(raw), norm(ref_name)
    s = 0.0
    if nt and nt == nname:
        s += 40
    elif nt and nname and nname in nt:
        s += 34
    elif nt and nname and nt in nname:
        s += 22
    else:
        s -= 34
    if BRACKET_RE.search(raw):
        s -= 12
    if HARD_VARIANT_RE.search(raw):
        s -= 60
    elif SOFT_VARIANT_RE.search(raw):
        s -= 22
    na = norm((ref_artist or "").split("/")[0])
    if na and na in nt:
        s += 24
    if ref_dur and dur:
        d = abs(dur - ref_dur)
        tol = max(15, ref_dur * 0.09)
        if d <= 2:
            s += 20
        elif d <= 6:
            s += 14
        elif d <= tol:
            s += 6
        else:
            s -= 18
    if dur and dur < 75:
        s -= 45
    return s


def score_candidate(name, artist, dur, title, ref_artist, ref_dur):
    return score_title("%s %s" % (name or "", artist or ""), title, ref_artist, ref_dur, dur)


def probe_size(url, referer="", timeout=8):
    h = {"User-Agent": UA_DESK, "Range": "bytes=0-1"}
    if referer:
        h["Referer"] = referer
    r = http_get(url, h, timeout=timeout)
    m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range") or "")
    if m:
        return int(m.group(1))
    try:
        return int(r.headers.get("Content-Length") or 0)
    except Exception:
        return 0


def looks_full(total, expect_dur):
    if total <= 0:
        return True
    if total < 420_000:
        return False
    if expect_dur:
        return total >= expect_dur * 8800 * 0.55
    return True


# --------------------------------------------------------------------------- #
# 缓存
# --------------------------------------------------------------------------- #
_cache = {}
_cache_lock = threading.Lock()
_refreshing = set()                      # 正在后台刷新的 key（配合 stale-while-revalidate）
_flight = [threading.Lock() for _ in range(64)]   # 同一 key 并发只算一次，锁池固定 64 把不膨胀


def _cache_empty(val):
    if not val:
        return True
    if isinstance(val, dict) and "items" in val and not val.get("items"):
        return True
    return False


def _cached(key, ttl, fn, stale=0):
    """带 single-flight 与 stale-while-revalidate 的缓存。

    stale>0：过期但还在 stale 窗口内的旧值先返回，同时后台刷新一次（key 去重）；
    空结果只缓存很短时间，避免上游抽风把「空」钉死在缓存里。
    """
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit:
            age = now - hit[0]
            if age < hit[2]:
                return hit[1]
            if stale and hit[1] is not None and age < hit[2] + stale:
                if key not in _refreshing:
                    _refreshing.add(key)

                    def refresh():
                        try:
                            val = fn()
                            eff = ttl if not _cache_empty(val) else min(20, ttl)
                            with _cache_lock:
                                _cache[key] = (time.time(), val, eff)
                        except Exception:
                            pass
                        finally:
                            with _cache_lock:
                                _refreshing.discard(key)

                    threading.Thread(target=refresh, daemon=True).start()
                return hit[1]

    with _flight[hash(key) % len(_flight)]:
        with _cache_lock:
            hit = _cache.get(key)
            if hit and time.time() - hit[0] < hit[2]:
                return hit[1]
        val = fn()
        eff = ttl if not _cache_empty(val) else min(20, ttl)
        with _cache_lock:
            _cache[key] = (time.time(), val, eff)
            if len(_cache) > 800:
                for k in list(_cache)[:200]:
                    _cache.pop(k, None)
        return val


# --------------------------------------------------------------------------- #
# LRC 解析：合并原文 + 翻译，输出 [{t, s, tr?}]
# --------------------------------------------------------------------------- #
_LRC_TAG = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def _lrc_map(src):
    out, order = {}, []
    for line in (src or "").splitlines():
        line = line.strip()
        if not line:
            continue
        tags = _LRC_TAG.findall(line)
        if not tags:
            continue
        body = _LRC_TAG.sub("", line).strip()
        for mm, ss, frac in tags:
            t = int(mm) * 60 + int(ss)
            if frac:
                t += int(frac) / (10 ** len(frac))
            t = round(t, 2)
            if t not in out:
                order.append(t)
            if body:
                out[t] = body
    return out, order


def parse_lrc(lrc, trans="", tol=0.6):
    base, order = _lrc_map(lrc)
    tr, _ = _lrc_map(trans)
    tr_keys = sorted(tr) if tr else []
    lines = []
    for t in sorted(order):
        s = base.get(t)
        if not s:
            continue
        item = {"t": t, "s": s}
        if tr_keys:
            if t in tr:
                item["tr"] = tr[t]
            else:
                near = min(tr_keys, key=lambda k: abs(k - t))
                if abs(near - t) <= tol and tr[near]:
                    item["tr"] = tr[near]
        lines.append(item)
    return lines


# --------------------------------------------------------------------------- #
# QQ 音乐（曲库 / 榜单 / 歌词 / 登录态音源）
# --------------------------------------------------------------------------- #
class QQ:
    SEARCH = ("https://c.y.qq.com/soso/fcgi-bin/client_search_cp?"
              "p={page}&n={n}&w={kw}&format=json&new_json=1&cr=1&t=0&aggr=1&lossless=0")
    LYRIC = ("https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
             "?songmid={mid}&format=json&nobase64=1&g_tk=5381")
    TOPLIST = ("https://c.y.qq.com/v8/fcg-bin/fcg_v8_toplist_cp.fcg"
               "?topid={topid}&format=json&page=detail&type=top&song_begin=0&song_num={n}"
               "&g_tk=5381&tpl=3&inCharset=utf8&outCharset=utf-8")
    MUSICU = "https://u.y.qq.com/cgi-bin/musicu.fcg"
    REF = {"Referer": "https://y.qq.com/", "Origin": "https://y.qq.com"}

    QMAP = {"m4a": ("C400", ".m4a"), "128": ("M500", ".mp3"),
            "320": ("M800", ".mp3"), "flac": ("F000", ".flac")}

    DOWN_TTL = 600                  # 搜索接口失败后的熔断时长（秒）
    _dead_until = 0.0               # 0 表示健康；>0 表示在此时间戳前直接跳过 QQ 搜索
    _probe = threading.Lock()

    @staticmethod
    def available():
        return QQ._dead_until == 0.0 or time.time() >= QQ._dead_until

    @staticmethod
    def photo(albummid, size=300):
        if not albummid:
            return ""
        return "https://y.qq.com/music/photo_new/T002R%dx%dM000%s.jpg" % (size, size, albummid)

    @staticmethod
    def _map(lst):
        out = []
        for s in lst:
            album = (s.get("album") or {})
            pay = s.get("pay") or {}
            out.append({
                "mid": s.get("mid") or s.get("songmid"),
                "name": s.get("name") or s.get("title"),
                "artist": " / ".join(x.get("name", "") for x in (s.get("singer") or [])),
                "album": album.get("name") or "",
                "dur": parse_dur(s.get("interval")),
                "cover": QQ.photo(album.get("mid")),
                "vip": 1 if (pay.get("pay_play") or pay.get("payplay") or 0) else 0,
            })
        return out

    @staticmethod
    def _query(kw, page=1, n=20, timeout=3.5):
        url = QQ.SEARCH.format(page=page, n=n, kw=urllib.parse.quote(kw))
        r = http_get(url, QQ.REF, timeout=timeout)
        if r.status != 200:
            return []
        try:
            return QQ._map(r.json()["data"]["song"]["list"])
        except Exception:
            return []

    @staticmethod
    def _query_musicu(kw, n=20, timeout=3.5):
        payload = {"comm": {"ct": "19", "cv": "1859", "uin": "0"},
                   "req": {"module": "music.search.SearchCgiService",
                           "method": "DoSearchForQQMusicDesktop",
                           "param": {"num_per_page": str(n), "page_num": "1",
                                     "query": kw, "search_type": 0}}}
        hdr = dict(QQ.REF)
        hdr["Content-Type"] = "application/json"
        r = http_get(QQ.MUSICU, hdr, timeout=timeout,
                     data=json.dumps(payload).encode(), method="POST")
        try:
            return QQ._map(r.json()["req"]["data"]["body"]["song"]["list"])
        except Exception:
            return []

    SUGGEST = ("https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg?key={kw}&format=json"
               "&inCharset=utf-8&outCharset=utf-8&g_tk=5381")

    @staticmethod
    def suggest(kw):
        out = {"songs": [], "singers": [], "albums": []}
        if not kw:
            return out
        r = http_get(QQ.SUGGEST.format(kw=urllib.parse.quote(kw)), QQ.REF, timeout=6)
        if r.status != 200:
            return out
        try:
            d = r.json().get("data") or {}
        except Exception:
            return out
        for it in ((d.get("song") or {}).get("itemlist") or [])[:8]:
            out["songs"].append({"mid": it.get("mid"), "name": it.get("name"),
                                 "artist": it.get("singer") or ""})
        for it in ((d.get("singer") or {}).get("itemlist") or [])[:4]:
            out["singers"].append({"name": it.get("name") or ""})
        for it in ((d.get("album") or {}).get("itemlist") or [])[:3]:
            out["albums"].append({"name": it.get("name") or ""})
        return out

    @staticmethod
    def search(kw, page=1, n=20):
        """QQ 搜索带熔断：接口抽风（返回空/超时）后 10 分钟内直接跳过，由咪咕/酷我兜底。"""
        now = time.time()
        if QQ._dead_until > 0:
            if now < QQ._dead_until:
                return []
            # 熔断到期后的试探只放一个线程进去，避免并发请求一起卡在坏接口上
            if not QQ._probe.acquire(blocking=False):
                return []
            try:
                if time.time() < QQ._dead_until:
                    return []
                return QQ._search_once(kw, page, n)
            finally:
                QQ._probe.release()
        return QQ._search_once(kw, page, n)

    @staticmethod
    def _search_once(kw, page=1, n=20):
        out = QQ._query(kw, page, n)
        if out:
            QQ._dead_until = 0.0
            return out
        head = (kw or "").strip().split(" ")[0]
        if head and head != kw.strip():
            out = QQ._query(head, page, n)
            if out:
                QQ._dead_until = 0.0
                return out
        out = QQ._query_musicu(kw, n)
        QQ._dead_until = 0.0 if out else time.time() + QQ.DOWN_TTL
        return out

    @staticmethod
    def lyric(mid):
        if not mid:
            return {"lrc": "", "trans": ""}
        for _ in range(3):
            r = http_get(QQ.LYRIC.format(mid=mid), QQ.REF, timeout=10)
            if r.status != 200:
                time.sleep(0.4)
                continue
            try:
                j = r.json()
            except Exception:
                j = {}
            lrc = urllib.parse.unquote(j.get("lyric") or "")
            trans = urllib.parse.unquote(j.get("trans") or "")
            if lrc:
                return {"lrc": lrc, "trans": trans}
            time.sleep(0.3)
        return {"lrc": "", "trans": ""}

    @staticmethod
    def pubtime(mid):
        """发行日期（榜单按更新时间排序用）"""
        payload = {"comm": {"ct": 24, "cv": 0},
                   "s": {"module": "music.pf_song_detail_svr", "method": "get_song_detail_yqq",
                         "param": {"song_mid": mid}}}
        r = http_get("%s?format=json&data=%s" % (
            QQ.MUSICU, urllib.parse.quote(json.dumps(payload, separators=(",", ":")))),
            QQ.REF, timeout=8)
        try:
            return (r.json()["s"]["data"]["track_info"].get("time_public") or "")[:10]
        except Exception:
            return ""

    @staticmethod
    def song_url(mid, quality="320", cookie=""):
        pre, ext = QQ.QMAP.get(quality, QQ.QMAP["320"])
        m = re.search(r"(?:^|;\s*)uin=(\d+)", cookie or "")
        uin = m.group(1) if m else ""
        if not uin:
            return None
        m2 = re.search(r"qqmusic_key=([^;]+)", cookie or "")
        authst = m2.group(1) if m2 else ""
        guid = str(int(time.time() * 1000) % 10000000)
        payload = {
            "req_0": {"module": "vkey.GetVkeyServer", "method": "CgiGetVkey",
                      "param": {"guid": guid, "songmid": [mid], "songtype": [0],
                                "uin": uin, "loginflag": 1, "platform": "20",
                                "filename": ["%s%s%s" % (pre, mid, ext)]}},
            "comm": {"uin": int(uin), "format": "json", "ct": 19, "cv": 0, "authst": authst},
        }
        url = "%s?format=json&data=%s" % (QQ.MUSICU, urllib.parse.quote(json.dumps(payload)))
        r = http_get(url, dict(QQ.REF, Cookie=cookie), timeout=10)
        try:
            d = r.json()["req_0"]["data"]
            purl = (d.get("midurlinfo") or [{}])[0].get("purl") or ""
            if not purl:
                return None
            domain = next((i for i in d.get("sip") or [] if not i.startswith("http://ws")),
                          (d.get("sip") or [""])[0])
            return domain + purl
        except Exception:
            return None


# --------------------------------------------------------------------------- #
# 歌词：QQ → 网易云 → 咪咕 → LRCLIB → 酷狗，多源兜底
# --------------------------------------------------------------------------- #
class Lyrics:
    """多源歌词。谁有带时间轴的 LRC 就用谁，顺便带上翻译。"""
    UA_MOBILE = {"User-Agent": "okhttp/3.4.1"}
    UA_LRC = {"User-Agent": "FreeMusic/1.4 (local music player)"}

    @staticmethod
    def _qq(mid):
        d = QQ.lyric(mid)
        if not d.get("lrc"):
            return None
        return {"lrc": d["lrc"], "trans": d.get("trans") or "", "source": "qq"}

    @staticmethod
    def _netease(title, artist, dur):
        kw = urllib.parse.quote("%s %s" % (title, artist))
        r = http_get("https://music.163.com/api/search/get/web",
                     {"Referer": "https://music.163.com/",
                      "Content-Type": "application/x-www-form-urlencoded"},
                     timeout=8, data=("s=%s&type=1&limit=8&offset=0" % kw).encode(), method="POST")
        if r.status != 200:
            return None
        try:
            songs = (r.json().get("result") or {}).get("songs") or []
        except Exception:
            return None
        best, best_s = None, -999
        for s in songs:
            arts = " ".join((a.get("name") or "") for a in (s.get("artists") or []))
            sc = score_title("%s %s" % (s.get("name") or "", arts), title, artist, dur,
                             int(s.get("duration") or 0) // 1000)
            if sc > best_s:
                best, best_s = s, sc
        if not best or best_s < 20:
            return None
        l = http_get("https://music.163.com/api/song/lyric?id=%s&lv=-1&kv=-1&tv=-1" % best.get("id"),
                     {"Referer": "https://music.163.com/"}, timeout=8)
        if l.status != 200:
            return None
        try:
            j = l.json()
        except Exception:
            return None
        lrc = (j.get("lrc") or {}).get("lyric") or ""
        if not lrc:
            return None
        return {"lrc": lrc, "trans": (j.get("tlyric") or {}).get("lyric") or "", "source": "netease"}

    @staticmethod
    def _migu(title, artist, dur):
        sw = urllib.parse.quote('{"song":1}')
        u = ("https://pd.musicapp.migu.cn/MIGUM2.0/v1.0/content/search_all.do"
             "?ua=Android_migu&version=5.0.1&text=%s&pageNo=1&pageSize=6&searchSwitch=%s"
             % (urllib.parse.quote("%s %s" % (title, artist)), sw))
        r = http_get(u, dict(Lyrics.UA_MOBILE, channel="0146951"), timeout=8)
        if r.status != 200:
            return None
        try:
            items = (r.json().get("songResultData") or {}).get("result") or []
        except Exception:
            return None
        best, best_s = None, -999
        for it in items:
            singers = " ".join((s.get("name") or "") for s in (it.get("singers") or []))
            sc = score_title("%s %s" % (it.get("name") or "", singers), title, artist, dur, 0)
            if sc > best_s:
                best, best_s = it, sc
        if not best or best_s < 20:
            return None
        lurl = (best.get("lyricUrl") or "").replace("http://", "https://")
        if not lurl:
            return None
        t = http_get(lurl, Lyrics.UA_MOBILE, timeout=8)
        txt = t.text()
        if "[" not in txt:
            return None
        return {"lrc": txt, "trans": "", "source": "migu"}

    @staticmethod
    def _lrclib(title, artist, dur):
        q = urllib.parse.urlencode({"track_name": title, "artist_name": artist})
        r = http_get("https://lrclib.net/api/search?" + q, Lyrics.UA_LRC, timeout=8)
        if r.status != 200:
            return None
        try:
            arr = r.json()
        except Exception:
            return None
        best, best_s = None, -999
        for it in arr or []:
            syn = (it.get("syncedLyrics") or "").strip()
            if not syn:
                continue
            sc = score_title("%s %s" % (it.get("trackName") or "", it.get("artistName") or ""),
                             title, artist, dur, int(it.get("duration") or 0))
            if sc > best_s:
                best, best_s = dict(it, _syn=syn), sc
        if not best or best_s < 18:
            return None
        return {"lrc": best["_syn"], "trans": "", "source": "lrclib"}

    @staticmethod
    def _kugou(title, artist, dur):
        kw = urllib.parse.quote("%s %s" % (title, artist))
        r = http_get("http://mobilecdn.kugou.com/api/v3/search/song"
                     "?format=json&keyword=%s&page=1&pagesize=6&showtype=1" % kw,
                     {"Referer": "https://www.kugou.com/"}, timeout=8)
        if r.status != 200:
            return None
        try:
            infos = ((r.json().get("data") or {}).get("info") or [])
        except Exception:
            return None
        best, best_s = None, -999
        for it in infos:
            sc = score_title("%s %s" % (it.get("songname") or "", it.get("singername") or ""),
                             title, artist, dur, int(it.get("duration") or 0))
            if sc > best_s:
                best, best_s = it, sc
        if not best or best_s < 20:
            return None
        k2 = http_get("https://krcs.kugou.com/search?ver=1&man=yes&client=mobi&keyword=%s&duration=%s&hash=%s"
                      % (urllib.parse.quote(best.get("songname") or title),
                         int(best.get("duration") or 0), best.get("hash") or ""),
                      {"Referer": "https://www.kugou.com/"}, timeout=8)
        if k2.status != 200:
            return None
        try:
            cands = k2.json().get("candidates") or []
        except Exception:
            return None
        if not cands:
            return None
        c = cands[0]
        d = http_get("https://lyrics.kugou.com/download?ver=1&client=pc&id=%s&accesskey=%s&fmt=lrc&charset=utf8"
                     % (c.get("id"), c.get("accesskey")), {"Referer": "https://www.kugou.com/"}, timeout=8)
        if d.status != 200:
            return None
        try:
            b64 = d.json().get("content") or ""
        except Exception:
            return None
        if not b64:
            return None
        txt = base64.b64decode(b64).decode("utf-8", "replace")
        return {"lrc": txt, "trans": "", "source": "kugou"}

    @staticmethod
    def find(song):
        title = (song.get("name") or "").strip()
        artist = re.split(r"[、/,&]|\sfeat|\sft\.", song.get("artist") or "")[0].strip()
        dur = int(song.get("dur") or 0)
        mid = (song.get("mid") or "").strip()
        key = "ly2|%s|%s|%s|%s" % (mid, title, artist, dur)

        def build():
            order = []
            if mid:
                order.append(("qq", lambda: Lyrics._qq(mid)))
            order += [("netease", lambda: Lyrics._netease(title, artist, dur)),
                      ("migu", lambda: Lyrics._migu(title, artist, dur)),
                      ("lrclib", lambda: Lyrics._lrclib(title, artist, dur)),
                      ("kugou", lambda: Lyrics._kugou(title, artist, dur))]
            for name, fn in order:
                try:
                    got = fn()
                except Exception:
                    got = None
                if not got:
                    continue
                lines = parse_lrc(got.get("lrc") or "", got.get("trans") or "")
                if lines:
                    if not any(x.get("tr") for x in lines) and (got.get("source") or name) != "netease":
                        try:                      # 有词没翻译时，借网易云的翻译按时间轴合上
                            extra = Lyrics._netease(title, artist, dur)
                        except Exception:
                            extra = None
                        if extra and extra.get("trans"):
                            merged = parse_lrc(got.get("lrc") or "", extra["trans"], tol=1.2)
                            if any(x.get("tr") for x in merged):
                                lines = merged
                    return {"ok": True, "lines": lines, "raw": (got.get("lrc") or "")[:6000],
                            "source": got.get("source") or name}
            return {"ok": False, "lines": [], "raw": "", "source": ""}

        return _cached(key, 6 * 3600, build)


# --------------------------------------------------------------------------- #
# 榜单
# --------------------------------------------------------------------------- #
class Chart:
    """QQ 音乐官方榜单：26=热歌榜，27=新歌榜"""
    INFO = {
        "hot": {"topid": 26, "name": "热歌榜", "sub": "QQ音乐站内播放热度前 100"},
        "new": {"topid": 27, "name": "新歌榜", "sub": "最新发行的热门单曲"},
        "rising": {"topid": 62, "name": "飙升榜", "sub": "近期播放增速最快的歌"},
        "pop": {"topid": 4, "name": "流行指数", "sub": "站内流行度实时榜"},
        "mainland": {"topid": 5, "name": "内地榜", "sub": "内地歌手热歌"},
        "film": {"topid": 29, "name": "影视金曲", "sub": "影视剧原声"},
        "net": {"topid": 28, "name": "网络歌曲", "sub": "网络热门单曲"},
        "rap": {"topid": 58, "name": "说唱榜", "sub": "说唱热门"},
        "edm": {"topid": 57, "name": "电音榜", "sub": "电子音乐热门"},
    }

    @staticmethod
    def fetch(kind="hot", limit=60):
        meta = Chart.INFO.get(kind) or Chart.INFO["hot"]
        limit = max(1, min(int(limit or 60), 100))

        def load():
            r = http_get(QQ.TOPLIST.format(topid=meta["topid"], n=100), QQ.REF, timeout=12)
            if r.status != 200:
                return None
            try:
                d = r.json()
            except Exception:
                return None
            items = []
            for i, row in enumerate(d.get("songlist") or []):
                s = row.get("data") or {}
                albummid = s.get("albummid")
                items.append({
                    "rank": i + 1,
                    "mid": s.get("songmid"),
                    "name": s.get("songname"),
                    "artist": " / ".join(x.get("name", "") for x in (s.get("singer") or [])),
                    "album": s.get("albumname") or "",
                    "albummid": albummid,
                    "dur": parse_dur(s.get("interval")),
                    "cover": QQ.photo(albummid),
                    "vip": 1 if ((s.get("pay") or {}).get("payplay") or 0) else 0,
                })
            return {
                "kind": kind,
                "name": (d.get("topinfo") or {}).get("ListName") or meta["name"],
                "desc": meta["sub"],
                "update_time": d.get("update_time") or "",
                "items": items,
            }

        data = _cached("chart|%s" % kind, 600, load, stale=3600)
        if not data:
            return {"kind": kind, "name": meta["name"], "desc": meta["sub"],
                    "update_time": "", "items": []}

        items = [dict(x) for x in data["items"][:limit]]
        # 热度按整张榜（100 首）换算，只取前 N 首时不会把刻度压缩
        total = len(data["items"])
        for it in items:
            it["heat"] = round(100 - 78.0 * (it["rank"] - 1) / max(1, total - 1), 1)
        return {"kind": kind, "name": data["name"], "desc": data["desc"],
                "update_time": data["update_time"], "items": items}


_pub_lock = threading.Lock()
_pub_cache = None


def _load_pub():
    global _pub_cache
    with _pub_lock:
        if _pub_cache is None:
            try:
                with open(os.path.join(DATA, "pubtime.json"), "r", encoding="utf-8") as f:
                    _pub_cache = json.load(f) or {}
            except Exception:
                _pub_cache = {}
        return _pub_cache


def _save_pub():
    with _pub_lock:
        try:
            fp = os.path.join(DATA, "pubtime.json")
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(_pub_cache or {}, f, ensure_ascii=False)
            os.replace(tmp, fp)
        except Exception:
            pass


def fill_pubtime(items):
    """并行补齐发行日期（磁盘缓存 12h 有效期内直接命中）"""
    cache = _load_pub()
    need = [it for it in items if it.get("mid") and it["mid"] not in cache]
    if need:
        lock = threading.Lock()
        pending = list(need)

        def worker():
            while True:
                with lock:
                    if not pending:
                        return
                    it = pending.pop()
                try:
                    cache[it["mid"]] = QQ.pubtime(it["mid"]) or ""
                except Exception:
                    cache[it["mid"]] = ""

        ths = [threading.Thread(target=worker, daemon=True) for _ in range(min(8, len(need)))]
        for t in ths:
            t.start()
        deadline = time.time() + 14
        for t in ths:
            t.join(max(0.0, deadline - time.time()))
        _save_pub()
    for it in items:
        it["pubtime"] = cache.get(it.get("mid") or "", "")
    return items


# --------------------------------------------------------------------------- #
# 酷我 / 咪咕 / B 站（音源）
# --------------------------------------------------------------------------- #

class Discover:
    """QQ 音乐歌单广场：分类歌单 + 歌单详情（含实时关键词歌单）"""

    TAGS = [
        {"key": "cat:136", "name": "经典老歌", "sub": "越听越有味"},
        {"key": "cat:16", "name": "校园音乐", "sub": "回到那个夏天"},
        {"key": "cat:6", "name": "流行热歌", "sub": "大家都在听"},
        {"key": "kw:抖音热歌", "name": "抖音热歌", "sub": "短视频同款"},
        {"key": "cat:166", "name": "粤语经典", "sub": "港乐黄金年代"},
        {"key": "cat:133", "name": "影视原声", "sub": "剧里那一首"},
        {"key": "cat:194", "name": "古风国风", "sub": "衣袂翻飞"},
        {"key": "cat:28", "name": "民谣", "sub": "抱着吉他"},
        {"key": "cat:153", "name": "说唱", "sub": "flow 起来"},
        {"key": "cat:78", "name": "睡前", "sub": "哄你入睡"},
        {"key": "cat:101", "name": "学习专注", "sub": "戴上耳机"},
        {"key": "cat:99", "name": "运动", "sub": "跑起来"},
        {"key": "kids:all", "name": "少儿歌曲", "sub": "给小朋友"},
    ]

    KIDS = [
        ("儿歌", "儿歌精选", "久唱不衰"),
        ("经典童谣", "经典童谣", "妈妈小时候的"),
        ("宝宝巴士", "宝宝巴士", "0-3 岁"),
        ("英文儿歌", "英文儿歌", "磨耳朵"),
        ("摇篮曲", "摇篮曲", "哄睡"),
        ("儿歌串烧", "儿歌串烧", "一首接一首"),
    ]

    SQUARE = ("https://c.y.qq.com/splcloud/fcgi-bin/fcg_get_diss_by_tag.fcg?"
              "categoryId={cid}&sortId=5&sin=0&ein={n}&format=json&g_tk=5381"
              "&inCharset=utf8&outCharset=utf-8")

    @staticmethod
    def _raw_json(url, data=None, timeout=12):
        hdr = dict(QQ.REF)
        if data is not None:
            hdr["Content-Type"] = "application/json"
        r = http_get(url, hdr, timeout=timeout, data=data, method="POST" if data is not None else None)
        if r.status != 200:
            return None
        body = r.body if isinstance(r.body, bytes) else r.body.encode("utf-8", "ignore")
        for enc in ("utf-8", "gbk"):
            try:
                return json.loads(body.decode(enc))
            except Exception:
                continue
        return None

    @staticmethod
    def _map_songs(lst):
        out = []
        for s in lst or []:
            alb = s.get("album") or {}
            pay = s.get("pay") or {}
            mid = s.get("mid") or s.get("songmid")
            if not mid:
                continue
            out.append({
                "mid": mid,
                "name": s.get("name") or s.get("title") or "",
                "artist": " / ".join(x.get("name", "") for x in (s.get("singer") or [])),
                "album": alb.get("name") or "",
                "dur": parse_dur(s.get("interval")),
                "cover": QQ.photo(alb.get("mid") or ""),
                "vip": 1 if (pay.get("pay_play") or pay.get("payplay") or 0) else 0,
            })
        return out

    @staticmethod
    def tags():
        return Discover.TAGS

    @staticmethod
    def square(key, n=12):
        key = key or "cat:136"
        kind, _, val = key.partition(":")
        if not val:
            kind, val = "cat", key

        def load():
            if kind == "kids":
                out = []
                for q, nm, sub in Discover.KIDS:
                    try:
                        items = search_all(q, 30).get("items") or []
                    except Exception:
                        items = []
                    out.append({
                        "id": "kw:" + q,
                        "name": nm,
                        "sub": sub,
                        "cover": (items[0].get("cover") if items else ""),
                        "count": len(items),
                        "listen": 0,
                        "virtual": 1,
                    })
                return out
            if kind == "kw":
                songs = QQ.search(val, 1, 30)
                if not songs:
                    return []
                return [{"id": "kw:" + val, "name": val,
                         "sub": "按关键词实时聚合，每次打开会更新",
                         "cover": songs[0].get("cover", ""),
                         "count": len(songs), "listen": 0, "virtual": 1}]
            d = Discover._raw_json(Discover.SQUARE.format(cid=val, n=max(1, min(int(n), 30))))
            lst = ((d or {}).get("data") or {}).get("list") or []
            out = []
            for it in lst:
                out.append({
                    "id": str(it.get("dissid") or ""),
                    "name": it.get("dissname") or "",
                    "sub": ((it.get("creator") or {}).get("name") or ""),
                    "cover": it.get("imgurl") or "",
                    "count": it.get("song_count") or 0,
                    "listen": it.get("listennum") or 0,
                    "virtual": 0,
                })
            return [x for x in out if x["id"]]

        return _cached("dslist|%s|%s" % (key, n), 900, load)

    @staticmethod
    def detail(pid):
        pid = pid or ""
        if not pid:
            return None

        def load():
            if pid.startswith("kw:"):
                q = pid[3:]
                songs = search_all(q, 40).get("items") or []
                if not songs:
                    songs = QQ.search(q, 1, 40)
                return {"id": pid, "name": q, "cover": (songs[0]["cover"] if songs else ""),
                        "desc": "按关键词实时聚合，每次打开都会更新",
                        "virtual": 1, "songs": songs}
            payload = {"comm": {"ct": 6, "cv": 80600, "uin": "0"},
                       "req_0": {"module": "music.srfDissInfo.aiDissInfo",
                                 "method": "uniform_get_Dissinfo",
                                 "param": {"disstid": int(pid) if pid.isdigit() else pid,
                                           "enc_host_uin": "", "tag": 1, "userinfo": 1,
                                           "song_begin": 0, "song_num": 1000, "onlysonglist": 0}}}
            d = Discover._raw_json(QQ.MUSICU, json.dumps(payload).encode())
            data = ((d or {}).get("req_0") or {}).get("data") or {}
            info = data.get("dirinfo") or {}
            songs = Discover._map_songs(data.get("songlist"))
            if not songs:
                return None
            cover = ""
            for s in songs:
                if s.get("cover"):
                    cover = s["cover"]
                    break
            return {"id": pid, "name": info.get("title") or "歌单",
                    "desc": (info.get("desc") or "").strip()[:200],
                    "cover": cover, "virtual": 0, "songs": songs}

        return _cached("dsdetail|" + pid, 1800, load)


class Kuwo:
    SEARCH = ("http://search.kuwo.cn/r.s?client=kt&all={kw}&pn=0&rn=40&uid=794762570"
              "&ver=kwplayer_ar_9.2.2.1&vipver=1&show_copyright_off=1&newver=1&ft=music"
              "&cluster=0&strategy=2012&encoding=utf8&rformat=json&vermerge=1&mobi=1")
    ANTI = ("http://antiserver.kuwo.cn/anti.s?type=convert_url&format=mp3&response=url"
            "&br={br}&rid=MUSIC_{rid}")
    REF = {"Referer": "http://www.kuwo.cn/", "User-Agent": UA_DESK}

    @staticmethod
    def _clean(s):
        s = str(s or "")
        s = re.sub(r"</?em[^>]*>", "", s)
        s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
        return re.sub(r"\s+", " ", s).strip()

    @staticmethod
    def search(kw):
        r = http_get(Kuwo.SEARCH.format(kw=urllib.parse.quote(kw)), Kuwo.REF, timeout=10)
        if r.status != 200:
            return []
        txt = r.text().replace("\\u0026", "&")
        try:
            data = json.loads(txt.replace("'", '"'))
        except Exception:
            try:
                data = json.loads(re.sub(r"'(?=[^']*?:)", '"', txt))
            except Exception:
                return []
        out = []
        for it in data.get("abslist") or []:
            out.append({
                "rid": (it.get("MUSICRID") or "").replace("MUSIC_", ""),
                "name": Kuwo._clean(it.get("SONGNAME")),
                "artist": Kuwo._clean(it.get("ARTIST")),
                "dur": parse_dur(it.get("DURATION")),
            })
        return out

    @staticmethod
    def cands(title, artist, dur, n=3):
        items = Kuwo.search(("%s %s" % (title, artist)).strip())
        if not items:
            return []
        scored = []
        for it in items:
            sc = score_candidate(it["name"], it["artist"], it["dur"], title, artist, dur)
            if sc >= 20:
                scored.append((sc, it))
        scored.sort(key=lambda x: x[0], reverse=True)
        out = []
        for sc, it in scored[:n]:
            it = dict(it)
            it["_score"] = sc
            out.append(it)
        return out

    @staticmethod
    def best(title, artist, dur):
        got = Kuwo.cands(title, artist, dur, 1)
        return got[0] if got else None

    @staticmethod
    def play(rid, expect_dur=0, high=True):
        order = ("320kmp3", "192kmp3", "128kmp3") if high else ("128kmp3", "192kmp3", "320kmp3")
        for br in order:
            r = http_get(Kuwo.ANTI.format(br=br, rid=rid), Kuwo.REF, timeout=6)
            u = r.text().strip()
            if not (u.startswith("http") and ("kuwo" in u or "kwcdn" in u)):
                continue
            total = probe_size(u, "http://www.kuwo.cn/", timeout=6)
            if looks_full(total, expect_dur):
                return {"url": u, "quality": br.replace("kmp3", "k")}
            if total and total < 260000:
                break      # 181521B 那种试听片段与码率无关，换档位也没用
        return None


class Migu:
    SEARCH = ("https://pd.musicapp.migu.cn/MIGUM2.0/v1.0/content/search_all.do?ua=Android_migu"
              "&version=5.0.1&text={kw}&pageNo=1&pageSize=20&searchSwitch=%7B%22song%22%3A1%7D")
    LISTEN = ("https://app.pd.nf.migu.cn/MIGUM2.0/v1.0/content/sub/listenSong.do?"
              "toneFlag={tone}&netType=01&userId=15548614588710179085069&ua=Android_migu"
              "&version=5.1&copyrightId=0&contentId={cid}&resourceType=2&channel=0")
    H = {"User-Agent": "okhttp/3.4.1", "channel": "0146951"}

    @staticmethod
    def _cover(it):
        for k in ("imgItems", "albumImgs", "img3", "img1", "albumImg"):
            v = (it or {}).get(k)
            if isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("img"):
                return v[0]["img"]
            if isinstance(v, str) and v.startswith("http"):
                return v
        return ""

    @staticmethod
    def search(kw):
        r = http_get(Migu.SEARCH.format(kw=urllib.parse.quote(kw)), Migu.H, timeout=10)
        if r.status != 200:
            return []
        try:
            res = (r.json().get("songResultData") or {}).get("result") or []
        except Exception:
            return []
        out = []
        for it in res:
            artists = it.get("singers") or it.get("singerList") or []
            # 搜索接口不给时长（码率文件大小反推误差太大，宁可不猜）
            dur = parse_dur(it.get("duration") or it.get("length") or it.get("playTime") or 0)
            albs = it.get("albums") or []
            album = ""
            if isinstance(albs, list) and albs and isinstance(albs[0], dict):
                album = albs[0].get("name") or ""
            out.append({
                "cid": it.get("contentId"),
                "name": it.get("name"),
                "artist": " / ".join(a.get("name", "") for a in artists if isinstance(a, dict)),
                "album": album,
                "dur": dur,
                "cover": Migu._cover(it),
            })
        return out

    @staticmethod
    def cands(title, artist, dur, n=3):
        items = Migu.search(("%s %s" % (title, artist)).strip())
        if not items:
            return []
        scored = []
        for it in items:
            sc = score_candidate(it["name"], it["artist"], it["dur"], title, artist, dur)
            if sc >= 20:
                scored.append((sc, it))
        scored.sort(key=lambda x: x[0], reverse=True)
        out = []
        for sc, it in scored[:n]:
            it = dict(it)
            it["_score"] = sc
            out.append(it)
        return out

    @staticmethod
    def best(title, artist, dur):
        got = Migu.cands(title, artist, dur, 1)
        return got[0] if got else None

    @staticmethod
    def play(cid, high=True):
        order = (("HQ", "320k"), ("PQ", "128k"), ("LQ", "64k")) if high \
            else (("PQ", "128k"), ("LQ", "64k"), ("HQ", "320k"))
        for tone, q in order:
            r = http_get(Migu.LISTEN.format(tone=tone, cid=cid), Migu.H, timeout=8)
            u = r.url or ""
            ct = r.headers.get("Content-Type") or ""
            if u.startswith("http") and ("migu" in u or "freetyst" in u) and r.status == 200 \
                    and ("audio" in ct or ".mp3" in u.lower() or ".flac" in u.lower()):
                return {"url": u, "quality": q}
        return None


class Bili:
    _ck = {"buvid3": "", "buvid4": ""}
    _lock = threading.Lock()
    _ts = 0.0
    H = {"Referer": "https://www.bilibili.com/", "User-Agent": UA_DESK,
         "Origin": "https://www.bilibili.com"}

    @classmethod
    def cookie(cls):
        with cls._lock:
            if cls._ck["buvid3"] and time.time() - cls._ts < 3600:
                return cls._ck
            r = http_get("https://api.bilibili.com/x/frontend/finger/spi", Bili.H, timeout=8)
            try:
                d = r.json()["data"]
                cls._ck = {"buvid3": d["b_3"], "buvid4": d["b_4"]}
                cls._ts = time.time()
            except Exception:
                pass
            return cls._ck

    @classmethod
    def search(cls, kw, n=15):
        ckstr = "; ".join("%s=%s" % kv for kv in Bili.cookie().items())
        u = ("https://api.bilibili.com/x/web-interface/search/type?search_type=video&page=1"
             "&page_size=%d&keyword=%s" % (n, urllib.parse.quote(kw)))
        r = http_get(u, dict(Bili.H, Cookie=ckstr), timeout=10)
        try:
            res = (r.json().get("data") or {}).get("result") or []
        except Exception:
            return []
        out = []
        for v in res:
            out.append({
                "bvid": v.get("bvid"),
                "title": re.sub(r"</?em[^>]*>", "", str(v.get("title") or "")),
                "dur": parse_dur(v.get("duration")),
            })
        return out

    @classmethod
    def cands(cls, title, artist, dur, n=3):
        items = cls.search(("%s %s" % (title, artist)).strip())
        if not items:
            return []
        scored = []
        for it in items:
            # 时长先做硬闸门：合集/加长版/片段直接跳过
            if dur and it["dur"] and abs(it["dur"] - dur) > max(25, dur * 0.22):
                continue
            s = score_title(it["title"], title, artist, dur, it["dur"])
            if s >= 18:
                scored.append((s, it))
        scored.sort(key=lambda x: x[0], reverse=True)
        out = []
        for s, it in scored[:n]:
            it = dict(it)
            it["_score"] = s
            out.append(it)
        return out

    def best(cls, title, artist, dur):
        got = cls.cands(title, artist, dur, 1)
        return got[0] if got else None

    @classmethod
    def audio(cls, bvid, high=True):
        ckstr = "; ".join("%s=%s" % kv for kv in Bili.cookie().items())
        r = http_get("https://api.bilibili.com/x/web-interface/view?bvid=" + bvid,
                     dict(Bili.H, Cookie=ckstr), timeout=10)
        try:
            cid = r.json()["data"]["cid"]
        except Exception:
            return None
        u = ("https://api.bilibili.com/x/player/playurl?bvid=%s&cid=%s&fnval=16&fourk=1&qn=80"
             % (bvid, cid))
        r = http_get(u, dict(Bili.H, Cookie=ckstr), timeout=10)
        try:
            audios = (r.json()["data"]["dash"] or {}).get("audio") or []
        except Exception:
            return None
        if not audios:
            return None
        a = (max if high else min)(audios, key=lambda x: x.get("bandwidth") or 0)
        url = a.get("baseUrl") or a.get("base_url")
        if not url:
            return None
        return {"url": url, "quality": "192k" if (a.get("bandwidth") or 0) > 200000 else "128k",
                "referer": "https://www.bilibili.com/video/" + bvid}


# --------------------------------------------------------------------------- #
# 多源解析
# --------------------------------------------------------------------------- #
def resolve(song, cookie="", skip=0, prefer="auto"):
    mid = song.get("mid") or ""
    title = song.get("name") or ""
    artist = song.get("artist") or ""
    dur = int(song.get("dur") or 0)
    skip = max(0, min(int(skip or 0), 2))
    high = prefer != "low"
    key = "rs|%s|%s|%s|%s|%s|%s|%s|%s|%s" % (mid, title, artist, dur, skip, prefer,
                                          song.get("cid") or "", song.get("rid") or "", song.get("bvid") or "")
    cid = str(song.get("cid") or "")
    rid = str(song.get("rid") or "")
    bvid = str(song.get("bvid") or "")

    def worker():
        results = {}

        def run(name, fn):
            try:
                results[name] = fn()
            except Exception:
                results[name] = None

        def qq_src():
            u = QQ.song_url(mid, "320" if high else "128", cookie)
            return {"url": u, "quality": "320k", "referer": "", "_raw": True} if u else None

        def kw_src():
            if rid and not skip:
                p = Kuwo.play(rid, dur, high)
                if p:
                    p["label"] = "%s - %s" % (title, artist)
                    p["_score"] = 60
                    return p
            for b in Kuwo.cands(title, artist, dur, 3 + skip)[skip:]:
                p = Kuwo.play(b["rid"], b.get("dur") or dur, high)
                if not p:
                    continue
                p["label"] = "%s - %s" % (b["name"], b["artist"])
                p["_score"] = b.get("_score", 0)
                return p
            return None

        def mg_src():
            if cid and not skip:
                p = Migu.play(cid, high)
                if p and looks_full(probe_size(p["url"], ""), dur):
                    p["label"] = "%s - %s" % (title, artist)
                    p["_score"] = 60
                    return p
            for b in Migu.cands(title, artist, dur, 3 + skip)[skip:]:
                p = Migu.play(b["cid"], high)
                if not p:
                    continue
                if not looks_full(probe_size(p["url"], ""), dur):
                    continue
                p["label"] = "%s - %s" % (b["name"], b["artist"])
                p["_score"] = b.get("_score", 0) - 2      # 同分时略让位给酷我
                return p
            return None

        def bili_src():
            if bvid and not skip:
                p = Bili.audio(bvid, high)
                if p and looks_full(probe_size(p["url"], p.get("referer") or ""), dur):
                    p["label"] = title
                    p["_score"] = 60
                    return p
            for b in Bili.cands(title, artist, dur, 3 + skip)[skip:]:
                p = Bili.audio(b["bvid"], high)
                if not p:
                    continue
                if not looks_full(probe_size(p["url"], p.get("referer") or ""), dur):
                    continue
                p["label"] = b["title"][:60]
                p["_score"] = b.get("_score", 0)
                return p
            return None

        ths = []
        todo = [("kuwo", kw_src), ("migu", mg_src), ("bili", bili_src)]
        if mid and cookie:
            todo.insert(0, ("qq", qq_src))

        box = queue.Queue()

        def drain(name, fn):
            try:
                box.put((name, fn()))
            except Exception:
                box.put((name, None))

        for name, fn in todo:
            threading.Thread(target=drain, args=(name, fn), daemon=True).start()

        order = {"kuwo": 3, "migu": 2, "bili": 1}
        t0 = time.time()
        done = 0
        best = None
        while True:
            left = 9.0 - (time.time() - t0)
            if left <= 0:
                break
            try:
                name, got = box.get(timeout=min(left, 1.0))
            except queue.Empty:
                # 已经拿到可用结果，就别再等慢源
                if best and (time.time() - t0) >= 4.5:
                    break
                continue
            done += 1
            if not got or not got.get("url"):
                if done >= len(todo):
                    break
                continue
            got["source"] = name
            if name == "qq":
                got.pop("_raw", None)
                got.pop("_score", None)
                got["score"] = 99
                return got
            sc = got.get("_score", 0)
            if best is None or (sc, order.get(name, 0)) > (
                    best.get("_score", 0), order.get(best.get("source"), 0)):
                best = got
            # 高分（>=30）立刻返回；中低分再等一会儿，给更准的源留机会
            if sc >= 30 or done >= len(todo) or (time.time() - t0) >= 4.5:
                break

        if not best:
            return None
        sc = best.pop("_score", 0)
        best["score"] = sc
        if sc < 30:
            best["note"] = "低匹配：可能命中现场/翻唱版本"
        return best

    return _cached(key, 900, worker)


def sign_url(u, referer=""):
    payload = json.dumps({"u": u, "r": referer}, separators=(",", ":")).encode()
    return "/api/stream?k=" + base64.urlsafe_b64encode(payload).decode().rstrip("=")


def host_ok(url):
    try:
        h = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False
    return any(h == a or h.endswith("." + a) or h.endswith(a) for a in ALLOW_HOSTS)


# --------------------------------------------------------------------------- #
# 收藏（data/favorites.json）
# --------------------------------------------------------------------------- #
def norm_song(song):
    """把前端传来的歌曲对象裁剪成存储用的最小结构"""
    song = song or {}
    return {
        "mid": song.get("mid") or "",
        "name": song.get("name") or "",
        "artist": song.get("artist") or "",
        "album": song.get("album") or "",
        "dur": int(song.get("dur") or 0),
        "cover": song.get("cover") or "",
        "vip": int(song.get("vip") or 0),
    }


class Store:
    """收藏存储：原子写 + 上一份备份 + 每日快照 + 损坏自动恢复。

    每次写入成功后把最新内容镜像到 favorites.json.bak，并按天在 data/backup/
    留一份快照（保留最近 7 份）。启动时若主文件损坏，会隔离成
    favorites.json.corrupt-<时间戳> 再从 .bak 恢复，
    不会出现「读失败 → 当成空列表 → 下一次写入把收藏冲掉」。
    """

    _lock = threading.RLock()
    _items = None
    _origin = ""

    @staticmethod
    def _path():
        return os.path.join(DATA, "favorites.json")

    @staticmethod
    def _bak():
        return os.path.join(DATA, "favorites.json.bak")

    @staticmethod
    def _backup_dir():
        return os.path.join(DATA, "backup")

    @classmethod
    def _read(cls, path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("favorites 不是数组")
        return data

    @classmethod
    def load(cls):
        with cls._lock:
            if cls._items is not None:
                return cls._items
            fp = cls._path()
            if os.path.exists(fp):
                try:
                    cls._items = cls._read(fp)
                    cls._origin = "main"
                    if not os.path.exists(cls._bak()):
                        try:
                            shutil.copy2(fp, cls._bak())
                        except Exception:
                            pass
                    return cls._items
                except Exception as exc:
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    try:
                        os.replace(fp, fp + ".corrupt-" + stamp)
                        _out("  [!] 收藏文件无法解析（%s），已隔离为 favorites.json.corrupt-%s" % (exc, stamp))
                    except Exception:
                        pass
            if os.path.exists(cls._bak()):
                try:
                    cls._items = cls._read(cls._bak())
                    cls._origin = "bak"
                    _out("  [!] 已从 favorites.json.bak 恢复 %d 首收藏" % len(cls._items))
                    cls.save()
                    return cls._items
                except Exception:
                    pass
            cls._items = []
            cls._origin = "new"
            return cls._items

    @classmethod
    def _snapshot(cls, fp):
        try:
            day = datetime.date.today().isoformat()
            bdir = cls._backup_dir()
            os.makedirs(bdir, exist_ok=True)
            dst = os.path.join(bdir, "favorites-%s.json" % day)
            if not os.path.exists(dst):
                shutil.copy2(fp, dst)
            olds = sorted(glob.glob(os.path.join(bdir, "favorites-*.json")))
            for old in olds[:-7]:
                try:
                    os.remove(old)
                except Exception:
                    pass
        except Exception:
            pass

    @classmethod
    def save(cls):
        with cls._lock:
            try:
                os.makedirs(DATA, exist_ok=True)
            except Exception:
                pass
            fp = cls._path()
            if os.path.exists(fp):
                try:
                    cls._read(fp)
                    try:
                        shutil.copy2(fp, cls._bak())
                    except Exception:
                        pass
                    cls._snapshot(fp)
                except Exception:
                    pass
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cls._items or [], f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, fp)
            # .bak 始终镜像「最后一次成功写入」的内容，损坏时零丢失
            try:
                shutil.copy2(fp, cls._bak())
            except Exception:
                pass
            return True

    @classmethod
    def all(cls):
        items = cls.load()
        with cls._lock:
            return [dict(x) for x in items]

    @classmethod
    def backups(cls):
        out = []
        for p in sorted(glob.glob(os.path.join(cls._backup_dir(), "*.json")), reverse=True):
            try:
                st = os.stat(p)
                out.append({"name": os.path.basename(p), "size": st.st_size,
                            "time": int(st.st_mtime)})
            except Exception:
                pass
        return out

    @classmethod
    def add(cls, song):
        with cls._lock:
            items = cls.load()
            mid = song.get("mid") or ""
            if not mid or not song.get("name"):
                return False
            if any(x.get("mid") == mid for x in items):
                return True
            items.insert(0, {
                "mid": mid,
                "name": song.get("name"),
                "artist": song.get("artist") or "",
                "album": song.get("album") or "",
                "dur": int(song.get("dur") or 0),
                "cover": song.get("cover") or "",
                "vip": int(song.get("vip") or 0),
                "addedAt": int(time.time()),
            })
            cls.save()
            return True

    @classmethod
    def remove(cls, mid):
        with cls._lock:
            items = cls.load()
            left = [x for x in items if x.get("mid") != mid]
            changed = len(left) != len(items)
            cls._items = left
            if changed:
                cls.save()
            return changed


class Library:
    """歌单 + 最近播放：与收藏同一套落盘保护（原子写 + .bak + 损坏隔离）。"""

    _lock = threading.RLock()
    _data = None

    @staticmethod
    def _path():
        return os.path.join(DATA, "library.json")

    @staticmethod
    def _bak():
        return os.path.join(DATA, "library.json.bak")

    @classmethod
    def _blank(cls):
        return {"playlists": [], "history": []}

    @classmethod
    def load(cls):
        with cls._lock:
            if cls._data is not None:
                return cls._data
            fp, data = cls._path(), None
            if os.path.exists(fp):
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        got = json.load(f)
                    if not isinstance(got, dict):
                        raise ValueError("library 不是对象")
                    data = {"playlists": list(got.get("playlists") or []),
                            "history": list(got.get("history") or [])}
                except Exception as exc:
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    try:
                        os.replace(fp, fp + ".corrupt-" + stamp)
                        _out("  [!] 歌单文件无法解析（%s），已隔离" % exc)
                    except Exception:
                        pass
            if data is None and os.path.exists(cls._bak()):
                try:
                    with open(cls._bak(), "r", encoding="utf-8") as f:
                        got = json.load(f)
                    data = {"playlists": list(got.get("playlists") or []),
                            "history": list(got.get("history") or [])}
                    _out("  [!] 已从 library.json.bak 恢复歌单")
                except Exception:
                    data = None
            cls._data = data or cls._blank()
            return cls._data

    @classmethod
    def save(cls):
        with cls._lock:
            try:
                os.makedirs(DATA, exist_ok=True)
            except Exception:
                pass
            fp = cls._path()
            if os.path.exists(fp):
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        json.load(f)
                    try:
                        shutil.copy2(fp, cls._bak())
                    except Exception:
                        pass
                except Exception:
                    pass
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cls._data or cls._blank(), f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, fp)
            try:
                shutil.copy2(fp, cls._bak())
            except Exception:
                pass
            return True

    @classmethod
    def payload(cls):
        d = cls.load()
        pls = []
        for p in d["playlists"]:
            songs = p.get("songs") or []
            pls.append({"id": p.get("id"), "name": p.get("name"),
                        "createdAt": p.get("createdAt") or 0,
                        "count": len(songs),
                        "cover": (songs[0].get("cover") if songs else "") or "",
                        "songs": songs})
        return {"playlists": pls, "history": list(d["history"][:60])}

    @classmethod
    def create(cls, name):
        name = (name or "").strip()[:40] or "新建歌单"
        with cls._lock:
            d = cls.load()
            pid = "pl%d" % int(time.time() * 1000)
            d["playlists"].append({"id": pid, "name": name,
                                   "createdAt": int(time.time()), "songs": []})
            cls.save()
            return pid

    @classmethod
    def rename(cls, pid, name):
        with cls._lock:
            for p in cls.load()["playlists"]:
                if p.get("id") == pid:
                    p["name"] = (name or "").strip()[:40] or p.get("name")
                    cls.save()
                    return True
            return False

    @classmethod
    def delete(cls, pid):
        with cls._lock:
            d = cls.load()
            left = [p for p in d["playlists"] if p.get("id") != pid]
            if len(left) == len(d["playlists"]):
                return False
            d["playlists"] = left
            cls.save()
            return True

    @classmethod
    def add_song(cls, pid, song):
        with cls._lock:
            for p in cls.load()["playlists"]:
                if p.get("id") != pid:
                    continue
                item = norm_song(song)
                if not item["mid"] or not item["name"]:
                    return False
                songs = p.setdefault("songs", [])
                if any(x.get("mid") == item["mid"] for x in songs):
                    return True
                songs.append(item)
                cls.save()
                return True
            return False

    @classmethod
    def remove_song(cls, pid, mid):
        with cls._lock:
            for p in cls.load()["playlists"]:
                if p.get("id") != pid:
                    continue
                songs = p.setdefault("songs", [])
                left = [x for x in songs if x.get("mid") != mid]
                if len(left) == len(songs):
                    return False
                p["songs"] = left
                cls.save()
                return True
            return False

    @classmethod
    def history_add(cls, song):
        item = norm_song(song)
        if not item["mid"] or not item["name"]:
            return False
        with cls._lock:
            d = cls.load()
            hist = [x for x in d["history"] if x.get("mid") != item["mid"]]
            item["playedAt"] = int(time.time())
            hist.insert(0, item)
            d["history"] = hist[:60]
            cls.save()
            return True


# --------------------------------------------------------------------------- #
# 推荐
# --------------------------------------------------------------------------- #
def _artist_list(favs, cap=6):
    """收藏里出现次数最多的歌手（并列按名字排序，保证结果稳定）。"""
    weight = {}
    for f in favs:
        for a in re.split(r"\s*/\s*", f.get("artist") or ""):
            a = a.strip()
            if a and a not in ("群星", "Various Artists"):
                weight[a] = weight.get(a, 0) + 1
    ranked = sorted(weight.items(), key=lambda kv: (-kv[1], kv[0]))
    return [a for a, _ in ranked[:cap]]


def _fav_sig(favs):
    raw = "\n".join(sorted("%s|%s|%s" % (x.get("mid") or "", x.get("name") or "", x.get("artist") or "")
                           for x in favs))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:10]


def _song_key(song):
    artist = re.split(r"[、/,&]|\sfeat|\sft\.", song.get("artist") or "")[0]
    return norm(song.get("name") or "") + "|" + norm(artist)


def _parallel(jobs, deadline=4.5):
    """并行执行一组返回列表的函数，按原顺序汇总；超时任务的结果直接丢弃。"""
    results = [None] * len(jobs)

    def run(idx, fn):
        try:
            results[idx] = fn() or []
        except Exception:
            results[idx] = []

    ths = []
    for idx, fn in enumerate(jobs):
        t = threading.Thread(target=run, args=(idx, fn), daemon=True)
        t.start()
        ths.append(t)
    until = time.time() + deadline
    for t in ths:
        t.join(max(0.0, until - time.time()))
    out = []
    for chunk in results:
        if chunk:
            out += chunk
    return out


class Recommendations:
    """设置和推荐快照分别原子落盘。手动更新模式重启后仍使用上一次的候选池。"""
    lock = threading.RLock()
    building = threading.Lock()

    @staticmethod
    def defaults():
        return dict(mode="mixed", interval="daily", weights=[45, 30, 25],
                    songs=[], playlists=[], blockedSongs=[], blockedArtists=[],
                    revision=0, refresh=0)

    @staticmethod
    def read(name, default):
        try:
            with open(os.path.join(DATA, name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default

    @staticmethod
    def write(name, value):
        os.makedirs(DATA, exist_ok=True)
        path = os.path.join(DATA, name)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)

    @classmethod
    def settings(cls):
        with cls.lock:
            cfg = cls.read("recommendations.json", cls.defaults())
        if any(p["local"] for p in cfg["playlists"]):
            lists = {p["id"]: p for p in Library.payload()["playlists"]}
            cfg["playlists"] = [
                dict(p, name=lists[p["id"]]["name"], cover=lists[p["id"]]["cover"]) if p["local"] else p
                for p in cfg["playlists"] if not p["local"] or p["id"] in lists
            ]
        return cfg

    @classmethod
    def save(cls, data):
        with cls.lock:
            old = cls.settings()
            if data.get("revision") != old["revision"]:
                raise ValueError("设置已更新，请重新打开推荐管理")
            cfg = cls.defaults()
            for field, choices in (("mode", ("auto", "mixed", "manual")),
                                   ("interval", ("daily", "hourly", "manual"))):
                if data.get(field) not in choices:
                    raise ValueError("请选择推荐模式和更新频率")
                cfg[field] = data[field]
            w = data.get("weights")
            if not (isinstance(w, list) and len(w) == 3 and
                    all(type(x) is int and 0 <= x <= 100 for x in w) and sum(w)):
                raise ValueError("至少保留一个大于零的权重")
            cfg["weights"] = w
            for field, cap in (("songs", 12), ("playlists", 3),
                               ("blockedSongs", 300), ("blockedArtists", 300)):
                rows = data.get(field)
                if not isinstance(rows, list) or len(rows) > cap:
                    raise ValueError("列表格式有误或数量超过上限 %s" % cap)
                seen = set()
                for row in rows:
                    if field == "blockedArtists":
                        if not isinstance(row, str) or not norm(row):
                            raise ValueError("歌手名不能为空")
                        item = row.strip()
                        ident = norm(item)
                    else:
                        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
                            raise ValueError("名称不能为空")
                        if field == "playlists":
                            item = {k: row.get(k, "") for k in ("id", "name", "cover")}
                            item["local"] = bool(row.get("local"))
                            ident = item["id"]
                        else:
                            item = norm_song(row)
                            ident = item["mid"]
                            for k in ("cid", "rid", "bvid", "source"):
                                if row.get(k):
                                    item[k] = str(row[k])
                        if not isinstance(ident, str) or not ident or any(
                                not isinstance(v, str) for k, v in item.items() if k not in ("dur", "vip", "local")):
                            raise ValueError("歌曲或歌单格式有误")
                        if item["cover"] and not item["cover"].startswith(("https://", "http://")):
                            item["cover"] = ""
                    if ident not in seen:
                        cfg[field].append(item)
                        seen.add(ident)
            cfg["revision"] = old["revision"] + 1
            cfg["refresh"] = old["refresh"] + int(data.get("renew") is True)
            cls.write("recommendations.json", cfg)
            return cfg

    @staticmethod
    def artists(song):
        return [x.strip() for x in re.split(r"\s*/\s*|、|，|,|\s+&\s+", song.get("artist") or "") if x.strip()]

    @classmethod
    def blocked(cls, cfg):
        mids = {s["mid"] for s in cfg["blockedSongs"]}
        keys = {_song_key(s) for s in cfg["blockedSongs"]}
        names = {norm(a) for a in cfg["blockedArtists"]}
        return lambda s: (s.get("mid") in mids or _song_key(s) in keys or
                          any(norm(a) in names for a in cls.artists(s)))

    @classmethod
    def build(cls, cfg, favs, history, period):
        # 各来源按权重轮流取歌；当某一来源耗尽，剩余名额交给其他有效来源。
        wf, wh, wt = cfg["weights"]
        blocked = cls.blocked(cfg)
        groups = [_artist_list(favs, 6) if wf else [], _artist_list(history, 4) if wh else []]
        artists = list(dict.fromkeys(groups[0] + groups[1]))
        def artist_tracks(a):
            return [dict(s, seed=a) for s in search_all(a, 12).get("items", [])
                    if norm(a) in {norm(x) for x in cls.artists(s)}]

        jobs = [lambda a=a: artist_tracks(a) for a in artists]
        if wt:
            jobs.extend(lambda k=k: [dict(s, chart=k) for s in Chart.fetch(k, 80)["items"]]
                        for k in ("hot", "rising"))
        data = _parallel(jobs, 6)
        rng = random.Random(period + str(cfg["refresh"]))
        buckets = [[], [], []]
        excluded = {_song_key(s) for s in favs}
        fav_ids = {s.get("mid") for s in favs}
        for j, names in enumerate(groups):
            by_artist = []
            for a in names:
                tracks = [s for s in data if s.get("seed") == a and not blocked(s)
                          and s.get("mid") not in fav_ids and _song_key(s) not in excluded]
                rng.shuffle(tracks)
                by_artist.append(tracks)
            for i in range(2):
                for tracks in by_artist:
                    if i < len(tracks):
                        s = tracks[i]
                        reason = ("因为你收藏了 " if j == 0 else "最近听过 ") + s["seed"]
                        buckets[j].append(dict(s, reason=reason))

        for chart, reason in (("hot", "今日热歌精选"), ("rising", "近期飙升歌曲")):
            tracks = [s for s in data if s.get("chart") == chart]
            if tracks:
                start = rng.randrange(min(40, len(tracks)))
                buckets[2].extend(dict(s, reason=reason) for s in tracks[start:] + tracks[:start])
        out, used, counts = [], [0, 0, 0], {}
        while any(buckets):
            j = min((i for i, b in enumerate(buckets) if b),
                    key=lambda i: (used[i] + 1) / cfg["weights"][i])
            song = buckets[j].pop(0)
            mid, key = song.get("mid"), _song_key(song)
            a = (song.get("artist") or "").split(" / ")[0]
            if not mid or mid in fav_ids or key in excluded or blocked(song) or counts.get(a, 0) >= 3:
                continue
            fav_ids.add(mid)
            excluded.add(key)
            counts[a] = counts.get(a, 0) + 1
            used[j] += 1
            out.append(song)
        return dict(items=out, seeds=groups[0][:3], personalized=bool(used[0] or used[1]))

    @classmethod
    def pool(cls, cfg, favs):
        period = {"hourly": time.strftime("%Y%m%d%H"), "daily": time.strftime("%Y%m%d"),
                  "manual": "manual"}[cfg["interval"]]
        key = [period, cfg["weights"], cfg["refresh"], cfg["blockedArtists"],
               [s["mid"] for s in cfg["blockedSongs"]]]
        if period != "manual":
            key.append(_fav_sig(favs))
        with cls.building:
            name = "recommendation-pool.json"
            try:
                cached = cls.read(name, {})
            except ValueError:
                cached = {}
            if cached.get("key") == key:
                return cached
            history = Library.payload()["history"]
            pool = cls.build(cfg, favs, history, period)
            if pool["items"]:
                pool.update(key=key, updated=int(time.time()))
                cls.write(name, pool)
            return pool


def recommend(limit=8, daily=False):
    cfg = Recommendations.settings()
    favs = Store.all()
    blocked = Recommendations.blocked(cfg)
    manual = [] if cfg["mode"] == "auto" else [
        dict(s, reason="手动精选") for s in cfg["songs"] if not blocked(s)]
    pool = {} if cfg["mode"] == "manual" else Recommendations.pool(cfg, favs)
    mids = {s["mid"] for s in manual}
    keys = {_song_key(s) for s in manual}
    auto = [s for s in pool.get("items", []) if s["mid"] not in mids and _song_key(s) not in keys and not blocked(s)]
    items = manual + auto
    if daily and auto:
        items = auto[12-len(manual):] + auto[:12-len(manual)]
    return dict(items=items[:limit], personalized=pool.get("personalized", False),
                seeds=pool.get("seeds", []), date=time.strftime("%Y-%m-%d"), favCount=len(favs),
                mode=cfg["mode"], interval=cfg["interval"], pinned=len(manual),
                updated=pool.get("updated"), revision=cfg["revision"])


# --------------------------------------------------------------------------- #
# HTTP 服务
# --------------------------------------------------------------------------- #
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
}



# --------------------------------------------------------------------------- #
# 每日推荐 / 场景电台 / 听歌排行（借鉴网易云「每日推荐」与虾米「场景电台」）
# --------------------------------------------------------------------------- #
RADIO = {
    "study": {"name": "学习专注", "kws": ["纯音乐 学习", "钢琴 专注", "轻音乐 安静"]},
    "commute": {"name": "通勤路上", "kws": ["通勤 华语", "流行 热门", "开车 音乐"]},
    "sleep": {"name": "睡前放松", "kws": ["助眠 轻音乐", "安静 钢琴", "雨声 白噪音"]},
    "sport": {"name": "运动燃脂", "kws": ["运动 燃脂", "节奏 电子", "跑步 快歌"]},
    "rain": {"name": "雨天", "kws": ["雨天 情歌", "下雨 安静", "雨天 钢琴"]},
    "focus": {"name": "写代码", "kws": ["工作 背景音乐", "专注 电子", "chill 电子"]},
}


class Singer:
    """歌手分类：QQ 歌手列表（musicu GetSingerListIndex，地区码见接口 tags）"""
    API = "https://u.y.qq.com/cgi-bin/musicu.fcg"
    # (key, 显示名, QQ 地区码) —— 码值来自接口返回的 tags，1/6 均是无效值
    AREAS = [("all", "全部", -100), ("cn", "内地", 200), ("hk", "港台", 2),
             ("us", "欧美", 5), ("jp", "日本", 4), ("kr", "韩国", 3)]
    PAGE = 80

    @staticmethod
    def _area_code(area):
        key = str(area or "all")
        for k, _, code in Singer.AREAS:
            if key == k or key == str(code):
                return code
        aliases = {"内地": 200, "港台": 2, "欧美": 5, "日本": 4, "韩国": 3, "全部": -100}
        return aliases.get(key, -100)

    @staticmethod
    def _page(code, sin, num):
        payload = {
            "comm": {"ct": 24, "cv": 0},
            "singerList": {
                "module": "music.musichallSinger.SingerList",
                "method": "GetSingerListIndex",
                "param": {"area": code, "sex": -100, "genre": -100, "index": -100,
                          "sin": sin, "cur_page": sin // max(1, num) + 1, "num": num},
            },
        }
        r = http_get(Singer.API, {"Referer": "https://y.qq.com/", "Content-Type": "application/json"},
                     timeout=12, data=json.dumps(payload).encode(), method="POST")
        if r.status != 200:
            return [], 0
        try:
            data = ((r.json().get("singerList") or {}).get("data") or {})
        except Exception:
            return [], 0
        return data.get("singerlist") or [], int(data.get("total") or 0)

    @staticmethod
    def listing(area="all", n=200):
        n = max(12, min(int(n or 200), 400))
        code = Singer._area_code(area)

        def load():
            out, total, sin = [], 0, 0
            while len(out) < n and sin < 800:
                lst, total = Singer._page(code, sin, Singer.PAGE)
                if not lst:
                    break
                for it in lst:
                    mid = it.get("singer_mid") or ""
                    name = it.get("singer_name") or ""
                    if not mid or not name:
                        continue
                    cover = it.get("singer_pic") or ""
                    if cover.startswith("http://"):
                        cover = "https://" + cover[7:]
                    out.append({
                        "mid": mid,
                        "name": name,
                        "alias": it.get("other_name") or "",
                        "area": dict((k, v) for k, v, _ in Singer.AREAS).get(
                            {c: k for k, _, c in Singer.AREAS}.get(code, "all"), ""),
                        "cover": cover or ("https://y.qq.com/music/photo_new/T001R300x300M000%s.jpg" % mid),
                    })
                if len(lst) < Singer.PAGE:
                    break
                sin += Singer.PAGE
            seen, uniq = set(), []
            for it in out:
                if it["mid"] in seen:
                    continue
                seen.add(it["mid"])
                uniq.append(it)
            return uniq[:n]

        return _cached("singerlist|%d|%d" % (code, n), 21600, load)

    @staticmethod
    def songs(mid, name, n=50):
        n = max(10, min(int(n or 50), 80))

        def load():
            got = search_all(name, 60).get("items") or []
            key = norm(name)
            mine = [s for s in got if key and key in norm(s.get("artist") or "")]
            return (mine or got)[:n]

        return _cached("singersongs|%s|%d" % (mid or norm(name), n), 3600, load)


def rank_search(kw, items):
    """搜索排序：尊重各源自身相关度（rank），再叠加歌名/歌手命中与变体降权"""
    words = [w for w in re.split(r"[\s,，、/]+", (kw or "").strip()) if w]
    if not words:
        return items
    norm_main = norm(words[0])
    q_hard = bool(HARD_VARIANT_RE.search(kw or ""))
    q_soft = bool(SOFT_VARIANT_RE.search(kw or ""))
    bias = {"qq": 8.0, "migu": 6.0, "kuwo": 3.0}
    out = []
    for idx, it in enumerate(items or []):
        src = it.get("source") or "kuwo"
        rk = min(int(it.get("_rk", idx) or 0), 40)
        sc = (30.0 - rk * 0.6) + bias.get(src, 2.0)
        n = norm(it.get("name") or "")
        na = norm(it.get("artist") or "")
        if n == norm_main:
            sc += 22
        elif norm_main and n.startswith(norm_main):
            sc += 12
        elif norm_main and norm_main in n:
            sc += 6
        else:
            sc -= 12
        for w in words[1:]:
            nw = norm(w)
            if nw and nw in (n + " " + na):
                sc += 10
        name = it.get("name") or ""
        if not q_hard and HARD_VARIANT_RE.search(name):
            sc -= 14
        if not q_soft and SOFT_VARIANT_RE.search(name):
            sc -= 6
        out.append((sc, -idx, it))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [it for _, _, it in out]


def search_all(kw, limit=30):
    """多源搜索：QQ 优先，QQ 抽风时用咪咕/酷我补齐，按「歌名+主唱」去重。"""
    kw = (kw or "").strip()
    if not kw:
        return {"items": [], "sources": {}}
    limit = max(10, min(int(limit or 30), 60))
    key = "sa|%s|%d" % (norm(kw), limit)

    def build():
        got = {}
        lock = threading.Lock()

        def run(name, fn):
            try:
                items = fn() or []
            except Exception:
                items = []
            with lock:
                got[name] = items

        jobs = [("migu", lambda: Migu.search(kw)), ("kuwo", lambda: Kuwo.search(kw))]
        if QQ.available():                      # QQ 熔断期间直接跳过，不拖慢整体
            jobs.insert(0, ("qq", lambda: QQ.search(kw, 1, limit)))
        ths = []
        start = time.time()
        for n, f in jobs:
            t = threading.Thread(target=run, args=(n, f), daemon=True)
            ths.append((n, t))
            t.start()
        # 所有源同时起跑，等待有总上限：QQ 最长 2.4s，咪咕/酷我最长 4.2s
        for n, t in ths:
            cap = start + (2.4 if n == "qq" else 4.2)
            t.join(max(0.0, min(cap - time.time(), 4.2)))
        with lock:
            snap = dict(got)

        merged, seen = [], set()
        for src in ("qq", "migu", "kuwo"):
            for rk, it in enumerate((snap.get(src) or [])[:limit]):
                it = dict(it)
                it["_rk"] = rk
                name = (it.get("name") or "").strip()
                if not name:
                    continue
                artist = (it.get("artist") or "").strip()
                first = re.split(r"[、/,&]|\sfeat|\sft\.", artist)[0].strip()
                k = norm(name) + "|" + norm(first)
                if k in seen:
                    continue
                seen.add(k)
                cover = it.get("cover") or ""
                if not cover and it.get("albummid"):
                    cover = QQ.photo(it["albummid"])
                mid = it.get("mid") or ""
                if not mid:
                    # 咪咕/酷我没有统一 songmid，按前端 fixIds 的规则补一个稳定 id
                    tail = it.get("cid") or it.get("rid") or it.get("bvid") or ""
                    if tail:
                        mid = "%s:%s" % (src, tail)
                merged.append({
                    "mid": mid,
                    "name": name,
                    "artist": artist,
                    "album": it.get("album") or "",
                    "dur": int(it.get("dur") or 0),
                    "cover": cover,
                    "vip": int(it.get("vip") or 0),
                    "source": src,
                    "cid": it.get("cid") or "",
                    "rid": it.get("rid") or "",
                    "bvid": it.get("bvid") or "",
                })
        merged = rank_search(kw, merged)
        return {"items": merged[:limit],
                "sources": {k: len(v) for k, v in snap.items() if v}}

    return _cached(key, 300, build, stale=1800)


def _dedupe(songs):
    seen, out = set(), []
    for s in songs or []:
        m = s.get("mid") or _song_key(s)
        if m and m not in seen:
            seen.add(m)
            out.append(s)
    return out


def daily_songs(limit=30):
    return recommend(max(12, min(int(limit or 30), 60)), daily=True)


def radio_songs(scene="study", limit=20):
    meta = RADIO.get(scene) or RADIO["study"]
    limit = max(8, min(int(limit or 20), 40))

    def build():
        jobs = [(lambda kw=kw: search_all(kw, 16).get("items") or []) for kw in meta["kws"]]
        pool = _dedupe(_parallel(jobs, 4.5))
        random.Random(scene + time.strftime("%Y-%m-%d")).shuffle(pool)
        return {"scene": scene, "name": meta["name"], "items": pool[:limit]}

    return _cached("radio|%s|%s|%s" % (scene, time.strftime("%Y-%m-%d"), limit), 1800, build, stale=3600)


def listen_stats(limit=50):
    """听歌排行：按播放次数聚合（统计窗口 = 最近 60 条播放记录）"""
    hist = Library.load().get("history") or []
    agg = {}
    for h in hist:
        mid = h.get("mid") or ""
        if not mid:
            continue
        row = agg.get(mid)
        if not row:
            row = dict(h)
            row["plays"] = 0
            row["lastAt"] = 0
            agg[mid] = row
        row["plays"] += 1
        row["lastAt"] = max(row["lastAt"], int(h.get("playedAt") or 0))
    rows = sorted(agg.values(), key=lambda x: (-x["plays"], -x["lastAt"]))
    return {"total": len(hist), "items": rows[:max(1, min(int(limit or 50), 100))]}


class Handler(BaseHTTPRequestHandler):
    server_version = "FreeMusic/" + APP_VERSION
    protocol_version = "HTTP/1.1"
    COMPRESSIBLE = ("application/json", "text/html", "text/css", "application/javascript",
                    "text/javascript", "image/svg+xml", "text/plain")

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    # ---------- 基础 ---------- #
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None, cache="no-store"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        base = ctype.split(";")[0].strip().lower()
        hdrs = {"Content-Type": ctype,
                "Access-Control-Allow-Origin": "*",
                "Cache-Control": cache}
        compressible = base in self.COMPRESSIBLE or base.endswith("+json") or base.endswith("+xml")
        if compressible:
            hdrs["Vary"] = "Accept-Encoding"
            ae = (self.headers.get("Accept-Encoding") or "").lower()
            if len(body) >= 1024 and "gzip" in ae and code not in (204, 304):
                body = gzip.compress(body, compresslevel=6)
                hdrs["Content-Encoding"] = "gzip"
        if code != 304:
            hdrs["Content-Length"] = str(len(body))
        for k, v in (extra or {}).items():
            # 同名（大小写不敏感）头直接覆盖，避免重复发送 Cache-Control 之类的头
            for old in [x for x in hdrs if x.lower() == k.lower()]:
                hdrs.pop(old, None)
            hdrs[k] = v
        self.send_response(code)
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and code != 304:
            try:
                self.wfile.write(body)
            except Exception:
                pass

    def _json(self, obj, code=200, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False), extra=extra)

    def _one(self, q, k, d=""):
        return (q.get(k) or [d])[0]

    def _int(self, q, k, d, lo=None, hi=None):
        """把 query 里的数字参数安全地转成 int，非法值回退默认值并夹紧范围。"""
        try:
            v = int(float(self._one(q, k, str(d)) or d))
        except Exception:
            v = d
        if lo is not None and v < lo:
            v = lo
        if hi is not None and v > hi:
            v = hi
        return v

    # ---------- 可选 Basic Auth（启动时 --auth=user:pass 或 FREEMUSIC_AUTH 才启用） ---------- #
    def _auth_ok(self):
        if not AUTH_CREDS:
            return True
        h = self.headers.get("Authorization") or ""
        if h[:6].lower() != "basic ":
            return False
        try:
            raw = base64.b64decode(h[6:].strip()).decode("utf-8")
            user, pwd = raw.split(":", 1)
            ok_u = hmac.compare_digest(user.encode("utf-8"), AUTH_CREDS[0].encode("utf-8"))
            ok_p = hmac.compare_digest(pwd.encode("utf-8"), AUTH_CREDS[1].encode("utf-8"))
            return ok_u and ok_p
        except Exception:
            return False

    def _deny(self, path):
        extra = {"WWW-Authenticate": 'Basic realm="FreeMusic", charset="UTF-8"'}
        if path.startswith("/api/"):
            return self._json({"ok": False, "msg": "需要登录（Basic Auth）"}, 401, extra)
        return self._send(401, "需要登录", "text/plain; charset=utf-8", extra)

    # ---------- 路由 ---------- #
    def do_OPTIONS(self):
        self._send(204, b"", "text/plain", {
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
        })

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        path, q = p.path, urllib.parse.parse_qs(p.query)
        one = lambda k, d="": self._one(q, k, d)
        if path != "/api/health" and not self._auth_ok():
            return self._deny(path)
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path in ("/app.js", "/style.css", "/immersive.css", "/waves.jpg", "/favicon.svg"):
                return self._static(path.lstrip("/"))
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")

            if path == "/api/health":
                return self._json({"ok": True, "app": APP_TAG, "ver": APP_VERSION,
                                   "instance": INSTANCE, "pid": os.getpid(),
                                   "lan": self.server.server_address[0] in ("0.0.0.0", "::"),
                                   "auth": bool(AUTH_CREDS),
                                   "port": getattr(self.server, "port", PORT)})

            if path == "/api/hot":
                kind = one("kind", "hot") or "hot"
                sort = one("sort", "heat") or "heat"
                limit = self._int(q, "limit", 60, 1, 100)
                data = Chart.fetch(kind, limit)
                items = data["items"]
                if sort == "latest":
                    items = fill_pubtime(items)
                    items.sort(key=lambda x: (x.get("pubtime") or "", -(x.get("rank") or 999)), reverse=True)
                data["items"] = items
                data["sort"] = "latest" if sort == "latest" else "heat"
                return self._json({"ok": True, "data": data})

            if path == "/api/search":
                kw = one("kw").strip()
                if not kw:
                    return self._json({"ok": False, "msg": "缺少关键词"}, 400)
                limit = self._int(q, "n", 30, 10, 60)
                got = search_all(kw, limit)
                return self._json({"ok": True, "data": got["items"], "kw": kw,
                                   "sources": got["sources"]})

            if path == "/api/singers":
                return self._json({"ok": True, "data": Singer.listing(one("area", "all"),
                                                                      self._int(q, "n", 240, 1, 240)),
                                   "areas": [{"k": k, "name": v} for k, v, _c in Singer.AREAS]})

            if path == "/api/singer":
                mid = one("id")
                name = one("name").strip()
                if not name and not mid:
                    return self._json({"ok": False, "msg": "缺少歌手信息"}, 400)
                return self._json({"ok": True, "data": {"mid": mid, "name": name,
                                                        "songs": Singer.songs(mid, name,
                                                                              self._int(q, "n", 50, 1, 100))}})

            if path == "/api/charts":
                out = [{"kind": k, "name": m["name"], "sub": m.get("sub", "")}
                       for k, m in Chart.INFO.items()]
                return self._json({"ok": True, "data": out})

            if path == "/api/suggest":
                kw = one("kw").strip()
                return self._json({"ok": True, "data": QQ.suggest(kw)})

            if path == "/api/library":
                return self._json({"ok": True, "data": Library.payload()})

            if path == "/api/recommend/settings":
                return self._json({"ok": True, "data": Recommendations.settings()})
            if path == "/api/recommend":
                limit = self._int(q, "limit", 8, 4, 12)
                return self._json({"ok": True, "data": recommend(limit)})

            if path == "/api/favorites":
                items = Store.all()
                return self._json({"ok": True, "data": items,
                                   "backups": len(Store.backups())})

            if path == "/api/favorites/export":
                items = Store.all()
                payload = json.dumps({
                    "app": "FreeMusic",
                    "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "count": len(items),
                    "favorites": items,
                }, ensure_ascii=False, indent=2)
                fname = "freemusic-favorites-%s.json" % time.strftime("%Y%m%d")
                return self._send(200, payload, "application/json; charset=utf-8", {
                    "Content-Disposition": 'attachment; filename="%s"' % fname,
                })

            if path == "/api/lyric":
                mid = one("mid")
                name = one("name")
                artist = one("artist")
                dur = self._int(q, "dur", 0, 0, 36000)
                return self._json(Lyrics.find({"mid": mid, "name": name,
                                               "artist": artist, "dur": dur}))

            if path == "/api/resolve":
                song = {"mid": one("mid"), "name": one("name"), "artist": one("artist"),
                        "dur": self._int(q, "dur", 0, 0, 36000), "album": one("album")}
                if not song["name"]:
                    return self._json({"ok": False, "msg": "缺少歌曲信息"}, 400)
                got = resolve(song, one("cookie"), self._int(q, "skip", 0, 0, 20),
                              one("prefer", "auto") or "auto")
                if not got:
                    return self._json({"ok": False, "msg": "所有音源都没找到这首歌"})
                return self._json({
                    "ok": True,
                    "source": got["source"],
                    "quality": got.get("quality", ""),
                    "label": got.get("label", ""),
                    "note": got.get("note", ""),
                    "url": got["url"] if got.get("_raw") else sign_url(got["url"], got.get("referer", "")),
                })

            if path == "/api/discover/tags":
                return self._json({"ok": True, "data": Discover.tags()})

            if path == "/api/discover/list":
                key = one("key", "cat:136") or "cat:136"
                n = self._int(q, "n", 12, 1, 30)
                return self._json({"ok": True, "key": key, "data": Discover.square(key, n)})

            if path == "/api/discover/detail":
                pid = one("id").strip()
                got = Discover.detail(pid)
                if not got:
                    return self._json({"ok": False, "msg": "歌单获取失败"}, 404)
                return self._json({"ok": True, "data": got})

            if path == "/api/daily":
                return self._json({"ok": True, "data": daily_songs(self._int(q, "limit", 30, 12, 60))})

            if path == "/api/radio":
                return self._json({"ok": True, "data": radio_songs(one("scene", "study") or "study",
                                                                  self._int(q, "limit", 20, 8, 40))})

            if path == "/api/stats":
                return self._json({"ok": True, "data": listen_stats(self._int(q, "limit", 50, 1, 100))})

            if path == "/api/download":
                song = {"mid": one("mid"), "name": one("name"), "artist": one("artist"),
                        "dur": one("dur", "0"), "album": one("album")}
                if not song["name"]:
                    return self._send(400, "缺少歌曲信息", "text/plain; charset=utf-8")
                return self._download(song, one("cookie"), one("quality", "auto") or "auto")

            if path == "/api/stream":
                return self._proxy(one("k"))

            if path == "/api/cover":
                return self._cover(one("u"))

            return self._send(404, "not found", "text/plain; charset=utf-8")
        except Exception as e:
            return self._json({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}, 500)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not self._auth_ok():
            self.close_connection = True
            return self._deny(path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_BODY:
                self.close_connection = True
                return self._json({"ok": False, "msg": "请求体过大"}, 413)
            body = self.rfile.read(n) if n else b"{}"
            data = json.loads(body.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                return self._json({"ok": False, "msg": "请求体必须是 JSON 对象"}, 400)
        except Exception:
            return self._json({"ok": False, "msg": "请求体不是合法 JSON"}, 400)

        try:
            if path == "/api/recommend/settings":
                try:
                    cfg = Recommendations.save(data)
                except (TypeError, ValueError, OverflowError) as exc:
                    return self._json({"ok": False, "msg": str(exc)}, 400)
                return self._json({"ok": True, "data": cfg})
            if path == "/api/favorite":
                action = (data.get("action") or "add").lower()
                song = data.get("song") or {}
                if action == "remove":
                    Store.remove(song.get("mid") or data.get("mid") or "")
                else:
                    if not Store.add(song):
                        return self._json({"ok": False, "msg": "歌曲信息不完整"}, 400)
                return self._json({"ok": True, "data": Store.all(),
                                   "backups": len(Store.backups())})
            if path == "/api/playlist":
                action = (data.get("action") or "").lower()
                pid = data.get("id") or ""
                if action == "create":
                    pid = Library.create(data.get("name"))
                elif action == "rename":
                    Library.rename(pid, data.get("name"))
                elif action == "delete":
                    Library.delete(pid)
                elif action == "add":
                    if not Library.add_song(pid, data.get("song") or {}):
                        return self._json({"ok": False, "msg": "加入歌单失败"}, 400)
                elif action == "remove":
                    Library.remove_song(pid, (data.get("song") or {}).get("mid")
                                        or data.get("mid") or "")
                else:
                    return self._json({"ok": False, "msg": "未知操作"}, 400)
                return self._json({"ok": True, "data": Library.payload(), "id": pid})

            if path == "/api/history":
                Library.history_add(data.get("song") or {})
                return self._json({"ok": True, "data": Library.payload()["history"]})

            return self._send(404, "not found", "text/plain; charset=utf-8")
        except Exception as e:
            return self._json({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}, 500)

    # ---------- 静态 ---------- #
    def _static(self, name):
        name = os.path.basename(name)
        fp = os.path.join(STATIC, name)
        if not os.path.isfile(fp):
            return self._send(404, "missing " + name, "text/plain; charset=utf-8")
        ctype = MIME.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        st = os.stat(fp)
        etag = 'W/"%x-%x"' % (st.st_size, st.st_mtime_ns)
        versioned = "v=" in (urllib.parse.urlparse(self.path).query or "")
        if name == "index.html":
            cc = "no-cache"                    # 入口页每次协商，拿到新的 ?v= 版本号
        elif versioned:
            cc = "public, max-age=31536000, immutable"
        else:
            cc = "public, max-age=300"
        if (self.headers.get("If-None-Match") or "").strip() == etag:
            return self._send(304, b"", ctype, {"ETag": etag}, cache=cc)
        with open(fp, "rb") as f:
            body = f.read()
        self._send(200, body, ctype, {"ETag": etag}, cache=cc)

    # ---------- 下载 ---------- #
    def _download(self, song, cookie, quality):
        got = resolve(song, cookie, 0, quality)
        if not got:
            return self._send(404, "所有音源都没找到这首歌", "text/plain; charset=utf-8")
        if got.get("score", 99) < 20:
            return self._send(404, "只找到疑似翻唱/片段，已放弃下载", "text/plain; charset=utf-8")
        url = got.get("url") or ""
        referer = got.get("referer") or "https://y.qq.com/"
        hdr = {"User-Agent": UA_DESK, "Referer": referer, "Accept": "*/*"}
        try:
            up = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20)
        except Exception as e:
            return self._send(502, "上游取流失败：%s" % e, "text/plain; charset=utf-8")

        # 上游经常只给 application/octet-stream，这里按文件头嗅探真实格式，避免存成 .mp3 却是 m4a
        try:
            head = up.read(24) or b""
        except Exception:
            head = b""
        ctype = (up.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype in ("", "application/octet-stream", "binary/octet-stream", "text/plain", "application/force-download"):
            if head[4:8] == b"ftyp":
                ctype = "audio/mp4"
            elif head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
                ctype = "audio/mpeg"
            elif head[:4] == b"fLaC":
                ctype = "audio/flac"
            elif head[:4] == b"OggS":
                ctype = "audio/ogg"
            else:
                ctype = "audio/mpeg"
        ext = {"audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/mpeg": ".mp3",
               "audio/mp3": ".mp3", "audio/flac": ".flac", "audio/x-flac": ".flac",
               "audio/aac": ".m4a", "audio/ogg": ".ogg"}.get(ctype)
        if not ext:
            ext = ".m4a" if "mp4" in ctype else ".mp3"
        base = "%s - %s" % (song.get("artist") or "未知歌手", song.get("name") or "未知歌曲")
        base = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", base)
        base = re.sub(r"\s+", " ", base).strip()[:120] or "music"
        fname = base + ext

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        cl = up.headers.get("Content-Length")
        if cl:
            self.send_header("Content-Length", cl)
        self.send_header("Content-Disposition",
                         "attachment; filename=music%s; filename*=UTF-8''%s"
                         % (ext, urllib.parse.quote(fname)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Music-Source", "%s/%s" % (got.get("source", ""), got.get("quality", "")))
        self.end_headers()
        try:
            if head:
                self.wfile.write(head)
            while True:
                chunk = up.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except Exception:
            pass
        finally:
            try:
                up.close()
            except Exception:
                pass

    # ---------- 封面 ---------- #
    def _cover(self, u):
        if not u or not host_ok(u):
            return self._send(400, "bad url", "text/plain")
        r = http_get(u, {"Referer": "https://y.qq.com/"}, timeout=10)
        if r.status != 200:
            return self._send(404, "no cover", "text/plain")
        return self._send(200, r.body, r.headers.get("Content-Type") or "image/jpeg",
                          {"Cache-Control": "public, max-age=86400"})

    # ---------- 音频代理 ---------- #
    def _proxy(self, k):
        if not k:
            return self._send(400, "missing k", "text/plain")
        try:
            meta = json.loads(base64.urlsafe_b64decode(k + "=" * (-len(k) % 4)).decode())
            url, referer = meta["u"], meta.get("r") or ""
        except Exception:
            return self._send(400, "bad k", "text/plain")
        if not host_ok(url):
            return self._send(403, "host not allowed", "text/plain")

        h = {"User-Agent": UA_DESK, "Accept": "*/*", "Accept-Encoding": "identity"}
        if referer:
            pr = urllib.parse.urlparse(referer)
            h["Referer"] = referer
            h["Origin"] = pr.scheme + "://" + pr.netloc
        rng = self.headers.get("Range")
        if rng:
            h["Range"] = rng

        req = urllib.request.Request(url, headers=h,
                                     method=self.command if self.command == "HEAD" else "GET")
        try:
            r = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as e:
            return self._send(e.code if e.code in (206, 416) else 502,
                              (e.read() or b"upstream error")[:512], "text/plain")
        except Exception as e:
            return self._send(502, str(e).encode(), "text/plain")

        ct = r.headers.get("Content-Type") or "audio/mpeg"
        if "octet-stream" in ct:
            ct = "audio/mp4"
        length = r.headers.get("Content-Length")
        self.send_response(206 if r.getcode() == 206 else 200)
        self.send_header("Content-Type", ct)
        self.send_header("Accept-Ranges", "bytes")
        if r.headers.get("Content-Range"):
            self.send_header("Content-Range", r.headers["Content-Range"])
        if length:
            self.send_header("Content-Length", length)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        if not length:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except Exception:
            pass
        finally:
            try:
                r.close()
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    # Windows 上 SO_REUSEADDR 允许两个进程抢同一端口，关掉，让重复启动直接失败
    allow_reuse_address = (os.name != "nt")

    stop_file = None

    def service_actions(self):
        if self.stop_file and os.path.isfile(self.stop_file):
            try:
                with open(self.stop_file, encoding="ascii") as f:
                    if f.read(32).strip() == str(os.getpid()):
                        threading.Thread(target=self.shutdown, daemon=True).start()
            except OSError:
                pass

    def handle_error(self, request, client_address):
        """客户端断开 / 超时属正常现象，不刷 traceback，只记其他异常。"""
        et = sys.exc_info()[0]
        if et in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
                  ConnectionRefusedError, TimeoutError, socket.timeout):
            return
        try:
            sys.stderr.write("[%s] server error %s: %s\n" % (
                time.strftime("%H:%M:%S"), client_address, et))
        except Exception:
            pass


def _read_port():
    try:
        with open(os.path.join(DATA, "port.txt"), encoding="ascii") as f:
            port = int(f.read(12))
            return port if 0 < port < 65536 else 0
    except (OSError, ValueError):
        return 0


def _running(port):
    """只复用相同数据目录的实例，避免打开另一份安装包或其他程序。"""
    if not port:
        return None
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/api/health")
        response = conn.getresponse()
        if response.status == 200:
            info = json.loads(response.read(4096))
            if (isinstance(info, dict) and info.get("app") == APP_TAG
                    and info.get("instance") == INSTANCE and info.get("port") == port):
                return info
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return None


def _write_port(port):
    path = os.path.join(DATA, "port.txt")
    with open(path + ".tmp", "w", encoding="ascii") as f:
        f.write(str(port))
    os.replace(path + ".tmp", path)


def _stop_local():
    port = _read_port()
    info = _running(port)
    if not info:
        _out("当前目录没有可确认的 FreeMusic 服务，未停止任何进程。")
        return 0
    # 通过本地文件通知当前实例退出，不根据端口强制结束进程。
    signal = os.path.join(DATA, "stop-%d" % port)
    with open(signal, "w", encoding="ascii") as f:
        f.write(str(info["pid"]))
    for _ in range(60):
        time.sleep(0.1)
        if not os.path.exists(signal) and _read_port() != port:
            _out("FreeMusic 已停止，端口 %d" % port)
            return 0
    _out("未收到停止确认，请查看 server.log。")
    return 1


def _show_running(info, lan, no_browser):
    if lan and not info.get("lan"):
        _out("当前仅本机可用。请先运行「停止服务.bat」，再运行「局域网共享.bat」。")
        return 1
    port = info["port"]
    url = "http://127.0.0.1:%d/" % port
    _out("FreeMusic v%s  %s" % (info["ver"], url))
    if info.get("lan"):
        _out("局域网共享已开启，同一网络的设备可以访问并修改音乐库和推荐设置。")
        for ip in _lan_ips():
            _out("  局域网地址  http://%s:%d/" % (ip, port))
    if not no_browser:
        import webbrowser
        webbrowser.open(url)
    return 0


def _launch(args, lan, no_browser):
    info = _running(_read_port())
    if not info:
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(os.path.abspath(__file__))
        cmd += [a for a in args if a != "--launch"]
        cmd.append("--no-browser")
        # 单文件 EXE 的后台子进程需要自己的解压目录。
        child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(150):
            time.sleep(0.15)
            info = _running(_read_port())
            if info or child.poll() is not None:
                break
    if not info:
        _out("服务未就绪，请检查目录写入权限、端口及 server.log。")
        return 1
    result = _show_running(info, lan, no_browser)
    if not result:
        _out("关闭窗口后服务继续运行，退出请使用「停止服务.bat」。")
    return result


def _out(msg):
    """pythonw / 无控制台时 stdout 可能是 None，别让 print 把进程搞崩。"""
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
    except Exception:
        pass


def _try_bind(port, host="127.0.0.1"):
    try:
        return Server((host, port), Handler)
    except OSError:
        return None





def _lan_ips():
    """尽量列出本机局域网 IPv4，用来告诉别人该访问哪个地址。"""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("223.5.5.5", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            pass
    return ips


def main():
    global AUTH_CREDS
    if os.name == "nt" and getattr(sys.stdout, "reconfigure", None):
        sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if "--version" in args:
        _out("FreeMusic " + APP_VERSION)
        return 0
    if "--stop" in args:
        return _stop_local()
    port_arg = 0
    host = DEFAULT_HOST
    auth_arg = ""
    for i, a in enumerate(args):
        if a.startswith("--port="):
            port_arg = int(a.split("=", 1)[1])
        elif a == "--port" and i + 1 < len(args):
            port_arg = int(args[i + 1])
        elif a.startswith("--host="):
            host = a.split("=", 1)[1] or host
        elif a == "--host" and i + 1 < len(args):
            host = args[i + 1] or host
        elif a.startswith("--auth="):
            auth_arg = a.split("=", 1)[1]
        elif a == "--auth" and i + 1 < len(args):
            auth_arg = args[i + 1]
    auth = auth_arg or os.environ.get("FREEMUSIC_AUTH", "")
    if auth:
        # 支持 user:pass；只写一个字符串时用户名默认 freemusic
        AUTH_CREDS = tuple(auth.split(":", 1)) if ":" in auth else ("freemusic", auth)
    no_browser = "--no-browser" in args
    start = port_arg or PORT
    lan = host in ("0.0.0.0", "::", "*")
    bind_host = "0.0.0.0" if lan else host

    if "--launch" in args:
        return _launch(args, lan, no_browser)
    if not 1 <= start <= 65535:
        raise ValueError("端口必须在 1 到 65535 之间")
    if not port_arg:
        info = _running(_read_port())
        if info:
            return _show_running(info, lan, no_browser)
    for port in range(start, min(start + 30, 65536)):
        srv = _try_bind(port, bind_host)
        if srv is not None:
            break
        info = _running(port)
        if info:
            _write_port(port)
            return _show_running(info, lan, no_browser)
    else:
        raise OSError("没有可用端口，请指定其他 --port")
    srv.stop_file = os.path.join(DATA, "stop-%d" % port)
    if os.path.exists(srv.stop_file):
        os.remove(srv.stop_file)
    srv.port = port
    _write_port(port)
    url = "http://127.0.0.1:%d/" % port

    if no_browser:
        try:
            logp = os.path.join(HERE, "server.log")
            # 日志超过 1MB 就轮转一份，避免长期挂机后日志无限增长
            try:
                if os.path.isfile(logp) and os.path.getsize(logp) > 1024 * 1024:
                    prev = logp + ".1"
                    if os.path.exists(prev):
                        os.remove(prev)
                    os.replace(logp, prev)
            except Exception:
                pass
            logf = open(logp, "a", encoding="utf-8", buffering=1)
            sys.stdout = logf
            sys.stderr = logf
            print("\n===== %s  start on %s =====" % (time.strftime("%Y-%m-%d %H:%M:%S"), url),
                  file=logf, flush=True)
        except Exception:
            pass

    _out("=" * 56)
    _out("  FreeMusic 免费音乐台 已启动")
    _out("  本机: " + url)
    if lan:
        for ip in _lan_ips():
            _out("  局域网: http://%s:%d/   （同一 WiFi 下的手机/电脑可直接打开）" % (ip, port))
    else:
        _out("  提示: 想让别人访问，加 --host=0.0.0.0 启动，或用 局域网共享.bat")
    if AUTH_CREDS:
        _out("  已启用登录保护（Basic Auth），用户名: %s" % AUTH_CREDS[0])
    _out("  退出请运行 停止服务.bat")
    _out("=" * 56)
    if not no_browser:
        try:
            import webbrowser
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        _out("\n已退出")
    finally:
        srv.server_close()
        if _read_port() == port:
            os.remove(os.path.join(DATA, "port.txt"))
        if os.path.isfile(srv.stop_file):
            os.remove(srv.stop_file)


if __name__ == "__main__":
    sys.exit(main())
