/* FreeMusic 前端 —— 原生 JS，无构建步骤 */
(() => {
  'use strict';

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const viewEl = $('#view');
  const audio = $('#audio');

  const S = {
    view: 'discover',
    favs: [],
    favSet: new Set(),
    backups: 0,
    chart: { kind: 'hot', sort: 'heat', data: null },
    charts: null,          // 榜单目录（/api/charts）
    chart2: null,          // 首页热歌榜 TOP10 预览
    rec: null,
    searchKw: '',
    searchData: null,
    lists: {},             // 页面内可播列表：{key: [{song...}]}
    pl: [], pi: -1,        // 当前播放队列
    cur: null,
    mode: localStorage.getItem('fm.mode') || 'loop',
    hist: [],              // 随机播放的历史（供“上一首”回溯）
    resolving: false,
    retry: {},             // mid -> 已换过几次音源
    rotating: 0,
  };

  const SRC_LABEL = { qq: 'QQ 官方', kuwo: '酷我', migu: '咪咕', bili: 'B站' };

  /* 播放模式：列表循环 → 单曲循环 → 随机播放 → 顺序播放 */
  const MODES = [
    { k: 'loop', name: '列表循环' },
    { k: 'one', name: '单曲循环' },
    { k: 'shuffle', name: '随机播放' },
    { k: 'seq', name: '顺序播放' },
  ];

  /* ------------------------------------------------------------------ */
  /* 基础工具                                                           */
  /* ------------------------------------------------------------------ */
  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts));
    let d;
    try { d = await r.json(); } catch (e) { throw new Error('服务返回异常'); }
    if (!r.ok || d.ok === false) throw new Error(d.msg || ('HTTP ' + r.status));
    return d;
  }

  function coverOf(song) {
    if (!song || !song.cover) return '';
    // 直连 CDN：省掉同源代理的连接占用，失败时由 onerror 回退到 /api/cover
    return String(song.cover).replace(/^http:/, 'https:');
  }

  function coverVia(song) {
    if (!song || !song.cover) return '';
    return '/api/cover?u=' + encodeURIComponent(song.cover);
  }

  function mmss(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
  }

  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  let toastTimer = 0;
  function toast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
  }

  function heartSVG() {
    return '<svg viewBox="0 0 24 24"><path d="M12 20s-7.5-4.7-7.5-9.4A4.1 4.1 0 0 1 12 7.6a4.1 4.1 0 0 1 7.5 3C19.5 15.3 12 20 12 20Z"/></svg>';
  }

  const COVER_ONERR = "if(this.dataset.rt){this.remove();return}this.dataset.rt=1;if(this.dataset.via){this.src=this.dataset.via;return}this.remove()";

  function coverBox(song, cls) {
    const u = coverOf(song);
    const v = coverVia(song);
    const img = u ? '<img src="' + u + '" data-via="' + esc(v) + '" loading="lazy" decoding="async" alt="" onerror="' + COVER_ONERR + '">' : '';
    return '<div class="' + cls + '"><span class="ph">♪</span>' + img + '</div>';
  }

  /* ------------------------------------------------------------------ */
  /* 渲染：通用片段                                                     */
  /* ------------------------------------------------------------------ */
  function heartBtn(song, cls) {
    const on = S.favSet.has(song.mid) ? ' on' : '';
    return '<button class="icon-btn heart' + (cls ? ' ' + cls : '') + on +
      '" data-fav="' + esc(song.mid) + '" title="收藏 / 取消收藏">' + heartSVG() + '</button>';
  }

  function vipTag(song) {
    return song && song.vip ? '<span class="vip-tag">VIP</span>' : '';
  }

  function fixIds(list) {
    (list || []).forEach(s => {
      if (!s.mid) s.mid = (s.source || 'x') + ':' + (s.cid || s.rid || s.bvid || ((s.name || '') + '|' + (s.artist || '')));
    });
    return list;
  }

  function rowHTML(song, i, list, extra) {
    const playing = S.cur && S.cur.mid && S.cur.mid === song.mid ? ' playing' : '';
    const rank = extra && extra.rank != null
      ? '<div class="rank' + (extra.rank <= 3 ? ' top' : '') + '">' + extra.rank + '</div>'
      : '<div class="rank">' + (i + 1) + '</div>';
    const heat = extra && extra.heat != null
      ? '<div class="heat">' + extra.heat.toFixed(0) +
        '<span class="heat-bar"><i style="width:' + Math.max(4, extra.heat) + '%"></i></span></div>'
      : '<div class="r-dur">' + (song.dur ? mmss(song.dur) : '—') + '</div>';
    return '<div class="row' + playing + '" data-list="' + list + '" data-i="' + i + '" data-mid="' + esc(song.mid) + '">' +
      rank +
      coverBox(song, 'r-cover') +
      '<div class="r-main"><div class="r-name">' + esc(song.name) + vipTag(song) + '</div>' +
        '<div class="r-artist">' + esc(song.artist) + srcTag(song) + '</div></div>' +
      '<div class="r-album">' + esc(song.album || '—') + '</div>' +
      (extra && extra.pubtime ? '<div class="r-dur">' + esc(extra.pubtime) + '</div>' : heat) +
      '<div class="r-act">' + heartBtn(song) +
        '<button class="icon-btn row-play" data-play="' + i + '" data-list="' + list + '" title="播放">' +
        '<svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z" fill="currentColor" stroke="none"/></svg></button>' +
        '<button class="icon-btn row-more" data-more="1" title="更多操作">⋯</button>' +
      '</div>' +
    '</div>';
  }

  function cardHTML(song, i, list) {
    const on = S.favSet.has(song.mid) ? ' on' : '';
    const playing = S.cur && S.cur.mid && S.cur.mid === song.mid ? ' playing' : '';
    return '<article class="card' + playing + '" data-list="' + list + '" data-i="' + i + '" data-mid="' + esc(song.mid) + '">' +
      coverBox(song, 'card-cover') +
      vipTag(song) +
      (song.vip ? '' : '') +
      '<button class="card-fav' + on + '" data-fav="' + esc(song.mid) + '" title="收藏">' + heartSVG() + '</button>' +
      '<button class="card-play" data-play="' + i + '" data-list="' + list + '" title="播放">' +
        '<svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z"/></svg></button>' +
      '<div class="card-name">' + esc(song.name) + '</div>' +
      '<div class="card-artist">' + esc(song.artist) + '</div>' +
      (song.reason ? '<span class="reason" title="' + esc(song.reason) + '">' + esc(song.reason) + '</span>' : '') +
    '</article>';
  }

  function skeletonCards(n) {
    return '<div class="rec-grid">' + Array.from({ length: n }, () =>
      '<div class="card" style="pointer-events:none"><div class="card-cover skel" style="border-radius:13px"></div>' +
      '<div class="skel" style="height:13px;margin:12px 2px 6px;width:70%"></div>' +
      '<div class="skel" style="height:11px;margin:0 2px;width:45%"></div></div>').join('') + '</div>';
  }

  function skeletonRows(n) {
    return '<div class="rows">' + Array.from({ length: n }, () =>
      '<div class="row" style="pointer-events:none"><div class="skel" style="height:12px;width:20px"></div>' +
      '<div class="r-cover skel"></div><div class="r-main"><div class="skel" style="height:13px;width:52%"></div>' +
      '<div class="skel" style="height:10px;width:30%;margin-top:7px"></div></div>' +
      '<div class="skel" style="height:10px;width:80%"></div><div class="skel" style="height:10px;width:40%"></div>' +
      '<div class="skel" style="height:10px;width:50%"></div></div>').join('') + '</div>';
  }

  /* ------------------------------------------------------------------ */
  /* 视图：发现                                                         */
  /* ------------------------------------------------------------------ */
  function heroHTML(rec) {
    const n = rec ? rec.items.length : 0;
    const personalized = rec && rec.personalized;
    return '<section class="sec"><div class="hero">' +
      '<div class="hero-copy">' +
        '<span class="hero-tag">' + (personalized ? 'FOR YOU · 基于你的收藏' : 'DAILY MIX · 今日推荐') + '</span>' +
        '<h1>把喜欢的歌，<em>放进自己的播放器</em></h1>' +
        '<p>' + (personalized
          ? '按你收藏过的歌手和曲目做了简单推荐，共 ' + n + ' 首；收藏得越多，推荐越贴近口味。'
          : '曲库与音频自动从多个公开音源匹配。收藏几首歌，这里就会变成你的专属推荐。') + '</p>' +
        '<div class="hero-btns">' +
          '<button class="btn-primary" id="heroPlay"><svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z"/></svg>播放推荐</button>' +
          '<button class="btn-ghost" data-goto="chart">浏览热歌榜</button>' +
        '</div>' +
      '</div>' +
      '<div class="hero-art"><div class="disc"></div>' +
        '<div class="hero-stat"><div><b>' + n + '</b> 首推荐</div><div><b>' + S.favs.length + '</b> 首收藏</div></div>' +
      '</div>' +
    '</div></section>';
  }

  function renderDiscover() {
    viewEl.innerHTML = heroHTML(S.rec) +
      '<section class="sec"><div class="sec-head"><h2>为你推荐</h2>' +
        '<p>' + (S.rec && S.rec.personalized ? '来自你收藏的歌手与曲风' : '先收藏几首，推荐会更懂你') + '</p>' +
        '<div class="spacer"></div><button class="link-btn" id="recRefresh">换一批 ↗</button></div>' +
        (S.rec ? '<div class="rec-grid" id="recGrid">' +
          S.rec.items.map((s, i) => cardHTML(s, i, 'rec')).join('') + '</div>' : skeletonCards(6)) +
      '</section>' +
      '<section class="sec"><div class="sec-head"><h2>热歌榜 TOP 10</h2>' +
        '<p>' + (S.chart2 ? esc(S.chart2.update_time) + ' 更新' : 'QQ 音乐站内热度') + '</p>' +
        '<div class="spacer"></div><button class="link-btn" data-goto="chart">查看完整榜单 →</button></div>' +
        (S.chart2 ? '<div class="rows">' +
          S.chart2.items.map((s, i) => rowHTML(s, i, 'hot', { rank: s.rank, heat: s.heat })).join('') + '</div>'
          : skeletonRows(5)) +
      '</section>';
    markPlaying();
    bindRows();
    keepV21();
  }

  async function loadDiscover() {
    renderDiscover();
    api('/api/recommend?limit=12').then(d => {
      S.rec = d.data;
      S.lists.rec = fixIds(d.data.items || []);
      if (S.view === 'discover') { renderDiscover(); }
    }).catch(e => toast('推荐加载失败：' + e.message));

    api('/api/hot?kind=hot&limit=10').then(d => {
      S.chart2 = d.data;
      S.lists.hot = fixIds(d.data.items || []);
      if (S.view === 'discover') { renderDiscover(); }
    }).catch(e => toast('榜单加载失败：' + e.message));
  }

  /* ------------------------------------------------------------------ */
  /* 视图：榜单                                                         */
  /* ------------------------------------------------------------------ */
  function renderChart() {
    const d = S.chart.data;
    const kind = S.chart.kind, sort = S.chart.sort;
    const cs = S.charts || [{ kind: 'hot', name: '热歌榜' }, { kind: 'new', name: '新歌榜' }];
    const tabs = '<div class="chip-row chart-tabs" style="margin-right:auto">' +
      cs.map(c =>
        '<button class="chip' + (kind === c.kind ? ' on' : '') + '" data-kind="' + esc(c.kind) +
        '" title="' + esc(c.sub || c.name) + '">' + esc(c.name) + '</button>').join('') +
      '</div>';
    const sorts = '<div class="chip-row">' +
      '<button class="chip' + (sort === 'heat' ? ' on' : '') + '" data-sort="heat">🔥 按热度</button>' +
      '<button class="chip' + (sort === 'latest' ? ' on' : '') + '" data-sort="latest">🕒 按更新时间</button>' +
      '</div>';

    let list;
    if (!d) list = skeletonRows(8);
    else if (!d.items.length) list = '<div class="empty"><div class="big">📭</div><p><b>榜单暂时没有数据</b></p><p>稍后点右侧刷新试试</p></div>';
    else list = '<div class="list-head"><span>排名</span><span></span><span>歌曲</span>' +
      '<span class="c-album">专辑</span><span>' + (sort === 'latest' ? '发行' : '热度') + '</span><span></span></div>' +
      '<div class="rows">' + d.items.map((s, i) =>
        rowHTML(s, i, 'chart', { rank: s.rank, heat: s.heat, pubtime: sort === 'latest' ? s.pubtime : null })).join('') + '</div>';

    viewEl.innerHTML = '<section class="sec">' +
      '<div class="sec-head"><h2>' + (d ? esc(d.name) : '榜单') + '</h2>' +
      '<p>' + (d ? esc(d.update_time) + ' 更新 · ' + esc(d.desc || '') : '正在读取…') + '</p></div>' +
      '<div class="chip-row" style="margin-bottom:16px">' + tabs + sorts + '</div>' +
      list + '</section>';
    if (d) S.lists.chart = d.items;
    markPlaying();
    bindRows();
  }

  async function loadChartList() {
    try {
      const d = await api('/api/charts');
      const arr = (d.data || []).filter(x => x && x.kind);
      if (arr.length) S.charts = arr;
    } catch (e) { /* 目录拿不到就用内置两档 */ }
    if (!S.charts) S.charts = [{ kind: 'hot', name: '热歌榜' }, { kind: 'new', name: '新歌榜' }];
    return S.charts;
  }

  async function loadChart() {
    S.chart.data = null;
    renderChart();
    const q = '/api/hot?kind=' + S.chart.kind + '&limit=60&sort=' + S.chart.sort;
    try {
      const d = await api(q);
      S.chart.data = d.data;
      if (S.view === 'chart') renderChart();
    } catch (e) {
      toast('榜单加载失败：' + e.message);
      S.chart.data = { name: '榜单', update_time: '', desc: '', items: [] };
      renderChart();
    }
  }

  /* ------------------------------------------------------------------ */
  /* 视图：收藏                                                         */
  /* ------------------------------------------------------------------ */
  function renderFav() {
    const items = S.favs;
    S.lists.fav = items;
    viewEl.innerHTML = '<section class="sec">' +
      '<div class="fav-hero"><div class="big-heart">' + heartSVG() + '</div>' +
        '<div><h1>我的收藏</h1><p>' + (items.length
          ? '共 ' + items.length + ' 首 · 点封面即可播放，右侧心形可取消收藏' +
            (S.backups ? ' · 已自动备份 ' + S.backups + ' 份' : '')
          : '还没有收藏。在榜单或搜索结果里点一下心形，就会出现在这里（收藏会自动备份，重启不会丢）') + '</p></div>' +
        '<div class="fav-actions">' +
        (items.length ? '<button class="btn-primary" id="favPlayAll">' +
          '<svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z"/></svg>播放全部</button>' : '') +
        '<a class="btn-ghost" id="favExport" href="/api/favorites/export" download ' +
          'title="把收藏导出成 JSON 文件存到本地">导出备份</a>' +
        '</div>' +
      '</div>' +
      (items.length
        ? '<div class="sec"><div class="rows">' + items.map((s, i) =>
            '<div class="row' + (S.cur && S.cur.mid && S.cur.mid === s.mid ? ' playing' : '') + '" data-list="fav" data-i="' + i + '" data-mid="' + esc(s.mid) + '">' +
            '<div class="rank">' + (i + 1) + '</div>' + coverBox(s, 'r-cover') +
            '<div class="r-main"><div class="r-name">' + esc(s.name) + vipTag(s) + '</div>' +
              '<div class="r-artist">' + esc(s.artist) + '</div></div>' +
            '<div class="r-album">' + esc(s.album || '—') + '</div>' +
            '<div class="r-dur">' + mmss(s.dur) + '</div>' +
            '<div class="r-act">' + heartBtn(s, 'on') +
              '<button class="icon-btn row-play" data-play="' + i + '" data-list="fav" title="播放">' +
              '<svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z" fill="currentColor" stroke="none"/></svg></button>' +
            '</div></div>').join('') + '</div></div>'
        : '<div class="empty" style="margin-top:22px"><div class="big">🤍</div>' +
          '<p><b>收藏夹是空的</b></p><p>去「榜单」或搜索里找一首，点心形收藏</p></div>') +
    '</section>';
    markPlaying();
    bindRows();
  }

  /* ------------------------------------------------------------------ */
  /* 视图：搜索                                                         */
  /* ------------------------------------------------------------------ */
  function renderSearch() {
    window.scrollTo(0, 0);
    const d = S.searchData;
    if (!d) {
      viewEl.innerHTML = '<section class="sec">' + skeletonRows(6) + '</section>';
      return;
    }
    const items = d.items || [];
    const src = d.sources || {};
    const srcTxt = ['qq', 'migu', 'kuwo'].filter(k => src[k])
      .map(k => ({ qq: 'QQ', migu: '咪咕', kuwo: '酷我' }[k] + ' ' + src[k])).join(' · ');
    S.lists.search = fixIds(items);
    viewEl.innerHTML = '<section class="sec">' +
      '<div class="sec-head"><h2>搜索「' + esc(S.searchKw) + '」</h2><p>共 ' + items.length + ' 条结果' +
        (srcTxt ? ' · 来自 ' + srcTxt : '') + '</p>' +
        '<div class="spacer"></div><button class="link-btn" data-goto="discover">返回首页 ↗</button></div>' +
      (items.length
        ? '<div class="list-head"><span></span><span></span><span>歌曲</span><span class="c-album">专辑</span><span>时长</span><span></span></div>' +
          '<div class="rows">' + items.map((s, i) => rowHTML(s, i, 'search')).join('') + '</div>'
        : '<div class="empty"><div class="big">🔍</div><p><b>没有找到「' + esc(S.searchKw) + '」</b></p>' +
          '<p>换个关键词，或者点下面重新搜一次</p>' +
          '<button class="btn-ghost" data-retrysearch="1">重新搜索</button></div>') +
    '</section>';
    markPlaying();
    bindRows();
  }

  async function doSearch(kw, silentHash) {
    kw = (kw || '').trim();
    if (!kw) return;
    S.searchKw = kw;
    S.view = 'search';
    S.searchData = null;
    syncRail();
    if (!silentHash) setHash('#/search/' + encodeURIComponent(kw));
    renderSearch();
    try {
      let d = await api('/api/search?kw=' + encodeURIComponent(kw) + '&n=30');
      if ((!d.data || !d.data.length) && !silentHash) {
        await new Promise(r => setTimeout(r, 420));
        d = await api('/api/search?kw=' + encodeURIComponent(kw) + '&n=30&r=' + Date.now());
      }
      S.searchData = { items: d.data || [], sources: d.sources || {} };
      if (S.view === 'search' && S.searchKw === kw) renderSearch();
    } catch (e) {
      S.searchData = { items: [], sources: {} };
      renderSearch();
      toast('搜索失败：' + e.message);
    }
  }

  /* ------------------------------------------------------------------ */
  /* 播放                                                               */
  /* ------------------------------------------------------------------ */
  function setBadge(text, tone) {
    const b = $('#srcBadge');
    if (!text) { b.hidden = true; return; }
    b.hidden = false;
    b.textContent = text;
    b.style.color = tone === 'warn' ? '#ffd76a' : '';
    b.style.borderColor = tone === 'warn' ? 'rgba(255,215,106,.4)' : '';
  }

  /* ------------------------------------------------------------------ */
  /* 歌词                                                               */
  /* ------------------------------------------------------------------ */
  const LY = { open: false, key: '', lines: [], idx: -1, req: 0, source: '' };
  const LY_SRC = { qq: 'QQ音乐', netease: '网易云音乐', migu: '咪咕音乐', lrclib: 'LRCLIB', kugou: '酷狗音乐' };

  function lyricTip(text) {
    $('#lyricTip').textContent = text;
  }

  function lyricSrcTip() {
    lyricTip(LY.source ? ('歌词来源：' + (LY_SRC[LY.source] || LY.source) +
      '　·　L 或 Esc 关闭，点击任意歌词可跳转') : '点击任意歌词可跳转到那句');
  }

  function lyricMsg(text) {
    const box = $('#lyricLines');
    box.innerHTML = '<div class="lyric-empty">' + esc(text) + '</div>';
    box.style.transform = 'translateY(0px)';
  }

  function renderLyric() {
    const box = $('#lyricLines');
    LY.idx = -1;
    if (!LY.lines.length) { lyricMsg('这首歌暂时没有歌词'); return; }
    box.innerHTML = LY.lines.map((l, i) =>
      '<p class="lyric-line" data-li="' + i + '">' + esc(l.s) +
      (l.tr ? '<span class="tr">' + esc(l.tr) + '</span>' : '') + '</p>').join('');
    syncLyric(audio.currentTime || 0, true);
  }

  function syncLyric(t, force) {
    if (!LY.lines.length) return;
    let lo = 0, hi = LY.lines.length - 1, idx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (LY.lines[mid].t <= t + 0.15) { idx = mid; lo = mid + 1; } else { hi = mid - 1; }
    }
    if (idx === LY.idx && !force) return;
    LY.idx = idx;
    const box = $('#lyricLines');
    const nodes = box.children;
    for (let i = 0; i < nodes.length; i++) nodes[i].classList.toggle('act', i === idx);
    if (idx < 0) { box.style.transform = 'translateY(0px)'; return; }
    const el = nodes[idx];
    if (!el) return;
    const offset = el.offsetTop + el.offsetHeight / 2;
    box.style.transform = 'translateY(' + Math.round(-offset) + 'px)';
  }

  async function loadLyric(song) {
    if (LY.open && song) {
      $('#lyricTitle').textContent = song.name || '';
      $('#lyricArtist').textContent = song.artist || '';
    }
    if (!song) { LY.key = ''; LY.lines = []; if (LY.open) lyricMsg('这首歌暂时没有歌词'); return; }
    const key = String(song.mid || ((song.name || '') + '|' + (song.artist || '')));
    if (LY.key === key && LY.lines.length) return;
    const my = ++LY.req;
    LY.key = key;
    LY.lines = [];
    LY.source = '';
    if (LY.open) { lyricMsg('歌词加载中…'); lyricTip('歌词加载中…'); }
    try {
      const qs = new URLSearchParams({
        mid: song.mid || '', name: song.name || '', artist: song.artist || '',
        dur: String(Math.round(song.dur || 0)),
      });
      const d = await api('/api/lyric?' + qs.toString());
      if (my !== LY.req) return;                        // 期间又切歌了
      LY.lines = (d && d.ok && d.lines) ? d.lines : [];
      LY.source = (d && d.source) || '';
      if (LY.open) { renderLyric(); if (LY.lines.length) lyricSrcTip(); }
    } catch (e) {
      if (my === LY.req) {
        LY.lines = [];
        if (LY.open) { lyricMsg('歌词加载失败，稍后再试'); lyricTip('歌词加载失败'); }
      }
    }
  }

  function toggleLyric(force) {
    const on = force === undefined ? !LY.open : !!force;
    if (on === LY.open) return;
    LY.open = on;
    const el = $('#lyric');
    $('#btnLyric').classList.toggle('on', on);
    if (on) {
      el.hidden = false;
      requestAnimationFrame(() => el.classList.add('on'));
      if (S.cur) { $('#lyricTitle').textContent = S.cur.name || ''; $('#lyricArtist').textContent = S.cur.artist || ''; }
      if (LY.lines.length) { renderLyric(); lyricSrcTip(); }
      else if (S.cur) loadLyric(S.cur);
      else lyricMsg('先放一首歌，歌词会在这里滚动');
    } else {
      el.classList.remove('on');
      setTimeout(() => { if (!LY.open) el.hidden = true; }, 300);
    }
  }

  function paintNow(song) {
    $('#npTitle').textContent = song ? song.name : '还没开始播放';
    $('#npSub').textContent = song ? (song.artist || '未知歌手') : '从榜单挑一首，或直接搜索';
    const cov = $('#npCover');
    const u = coverOf(song);
    const v = coverVia(song);
    cov.innerHTML = (u ? '<img src="' + u + '" data-via="' + esc(v) + '" alt="" onerror="' + COVER_ONERR + '">' : '') + '<span>♪</span>';
    const favBtn = $('#npFav');
    favBtn.classList.toggle('on', !!(song && S.favSet.has(song.mid)));
    favBtn.dataset.fav = song ? song.mid : '';
    document.title = song ? (song.name + ' · ' + (song.artist || '') + ' - 免费音乐台') : '免费音乐台 · FreeMusic';
    loadLyric(song);
  }

  let playSeq = 0;        // 每次切歌自增；旧请求回来后对不上号就直接丢弃
  let playAbort = null;   // 正在进行的 /api/resolve 请求，切歌时中止

  async function playAt(listKey, i) {
    const list = S.lists[listKey];
    if (!list || !list[i]) { toast('内容还在加载，稍等一下再点'); return; }
    const seq = ++playSeq;
    if (playAbort) { try { playAbort.abort(); } catch (e) { /* 忽略 */ } }
    playAbort = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    S.plKey = listKey;
    S.pl = list;
    S.pi = i;
    const song = list[i];
    S.cur = song;
    paintNow(song);
    markPlaying();
    setBadge('解析中…', 'warn');
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    $('#btnPlay').classList.remove('playing');
    S.resolving = true;

    try {
      const qs = new URLSearchParams({
        mid: song.mid || '', name: song.name || '', artist: song.artist || '',
        dur: String(song.dur || 0), album: song.album || '',
        skip: String(S.retry[song.mid] || 0),
        prefer: S.quality || 'auto',
      });
      const d = await api('/api/resolve?' + qs.toString(), playAbort ? { signal: playAbort.signal } : undefined);
      if (seq !== playSeq || !S.cur || S.cur.mid !== song.mid) return;   // 解析期间切歌了
      S.curSeq = seq;
      audio.src = d.url;
      const label = (SRC_LABEL[d.source] || d.source) + (d.quality ? ' · ' + d.quality : '');
      setBadge(label);
      if (d.note) toast(d.note);
      if (d.label) $('#npSub').textContent = (song.artist || '') + '　|　匹配：' + d.label.slice(0, 46);
      afterPlay(song);
      try {
        await audio.play();
      } catch (e) {
        if (seq !== playSeq) return;
        $('#btnPlay').classList.remove('playing');
        setBadge(label + ' · 待点击播放', 'warn');
        toast('浏览器阻止了自动播放，点一下播放键');
      }
    } catch (e) {
      if (seq !== playSeq) return;      // 已被切歌或主动中止：静默放弃，不污染新歌的状态
      setBadge('无可用音源', 'warn');
      toast('「' + song.name + '」暂时没找到可用音源');
    } finally {
      if (seq === playSeq) S.resolving = false;
    }
  }

  function modeInfo() {
    return MODES.find(m => m.k === S.mode) || MODES[0];
  }

  function applyMode() {
    const btn = $('#btnMode');
    if (!btn) return;
    const m = modeInfo();
    btn.dataset.mode = m.k;
    btn.title = '播放模式：' + m.name + '（点击切换，快捷键 S）';
    audio.loop = (m.k === 'one');
    localStorage.setItem('fm.mode', m.k);
  }

  function cycleMode() {
    const i = MODES.findIndex(m => m.k === S.mode);
    S.mode = MODES[(i + 1) % MODES.length].k;
    if (S.mode === 'shuffle') S.hist = S.pi >= 0 ? [S.pi] : [];
    applyMode();
    toast('播放模式：' + modeInfo().name);
  }

  function randIndex() {
    const n = S.pl.length;
    if (n <= 1) return 0;
    let i = S.pi;
    for (let guard = 0; guard < 20 && i === S.pi; guard++) {
      i = Math.floor(Math.random() * n);
    }
    return i === S.pi ? (S.pi + 1) % n : i;
  }

  function next(delta, auto) {
    if (!S.pl.length) return false;
    const n = S.pl.length;

    // 单曲循环：自动播完就地重播（audio.loop 已兜底，这里再保险一次）
    if (S.mode === 'one' && auto) {
      audio.currentTime = 0;
      audio.play().catch(() => {});
      return true;
    }

    let i;
    if (S.mode === 'shuffle') {
      if (delta < 0 && S.hist.length) {
        i = S.hist.pop();
      } else {
        i = randIndex();
        S.hist.push(S.pi);
        if (S.hist.length > 80) S.hist.shift();
      }
    } else {
      i = S.pi + delta;
      if (i < 0 || i >= n) {
        if (S.mode === 'seq') {
          if (auto) { setBadge('已播完', 'warn'); toast('列表播放完了'); }
          else toast(delta < 0 ? '已经是第一首了' : '已经是最后一首了');
          return false;
        }
        i = (i + n) % n;        // 列表循环
      }
    }

    S.pi = i;
    S.cur = S.pl[i];
    const key = findListKey(S.pl);
    const hit = S.lists[key] ? S.lists[key].findIndex(x => x.mid === S.pl[i].mid) : -1;
    playAt(key, hit >= 0 ? hit : i);
    return true;
  }

  function findListKey(list) {
    for (const k of Object.keys(S.lists)) {
      if (S.lists[k] === list) return k;
      if (S.lists[k] && S.lists[k].length === list.length &&
          S.lists[k].every((x, idx) => x.mid === list[idx].mid)) return k;
    }
    return Object.keys(S.lists)[0] || 'chart';
  }

  function togglePlay() {
    if (!audio.src) {
      if (S.pl.length) playAt(findListKey(S.pl), Math.max(0, S.pi));
      else if (S.lists.rec && S.lists.rec.length) playAt('rec', 0);
      return;
    }
    if (audio.paused) { audio.play().catch(() => {}); $('#btnPlay').classList.add('playing'); }
    else { audio.pause(); $('#btnPlay').classList.remove('playing'); }
  }

  function markPlaying() {
    $$('.row[data-mid], .card[data-mid]').forEach(el => {
      el.classList.toggle('playing', !!(S.cur && el.dataset.mid === S.cur.mid));
    });
  }

  function syncRail() {
    $$('.rail-btn').forEach(b => b.classList.toggle('on', b.dataset.view === S.view));
  }

  /* ------------------------------------------------------------------ */
  /* 收藏                                                               */
  /* ------------------------------------------------------------------ */
  function findSong(mid) {
    if (S.cur && S.cur.mid === mid) return S.cur;
    for (const k of Object.keys(S.lists)) {
      const hit = (S.lists[k] || []).find(x => x.mid === mid);
      if (hit) return hit;
    }
    return (S.favs || []).find(x => x.mid === mid);
  }

  async function toggleFav(mid) {
    const song = findSong(mid);
    if (!song) return;
    const adding = !S.favSet.has(mid);
    try {
      const d = await api('/api/favorite', {
        method: 'POST',
        body: JSON.stringify({
          action: adding ? 'add' : 'remove',
          song: {
            mid: song.mid, name: song.name, artist: song.artist, album: song.album,
            dur: song.dur, cover: song.cover, vip: song.vip,
          },
        }),
      });
      S.favs = d.data;
      S.favSet = new Set(S.favs.map(x => x.mid));
      if (d.backups !== undefined) S.backups = d.backups;
      $$('[data-fav="' + mid + '"]').forEach(b => {
        b.classList.toggle('on', adding);
        if (adding) b.classList.add('pulse');
        setTimeout(() => b.classList.remove('pulse'), 400);
      });
      $('#npFav').classList.toggle('on', !!(S.cur && S.favSet.has(S.cur.mid)));
      toast(adding ? '已收藏「' + song.name + '」' : '已取消收藏');
      if (S.view === 'fav') renderFav();
      if (S.view === 'discover' && adding) loadDiscover();   // 推荐跟着收藏走
    } catch (e) {
      toast('收藏失败：' + e.message);
    }
  }

  /* ------------------------------------------------------------------ */
  /* 事件绑定                                                           */
  /* ------------------------------------------------------------------ */
  function bindRows() {
    // 行 / 卡片：点击播放；心形单独处理
    $$('[data-list][data-i]').forEach(el => {
      el.addEventListener('click', ev => {
        if (ev.target.closest('[data-fav]') || ev.target.closest('[data-more]')) return;
        const key = el.dataset.list;
        const i = Number(el.dataset.i);
        playAt(key, i);
      });
    });
  }

  document.addEventListener('click', ev => {
    const fav = ev.target.closest('[data-fav]');
    if (fav && fav.dataset.fav) { ev.stopPropagation(); toggleFav(fav.dataset.fav); return; }
    const goto = ev.target.closest('[data-goto]');
    if (goto) { ev.preventDefault(); switchView(goto.dataset.goto); }
  });

  viewEl.addEventListener('click', ev => {
    const playBtn = ev.target.closest('[data-play]');
    if (playBtn) {
      ev.stopPropagation();
      playAt(playBtn.dataset.list, Number(playBtn.dataset.play));
    }
  });

  $('#btnPlay').onclick = togglePlay;
  $('#btnPrev').onclick = () => next(-1);
  $('#btnNext').onclick = () => next(1);
  $('#npFav').onclick = () => { if (S.cur) toggleFav(S.cur.mid); };

  $('#seek').oninput = e => {
    if (audio.duration) audio.currentTime = audio.duration * (Number(e.target.value) / 1000);
  };
  audio.addEventListener('timeupdate', () => {
    const d = audio.duration || 0;
    $('#tCur').textContent = mmss(audio.currentTime);
    if (d) {
      $('#tDur').textContent = mmss(d);
      $('#seek').value = String(Math.round(audio.currentTime / d * 1000));
    }
    if (LY.open) syncLyric(audio.currentTime);
  });
  audio.addEventListener('loadedmetadata', () => {
    $('#tDur').textContent = mmss(audio.duration);
  });
  audio.addEventListener('ended', () => next(1, true));
  audio.addEventListener('pause', () => $('#btnPlay').classList.remove('playing'));
  audio.addEventListener('play', () => { $('#btnPlay').classList.add('playing'); if (S.cur) S.retry[S.cur.mid] = 0; });
  audio.addEventListener('error', () => {
    if (!audio.currentSrc) return;
    if (S.curSeq !== playSeq) return;            // 旧音源残留的 error，忽略
    const song = S.cur;
    if (!song) return;
    const mid = song.mid;
    const tries = (S.retry[mid] || 0) + 1;
    S.retry[mid] = tries;
    $('#btnPlay').classList.remove('playing');
    if (tries <= 5) {
      setBadge('换源重试…', 'warn');
      toast('「' + (song.name || '') + '」加载失败，自动换个音源（第 ' + tries + ' 次）');
      const key = S.plKey, idx = S.pi;
      setTimeout(() => {
        if (S.cur && S.cur.mid === mid) playAt(key, idx);
      }, 350);
    } else {
      S.retry[mid] = 0;
      setBadge('加载失败', 'warn');
      toast('几个音源都加载失败了，换一首试试');
    }
  });

  const vol = $('#vol');
  const savedVol = Number(localStorage.getItem('fm.vol') || 80);
  vol.value = String(savedVol);
  audio.volume = savedVol / 100;
  vol.oninput = () => {
    audio.volume = Number(vol.value) / 100;
    audio.muted = false;
    localStorage.setItem('fm.vol', vol.value);
  };
  $('#btnMute').onclick = () => { audio.muted = !audio.muted; };

  const kwEl = $('#kw');
  let searchTimer = 0;
  kwEl.addEventListener('input', () => {
    clearTimeout(searchTimer);
    const v = kwEl.value.trim();
    if (v.length >= 2) searchTimer = setTimeout(() => doSearch(v), 520);
  });
  kwEl.addEventListener('keydown', e => {
    if (e.key === 'Enter') { clearTimeout(searchTimer); hideSug(); kwEl.blur(); doSearch(kwEl.value); }
    if (e.key === 'Escape') { kwEl.blur(); }
  });

  document.addEventListener('keydown', e => {
    const typing = /INPUT|TEXTAREA/.test(document.activeElement.tagName);
    if (e.key === '/' && !typing) { e.preventDefault(); kwEl.focus(); return; }
    if (e.key === 'Escape' && LY.open) { toggleLyric(false); return; }
    if (typing) return;
    if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
    else if (e.key.toLowerCase() === 'n') next(1);
    else if (e.key.toLowerCase() === 'p') next(-1);
    else if (e.key.toLowerCase() === 'l') toggleLyric();
    else if (e.key.toLowerCase() === 's') cycleMode();
    else if (e.key.toLowerCase() === 'q') toggleQueue();
    else if (e.key === 'ArrowRight' && audio.duration) audio.currentTime = Math.min(audio.duration, audio.currentTime + 5);
    else if (e.key === 'ArrowLeft' && audio.duration) audio.currentTime = Math.max(0, audio.currentTime - 5);
  });

  $('#btnMode').onclick = () => cycleMode();
  $('#btnLyric').onclick = () => toggleLyric();
  $('#lyricClose').onclick = () => toggleLyric(false);
  $('#lyricLines').addEventListener('click', ev => {
    const p = ev.target.closest('.lyric-line');
    if (!p) return;
    const l = LY.lines[Number(p.dataset.li)];
    if (!l) return;
    audio.currentTime = Math.max(0, l.t);
    if (audio.paused) audio.play().catch(() => {});
  });

  /* 榜单/收藏/搜索交互（事件委托，渲染后可复用） */
  document.addEventListener('click', ev => {
    const kind = ev.target.closest('[data-kind]');
    if (kind) { S.chart.kind = kind.dataset.kind; loadChart(); return; }
    const sort = ev.target.closest('[data-sort]');
    if (sort) { S.chart.sort = sort.dataset.sort; loadChart(); }
  });

  /* 首页按钮 */
  function rotateRec() {
    if (S.view !== 'discover') { switchView('discover'); }
    S.rotating += 1;
    if (S.lists.rec && S.lists.rec.length > 1) {
      const n = S.rotating % S.lists.rec.length;
      S.lists.rec = S.lists.rec.slice(n).concat(S.lists.rec.slice(0, n));
      if (S.rec) S.rec.items = S.lists.rec;
      renderDiscover();
      toast('换了一批推荐');
    } else loadDiscover();
  }

  document.addEventListener('click', ev => {
    if (ev.target.closest('#heroPlay')) {
      if (S.lists.rec && S.lists.rec.length) playAt('rec', 0);
      else toast('推荐还在加载…');
    }
    if (ev.target.closest('#recRefresh') || ev.target.closest('#btnDaily')) rotateRec();
    if (ev.target.closest('#favPlayAll')) {
      if (S.lists.fav && S.lists.fav.length) playAt('fav', 0);
    }
  });

  /* ------------------------------------------------------------------ */
  /* 路由                                                               */
  /* ------------------------------------------------------------------ */
  function setHash(h) {
    if (location.hash === h) return;
    try { history.replaceState(null, '', location.pathname + location.search + h); }
    catch (e) { location.hash = h; }
  }

  function hashOf(v) {
    if (v === 'chart') return '#/chart';
    if (v === 'fav') return '#/fav';
    if (v === 'library') return '#/library';
    if (v === 'history') return '#/history';
    if (v === 'playlist') return '#/playlist/' + encodeURIComponent(S.plId || '');
    if (v === 'diss') return '#/diss/' + encodeURIComponent(S.dissId || '');
    if (v === 'singer') return '#/singer/' + encodeURIComponent(S.sgMid || '') + '/' + encodeURIComponent(S.sgName || '');
    if (v === 'search' && S.searchKw) return '#/search/' + encodeURIComponent(S.searchKw);
    return '#/';
  }

  function switchView(v) {
    try { hideSug(); } catch (e) {}
    if (S.view === v && v !== 'search') { }
    S.view = v;
    syncRail();
    setHash(hashOf(v));
    if (v === 'discover') loadDiscover();
    else if (v === 'chart') {
      if (!S.charts) loadChartList().then(() => { if (S.view === 'chart') renderChart(); });
      loadChart();
    }
    else if (v === 'fav') renderFav();
    else if (v === 'library') { loadLibrary().then(() => { renderLibrary(); mountStats(); }); }
    else if (v === 'diss') { renderDiss(S.dissId); }
    else if (v === 'history') { loadLibrary().then(renderHistoryView); }
    else if (v === 'singer') { if (S.sgName || S.sgMid) openSinger(S.sgMid, S.sgName); }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  $$('.rail-btn').forEach(b => b.addEventListener('click', () => switchView(b.dataset.view)));
  $('.logo').addEventListener('click', e => { e.preventDefault(); switchView('discover'); });

  /* ------------------------------------------------------------------ */
  /* 启动                                                               */
  /* ------------------------------------------------------------------ */
  function routeFromHash() {
    const h = (location.hash || '').replace(/^#\/?/, '');
    if (h === 'chart') return switchView('chart');
    if (h === 'fav') return switchView('fav');
    if (h === 'library') return switchView('library');
    if (h === 'history') return switchView('history');
    if (h.startsWith('diss/')) return openDiss(decodeURIComponent(h.slice(5)));
    if (h.startsWith('playlist/')) return openPlaylist(decodeURIComponent(h.slice(9)));
    if (h.startsWith('singer/')) {
      const p = h.slice(7).split('/');
      return openSinger(decodeURIComponent(p[0] || ''), decodeURIComponent(p[1] || ''));
    }
    if (h.startsWith('search/')) return doSearch(decodeURIComponent(h.slice(7)), true);
    return switchView('discover');
  }

  async function boot() {
    syncRail();
    applyMode();
    bindV2();
    bindV21();
    bindV22();
    try {
      const d = await api('/api/favorites');
      S.favs = d.data || [];
      S.favSet = new Set(S.favs.map(x => x.mid));
      S.backups = d.backups || 0;
    } catch (e) { /* 收藏接口异常不影响听歌 */ }
    routeFromHash();
    window.addEventListener('hashchange', routeFromHash);
  }

  /* ================================================================== */
  /* v2.0：播放队列 / 歌单 / 最近播放 / 音质 / 睡眠定时 / 更多菜单        */
  /* ================================================================== */

  const QUALITY = [
    { k: 'auto', name: '自动', tip: '自动匹配当前最好用的音质' },
    { k: 'high', name: '高品质优先', tip: '优先 320k 高码率，失败再降级' },
    { k: 'low', name: '省流量', tip: '优先 128k，文件更小' },
  ];
  S.quality = localStorage.getItem('fm.q') || 'auto';
  S.lib = { playlists: [], history: [] };
  S.libTab = 'pl';
  S.plKey = '';
  S.sleepEnd = 0;

  function emptyBox(icon, title, sub) {
    return '<div class="empty"><div class="big">' + icon + '</div><p><b>' + title + '</b></p>' +
      (sub ? '<p>' + sub + '</p>' : '') + '</div>';
  }

  function pick(s) {
    s = s || {};
    return {
      mid: s.mid || '', name: s.name || '', artist: s.artist || '', album: s.album || '',
      dur: Number(s.dur || 0), cover: s.cover || '', vip: s.vip || 0,
    };
  }

  /* ---------------- 音质 ---------------- */
  function applyQuality() {
    const b = $('#btnQuality');
    if (!b) return;
    const q = QUALITY.find(x => x.k === S.quality) || QUALITY[0];
    b.textContent = q.k === 'auto' ? '自动' : (q.k === 'high' ? '高质' : '省流');
    b.title = '音质偏好：' + q.name + '（' + q.tip + '），点击切换';
    b.dataset.q = q.k;
  }

  function cycleQuality() {
    const i = QUALITY.findIndex(x => x.k === S.quality);
    S.quality = QUALITY[(i + 1) % QUALITY.length].k;
    localStorage.setItem('fm.q', S.quality);
    applyQuality();
    toast('音质偏好：' + (QUALITY.find(x => x.k === S.quality) || QUALITY[0]).name);
  }

  /* ---------------- 播放队列 ---------------- */
  function renderQueue() {
    const body = $('#drBody');
    if (!body) return;
    const n = S.pl.length;
    const cnt = $('#drCount');
    if (cnt) cnt.textContent = n + ' 首';
    const qb = $('#qBadge');
    if (qb) { qb.textContent = n > 9 ? '9+' : String(n); qb.hidden = !n; }
    if (!n) {
      const hist = (S.lib.history || []).slice(0, 12);
      body.innerHTML = '<div class="dr-empty"><b>队列还是空的</b>' +
        '<p>从榜单、搜索或歌单里点一首，它就会出现在这里。</p></div>' +
        (hist.length ? '<div class="dr-sub">最近播放</div>' + hist.map((s, i) =>
          '<div class="dr-row" data-hi="' + i + '">' + coverBox(s, 'dr-cover') +
          '<div class="dr-main"><div class="dr-name">' + esc(s.name) + '</div>' +
          '<div class="dr-artist">' + esc(s.artist) + '</div></div></div>').join('') : '');
      return;
    }
    body.innerHTML = S.pl.map((s, i) => {
      const on = S.cur && S.cur.mid && S.cur.mid === s.mid ? ' on' : '';
      return '<div class="dr-row' + on + '" data-qi="' + i + '">' +
        '<span class="dr-i">' + (i + 1) + '</span>' + coverBox(s, 'dr-cover') +
        '<div class="dr-main"><div class="dr-name">' + esc(s.name) + '</div>' +
        '<div class="dr-artist">' + esc(s.artist) + '</div></div>' +
        '<span class="dr-dur">' + mmss(s.dur) + '</span>' +
        '<button class="icon-btn dr-x" data-qdel="' + i + '" title="移出队列">×</button></div>';
    }).join('');
  }

  function toggleQueue(force) {
    const d = $('#drawer'), sc = $('#scrim');
    if (!d) return;
    const open = force === undefined ? d.hidden : !!force;
    if (open) {
      renderQueue();
      d.hidden = false; sc.hidden = false;
      requestAnimationFrame(() => { d.classList.add('on'); sc.classList.add('on'); });
    } else {
      d.classList.remove('on'); sc.classList.remove('on');
      setTimeout(() => { d.hidden = true; sc.hidden = true; }, 220);
    }
  }

  function removeQueueItem(i) {
    if (i < 0 || i >= S.pl.length) return;
    S.pl.splice(i, 1);
    if (i < S.pi) S.pi -= 1;
    renderQueue();
    toast('已移出队列');
  }

  function clearQueue() {
    if (!S.pl.length) return;
    S.pl.length = 0;
    S.pi = -1;
    renderQueue();
    toast('队列已清空，当前播放不受影响');
  }

  function playNextIn(song) {
    const item = pick(song);
    if (!S.pl.length) { playSingle(item); return; }
    let base = S.pi;
    const dup = S.pl.findIndex(s => s.mid === item.mid);
    if (dup >= 0) {
      if (dup === S.pi + 1 && dup <= S.pl.length - 1) { toast('这首已经在下一首了'); return; }
      S.pl.splice(dup, 1);
      if (dup < S.pi) base -= 1;
    }
    const at = Math.min(S.pl.length, Math.max(0, base + 1));
    S.pl.splice(at, 0, item);
    renderQueue();
    toast('已插入到下一首：' + item.name);
  }

  function playSingle(song) {
    const item = pick(song);
    S.lists.tmp = [item];
    playAt('tmp', 0);
  }

  /* ---------------- 歌单 / 历史 ---------------- */
  async function loadLibrary() {
    try {
      const d = await api('/api/library');
      if (d && d.data) S.lib = d.data;
    } catch (e) { /* 库接口异常不影响听歌 */ }
  }

  async function libPost(payload) {
    const d = await api('/api/playlist', { method: 'POST', body: JSON.stringify(payload) });
    if (d && d.data) S.lib = d.data;
    return d;
  }

  function renderLibrary() {
    const pls = S.lib.playlists || [];
    const hist = S.lib.history || [];
    const tabs = '<div class="chip-row" style="margin-bottom:18px">' +
      '<button class="chip' + (S.libTab === 'pl' ? ' on' : '') + '" data-libtab="pl">我的歌单 · ' + pls.length + '</button>' +
      '<button class="chip' + (S.libTab === 'hist' ? ' on' : '') + '" data-libtab="hist">最近播放 · ' + hist.length + '</button>' +
      '</div>';
    let body;
    if (S.libTab === 'hist') {
      S.lists.hist = hist.slice();
      body = hist.length
        ? '<div class="rows">' + hist.map((s, i) => rowHTML(s, i, 'hist')).join('') + '</div>'
        : emptyBox('🕘', '还没有播放记录', '听过的歌会自动留在这里，最多 60 首');
    } else {
      body = '<div class="pl-grid">' +
        pls.map(p => '<article class="pl-card" data-plid="' + esc(p.id) + '">' +
          '<div class="pl-cover">' +
          (p.cover ? '<img src="' + coverOf(p) + '" data-via="' + esc(coverVia(p)) + '" loading="lazy" alt="" onerror="' + COVER_ONERR + '">' : '<span>♫</span>') +
          '<i class="pl-count">' + p.count + ' 首</i></div>' +
          '<div class="pl-name">' + esc(p.name) + '</div></article>').join('') +
        '<article class="pl-card new" id="plNew"><div class="pl-cover"><span>＋</span></div>' +
        '<div class="pl-name">新建歌单</div></article></div>' +
        (pls.length ? '<p class="hint">任意歌曲行尾点「⋯」→ 添加到歌单，就能收进来。</p>'
          : '<p class="hint">歌单用来放反复想听的歌，点右上角「新建歌单」开始。</p>');
    }
    viewEl.innerHTML = '<section class="sec"><div class="sec-head"><h2>音乐库</h2>' +
      '<p>歌单和最近播放都保存在本地，重启不丢</p></div>' + tabs + body + '</section>';
    markPlaying();
    bindRows();
  }

  function renderPlaylist(id) {
    const p = (S.lib.playlists || []).find(x => x.id === id);
    if (!p) { toast('歌单不存在'); switchView('library'); return; }
    S.plId = id;
    const songs = p.songs || [];
    S.lists['pl:' + id] = songs;
    viewEl.innerHTML = '<section class="sec">' +
      '<div class="sec-head"><h2>' + esc(p.name) + '</h2>' +
      '<p>' + songs.length + ' 首 · 本地歌单</p><div class="spacer"></div>' +
      (songs.length ? '<button class="btn-primary" data-plplay="' + esc(id) + '" style="height:42px">播放全部</button>' : '') +
      '<button class="link-btn" data-plrename="' + esc(id) + '">重命名</button>' +
      '<button class="link-btn danger" data-pldel="' + esc(id) + '">删除歌单</button></div>' +
      (songs.length
        ? '<div class="rows">' + songs.map((s, i) => rowHTML(s, i, 'pl:' + id)).join('') + '</div>'
        : emptyBox('🎵', '这个歌单还是空的', '在歌曲行尾点「⋯ → 添加到歌单」')) + '</section>';
    markPlaying();
    bindRows();
  }

  function renderHistoryView() {
    const hist = S.lib.history || [];
    S.lists.hist = hist.slice();
    viewEl.innerHTML = '<section class="sec"><div class="sec-head"><h2>最近播放</h2>' +
      '<p>' + hist.length + ' 首 · 只保存在本地</p><div class="spacer"></div>' +
      (hist.length ? '<button class="btn-primary" id="histPlayAll" style="height:42px">从头播放</button>' : '') +
      '</div>' +
      (hist.length
        ? '<div class="rows">' + hist.map((s, i) => rowHTML(s, i, 'hist')).join('') + '</div>'
        : emptyBox('🕘', '还没有播放记录', '听过的歌会自动留在这里，最多 60 首')) + '</section>';
    markPlaying();
    bindRows();
  }

  /* ---------------- 更多菜单 ---------------- */
  let ctxSong = null;

  function ctxAt(el, x, y) {
    el.hidden = false;
    const w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(8, Math.min(x, window.innerWidth - w - 12)) + 'px';
    el.style.top = Math.max(8, Math.min(y, window.innerHeight - h - 12)) + 'px';
  }

  function closeCtx() {
    const el = $('#ctx');
    if (el) el.hidden = true;
  }

  function openCtx(x, y, song) {
    ctxSong = song;
    const el = $('#ctx');
    const inQueue = S.pl.some(s => s.mid === song.mid);
    const faved = S.favSet.has(song.mid);
    el.innerHTML =
      '<div class="ctx-title">' + esc(song.name) + '</div>' +
      '<button class="ctx-i" data-cx="play">立即播放</button>' +
      '<button class="ctx-i" data-cx="next">下一首播放</button>' +
      '<button class="ctx-i" data-cx="pl">添加到歌单 <b>›</b></button>' +
      '<button class="ctx-i" data-cx="dl">下载这首歌</button>' +
      '<button class="ctx-i" data-cx="fav">' + (faved ? '取消收藏' : '收藏这首歌') + '</button>' +
      '<button class="ctx-i" data-cx="artist">找 ' + esc((song.artist || '').split(' / ')[0]) + ' 的歌</button>' +
      (inQueue ? '<button class="ctx-i danger" data-cx="drop">从队列移除</button>' : '');
    ctxAt(el, x, y);
  }

  async function showPlPicker(x, y) {
    const el = $('#ctx');
    try { await loadLibrary(); } catch (e) { /* 离线也能看到已缓存歌单 */ }
    const pls = S.lib.playlists || [];
    el.innerHTML = '<div class="ctx-title">添加到歌单</div>' +
      pls.map(p => '<button class="ctx-i" data-cxadd="' + esc(p.id) + '">' +
        esc(p.name) + '<span>' + p.count + '</span></button>').join('') +
      '<button class="ctx-i" data-cxnew="1">＋ 新建歌单…</button>' +
      '<button class="ctx-i muted" data-cxback="1">返回</button>';
    el.hidden = false;
    if (x != null) ctxAt(el, x, y);
  }

  async function addToPlaylist(pid) {
    if (!ctxSong) return;
    try {
      await libPost({ action: 'add', id: pid, song: pick(ctxSong) });
      const p = (S.lib.playlists || []).find(x => x.id === pid);
      toast('已加入「' + (p ? p.name : '歌单') + '」');
      closeCtx();
      if (S.view === 'library') renderLibrary();
      if (S.view === 'playlist') renderPlaylist(S.plId);
    } catch (e) {
      toast('加入歌单失败：' + e.message);
    }
  }

  /* ---------------- 睡眠定时 ---------------- */
  function openSleep(x, y) {
    const el = $('#ctx');
    el.innerHTML = '<div class="ctx-title">睡眠定时</div>' +
      '<button class="ctx-i" data-sleep="15">15 分钟后暂停</button>' +
      '<button class="ctx-i" data-sleep="30">30 分钟后暂停</button>' +
      '<button class="ctx-i" data-sleep="60">60 分钟后暂停</button>' +
      '<button class="ctx-i" data-sleep="-1">播完当前这首暂停</button>' +
      '<button class="ctx-i muted" data-sleep="0">关闭定时</button>';
    el.hidden = false;
    if (x != null) ctxAt(el, x, y);
  }

  function setSleep(min) {
    S.sleepEnd = min > 0 ? Date.now() + min * 60000
      : (min === -1 ? -1 : 0);
    const b = $('#btnSleep');
    if (b) b.classList.toggle('on', !!S.sleepEnd);
    if (!S.sleepEnd) toast('已关闭睡眠定时');
    else if (min === -1) toast('当前这首播完就暂停');
    else toast('睡眠定时：' + min + ' 分钟后暂停');
    closeCtx();
  }

  function tickSleep() {
    if (!S.sleepEnd || S.sleepEnd < 0) return;
    const left = S.sleepEnd - Date.now();
    if (left <= 0) {
      audio.pause();
      S.sleepEnd = 0;
      const b = $('#btnSleep');
      if (b) b.classList.remove('on');
      toast('睡眠定时到，已暂停播放');
    }
  }

  /* ---------------- 搜索联想 ---------------- */
  let sugTimer = 0, sugItems = [], sugIdx = -1;

  function hideSug() {
    const el = $('#sug');
    if (el) { el.hidden = true; el.innerHTML = ''; }
    sugItems = []; sugIdx = -1;
  }

  function renderSug(data) {
    const el = $('#sug');
    if (!el) return;
    sugItems = [];
    let html = '';
    (data.songs || []).forEach(s => {
      sugItems.push({ type: 'song', s });
      html += '<div class="sug-i" data-si="' + (sugItems.length - 1) + '">' +
        '<svg viewBox="0 0 24 24"><path d="M9 18.5a2.5 2.5 0 1 1-2.5-2.5H9V5.2l9-1.8v3.1L12 7.9v10.6Z"/></svg>' +
        '<b>' + esc(s.name) + '</b><span>' + esc(s.artist || '') + '</span></div>';
    });
    (data.singers || []).forEach(s => {
      if (!s.name) return;
      sugItems.push({ type: 'kw', kw: s.name });
      html += '<div class="sug-i" data-si="' + (sugItems.length - 1) + '">' +
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="3.4"/><path d="M5 20c1.4-3.6 4-5.4 7-5.4s5.6 1.8 7 5.4"/></svg>' +
        '<b>' + esc(s.name) + '</b><span>歌手</span></div>';
    });
    (data.albums || []).forEach(a => {
      if (!a.name) return;
      sugItems.push({ type: 'kw', kw: a.name });
      html += '<div class="sug-i" data-si="' + (sugItems.length - 1) + '">' +
        '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8M8 13h5"/></svg>' +
        '<b>' + esc(a.name) + '</b><span>专辑</span></div>';
    });
    if (!html) { hideSug(); return; }
    el.innerHTML = html;
    el.hidden = false;
  }

  async function fetchSug(kw) {
    if (!kw.trim()) { hideSug(); return; }
    try {
      const d = await api('/api/suggest?kw=' + encodeURIComponent(kw.trim()));
      if (kwEl.value.trim() !== kw.trim()) return;
      if (document.activeElement !== kwEl) return;          // 已经回车/离开输入框，别再弹回来
      renderSug(d.data || {});
    } catch (e) { /* 联想失败静默 */ }
  }

  function chooseSug(i) {
    const it = sugItems[i];
    if (!it) return;
    hideSug();
    if (it.type === 'song') {
      // 点歌名联想：既搜这个词（列表跟着变），也直接播这首
      const kw = (it.s.name + (it.s.artist ? ' ' + it.s.artist.split(' / ')[0] : '')).trim();
      kwEl.value = kw;
      doSearch(kw);
      playSingle(it.s);
      return;
    }
    kwEl.value = it.kw;
    doSearch(it.kw);
  }

  /* ---------------- 系统媒体键 ---------------- */
  function sessionSet(song) {
    if (!('mediaSession' in navigator) || !window.MediaMetadata) return;
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: song.name || '',
        artist: song.artist || '',
        album: song.album || '',
        artwork: song.cover ? [{ src: coverOf(song), sizes: '300x300', type: 'image/jpeg' }] : [],
      });
      navigator.mediaSession.setActionHandler('play', () => { audio.play().catch(() => { }); });
      navigator.mediaSession.setActionHandler('pause', () => audio.pause());
      navigator.mediaSession.setActionHandler('previoustrack', () => next(-1));
      navigator.mediaSession.setActionHandler('nexttrack', () => next(1));
    } catch (e) { /* 忽略 */ }
  }

  /* ---------------- 播放成功后统一收尾 ---------------- */
  function afterPlay(song) {
    sessionSet(song);
    renderQueue();
    api('/api/history', { method: 'POST', body: JSON.stringify({ song: pick(song) }) })
      .then(d => {
        if (d && d.data) S.lib.history = d.data;
        if (S.view === 'library' && S.libTab === 'hist') renderLibrary();
        if (S.view === 'history') renderHistoryView();
      })
      .catch(() => { });
  }

  /* ---------------- 初始化 ---------------- */
  function bindV2() {
    applyQuality();

    const bq = $('#btnQuality'); if (bq) bq.onclick = cycleQuality;
    const bqu = $('#btnQueue'); if (bqu) bqu.onclick = () => toggleQueue();
    const bcl = $('#drClose'); if (bcl) bcl.onclick = () => toggleQueue(false);
    const sc = $('#scrim'); if (sc) sc.onclick = () => toggleQueue(false);
    const bcr = $('#drClear'); if (bcr) bcr.onclick = clearQueue;
    const bsl = $('#btnSleep');
    if (bsl) bsl.onclick = ev => {
      const r = bsl.getBoundingClientRect();
      openSleep(r.left - 60, r.top - 210);
    };

    /* 队列点击 */
    const dr = $('#drBody');
    if (dr) dr.addEventListener('click', ev => {
      const del = ev.target.closest('[data-qdel]');
      if (del) { ev.stopPropagation(); removeQueueItem(Number(del.dataset.qdel)); return; }
      const row = ev.target.closest('[data-qi]');
      if (row) { playAt(S.plKey || 'tmp', Number(row.dataset.qi)); return; }
      const h = ev.target.closest('[data-hi]');
      if (h) { playSingle((S.lib.history || [])[Number(h.dataset.hi)]); }
    });

    /* 库 / 歌单点击 */
    viewEl.addEventListener('click', ev => {
      const tab = ev.target.closest('[data-libtab]');
      if (tab) { S.libTab = tab.dataset.libtab; renderLibrary(); return; }
      const card = ev.target.closest('[data-plid]');
      if (card) { openPlaylist(card.dataset.plid); return; }
      if (ev.target.closest('#plNew')) { newPlaylist(); return; }
      const pp = ev.target.closest('[data-plplay]');
      if (pp) { playAt('pl:' + pp.dataset.plplay, 0); return; }
      const rn = ev.target.closest('[data-plrename]');
      if (rn) { renamePlaylist(rn.dataset.plrename); return; }
      const dl = ev.target.closest('[data-pldel]');
      if (dl) { deletePlaylist(dl.dataset.pldel); return; }
      if (ev.target.closest('#histPlayAll')) { playAt('hist', 0); }
    });

    /* 更多菜单 */
    document.addEventListener('click', ev => {
      const more = ev.target.closest('[data-more]');
      if (more) {
        ev.stopPropagation();
        const row = more.closest('[data-list][data-i]');
        const song = row ? (S.lists[row.dataset.list] || [])[Number(row.dataset.i)] : null;
        if (song) {
          const r = more.getBoundingClientRect();
          openCtx(r.left - 150, r.bottom + 6, song);
        }
        return;
      }
      if (!ev.target.closest('#ctx')) closeCtx();
    });

    document.addEventListener('contextmenu', ev => {
      const row = ev.target.closest('.row[data-list], .card[data-list]');
      if (!row) return;
      const song = (S.lists[row.dataset.list] || [])[Number(row.dataset.i)];
      if (!song) return;
      ev.preventDefault();
      openCtx(ev.clientX, ev.clientY, song);
    });

    const ctx = $('#ctx');
    if (ctx) ctx.addEventListener('click', async ev => {
      const item = ev.target.closest('[data-cx]');
      if (item) {
        const act = item.dataset.cx;
        if (act === 'play') { playSingle(ctxSong); closeCtx(); }
        else if (act === 'next') { playNextIn(ctxSong); closeCtx(); }
        else if (act === 'pl') showPlPicker();
        else if (act === 'fav') { toggleFav(ctxSong.mid); closeCtx(); }
        else if (act === 'dl') { downloadSong(ctxSong); closeCtx(); }
        else if (act === 'artist') {
          const kw = (ctxSong.artist || '').split(' / ')[0];
          closeCtx(); doSearch(kw);
        } else if (act === 'drop') {
          const i = S.pl.findIndex(s => s.mid === ctxSong.mid);
          if (i >= 0) removeQueueItem(i);
          closeCtx();
        }
        return;
      }
      const add = ev.target.closest('[data-cxadd]');
      if (add) { addToPlaylist(add.dataset.cxadd); return; }
      if (ev.target.closest('[data-cxnew]')) {
        const name = window.prompt('新歌单名称', '我的歌单');
        if (name === null) return;
        try {
          const d = await libPost({ action: 'create', name: name });
          if (d && d.id) { addToPlaylist(d.id); }
        } catch (e) { toast('新建歌单失败：' + e.message); }
        return;
      }
      if (ev.target.closest('[data-cxback]')) { if (ctxSong) openCtx(0, 0, ctxSong); return; }
      const sl = ev.target.closest('[data-sleep]');
      if (sl) { setSleep(Number(sl.dataset.sleep)); }
    });

    /* 搜索联想 */
    kwEl.addEventListener('input', () => {
      clearTimeout(sugTimer);
      const v = kwEl.value;
      sugTimer = setTimeout(() => fetchSug(v), 180);
    });
    kwEl.addEventListener('keydown', ev => {
      if (ev.key === 'ArrowDown' && !$('#sug').hidden) {
        ev.preventDefault();
        sugIdx = Math.min(sugItems.length - 1, sugIdx + 1);
        $$('#sug .sug-i').forEach((el, i) => el.classList.toggle('on', i === sugIdx));
      } else if (ev.key === 'ArrowUp' && !$('#sug').hidden) {
        ev.preventDefault();
        sugIdx = Math.max(0, sugIdx - 1);
        $$('#sug .sug-i').forEach((el, i) => el.classList.toggle('on', i === sugIdx));
      } else if (ev.key === 'Enter' && sugIdx >= 0 && !$('#sug').hidden) {
        ev.preventDefault();
        chooseSug(sugIdx);
      }
    }, true);
    const sug = $('#sug');
    if (sug) sug.addEventListener('mousedown', ev => {
      const it = ev.target.closest('[data-si]');
      if (!it) return;
      ev.preventDefault();
      chooseSug(Number(it.dataset.si));
    });
    document.addEventListener('click', ev => {
      if (!ev.target.closest('.searchwrap')) hideSug();
    });

    setInterval(tickSleep, 1000);
    renderQueue();
  }

  async function newPlaylist() {
    const name = window.prompt('新歌单名称', '我的歌单');
    if (name === null) return;
    try {
      const d = await libPost({ action: 'create', name: name });
      renderLibrary();
      if (d && d.id) toast('已创建歌单');
    } catch (e) { toast('新建失败：' + e.message); }
  }

  async function renamePlaylist(id) {
    const p = (S.lib.playlists || []).find(x => x.id === id);
    const name = window.prompt('重命名歌单', p ? p.name : '');
    if (name === null) return;
    try { await libPost({ action: 'rename', id: id, name: name }); renderPlaylist(id); toast('已重命名'); }
    catch (e) { toast('重命名失败：' + e.message); }
  }

  async function deletePlaylist(id) {
    const p = (S.lib.playlists || []).find(x => x.id === id);
    if (!window.confirm('删除歌单「' + (p ? p.name : '') + '」？歌单里的歌不会从收藏里消失。')) return;
    try { await libPost({ action: 'delete', id: id }); S.view = 'library'; setHash('#/library'); renderLibrary(); toast('歌单已删除'); }
    catch (e) { toast('删除失败：' + e.message); }
  }

  function openPlaylist(id) {
    S.view = 'playlist';
    S.plId = id;
    syncRail();
    setHash('#/playlist/' + encodeURIComponent(id));
    renderPlaylist(id);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  /* ================================================================== */
  /* v2.1：歌单广场 / 每日推荐 / 场景电台 / 下载 / 听歌排行              */
  /* ================================================================== */

  const V21 = { tabs: null, tag: 'cat:136', radioScene: '', radioName: '', daily: null, stats: null };
  const RADIO_SCENES = [
    ['study', '学习专注', '📚'], ['commute', '通勤路上', '🚇'], ['sleep', '睡前放松', '🌙'],
    ['sport', '运动燃脂', '🏃'], ['rain', '雨天', '🌧'], ['focus', '深夜专注', '🧠'],
  ];

  function v21Num(n) {
    n = Number(n) || 0;
    if (n >= 100000000) return (n / 100000000).toFixed(1).replace(/\.0$/, '') + '亿';
    if (n >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, '') + '万';
    return String(n);
  }

  function v21Cover(url) {
    if (!url) return '';
    return '/api/cover?u=' + encodeURIComponent(url);
  }

  function bindV21Lists(root) {
    if (!root) return;
    root.querySelectorAll('[data-list][data-i]').forEach(el => {
      if (el.dataset.v21bound) return;
      el.dataset.v21bound = '1';
      el.addEventListener('click', ev => {
        if (ev.target.closest('[data-fav]') || ev.target.closest('[data-more]') || ev.target.closest('[data-play]')) return;
        playAt(el.dataset.list, Number(el.dataset.i));
      });
    });
  }

  /* ---------------- 歌单广场 ---------------- */

  async function loadDissTabs() {
    if (V21.tabs) return V21.tabs;
    try {
      const d = await api('/api/discover/tags');
      V21.tabs = (d && d.data) || [];
    } catch (e) { V21.tabs = []; }
    return V21.tabs;
  }

  function paintDissTags() {
    const box = $('#dissTags');
    if (!box) return;
    const tabs = V21.tabs || [];
    box.innerHTML = tabs.map(t =>
      '<button class="chip' + (t.key === V21.tag ? ' on' : '') + '" data-dtag="' + esc(t.key) + '" title="' + esc(t.sub || '') + '">' + esc(t.name) + '</button>'
    ).join('');
  }

  function dissCardHTML(it) {
    return '<article class="diss-card" data-diss="' + esc(it.id) + '">' +
      '<div class="diss-cover">' +
        (it.cover ? '<img src="' + esc(v21Cover(it.cover)) + '" alt="" loading="lazy" onerror="this.remove()">' : '<span>♫</span>') +
        (it.listen ? '<i class="diss-listen">▶ ' + v21Num(it.listen) + '</i>' : '') +
      '</div>' +
      '<div class="diss-name">' + esc(it.name) + '</div>' +
      '<div class="diss-sub">' + esc(it.sub || '') + (it.count ? ' · ' + it.count + ' 首' : '') + '</div>' +
    '</article>';
  }

  async function loadDissSquare(key) {
    const grid = $('#dissGrid');
    if (!grid) return;
    if (key) V21.tag = key;
    paintDissTags();
    grid.innerHTML = '<div class="hint">正在挑歌单…</div>';
    try {
      const d = await api('/api/discover/list?key=' + encodeURIComponent(V21.tag) + '&n=12');
      const items = (d && d.data) || [];
      grid.innerHTML = items.length ? items.map(dissCardHTML).join('') : '<div class="hint">这个分类今天没有歌单，换一个试试</div>';
    } catch (e) {
      grid.innerHTML = '<div class="hint">歌单加载失败：' + esc(e.message) + '</div>';
    }
  }

  function keepV21() {
    if (V21.host && V21.host.parentNode !== viewEl) {
      viewEl.appendChild(V21.host);
      markPlaying();
      return;
    }
    if (V21.host && V21.host.parentNode === viewEl) return;
    renderV21Sections();
  }

  function renderV21Sections() {
    const old = document.getElementById('v21Host');
    if (old && old.parentNode) old.parentNode.removeChild(old);
    const host = document.createElement('div');
    host.className = 'v21';
    host.id = 'v21Host';
    V21.host = host;
    host.innerHTML =
      '<section class="v21-sec">' +
        '<div class="sec-head"><h2>歌单广场</h2><p>经典 / 校园 / 流行 / 抖音热歌，点开整张听</p>' +
        '<div class="spacer"></div><span class="v21-hint" id="dissHint">按风格和场景挑</span></div>' +
        '<div class="chip-row" id="dissTags"></div>' +
        '<div class="diss-grid" id="dissGrid"><div class="hint">正在挑歌单…</div></div>' +
      '</section>' +
      singerSectionHTML() +
      '<section class="v21-sec">' +
        '<div class="sec-head"><h2>每日推荐</h2><p id="dailySub">按你的收藏和今天的榜单生成，一天一换</p>' +
        '<div class="spacer"></div><button class="link-btn" data-v21play="daily">播放全部 ▶</button>' +
        '<button class="link-btn" data-dlall="daily">下载全部</button></div>' +
        '<div class="rec-grid" id="dailyGrid">' + skeletonCards(6) + '</div>' +
      '</section>' +
      '<section class="v21-sec">' +
        '<div class="sec-head"><h2>场景电台</h2><p>选一个场景，直接开播</p>' +
        '<div class="spacer"></div><button class="link-btn" data-v21play="radio">播放全部 ▶</button></div>' +
        '<div class="chip-row" id="radioTags">' +
          RADIO_SCENES.map(s => '<button class="chip" data-rscene="' + s[0] + '">' + s[2] + ' ' + s[1] + '</button>').join('') +
        '</div>' +
        '<div id="radioBody"><div class="hint">点上面的场景，马上排一组歌</div></div>' +
      '</section>';
    viewEl.appendChild(host);

    loadDissTabs().then(() => { paintDissTags(); });
    loadDissSquare(V21.tag);
    loadDaily();
    bindV21Lists(host);
    loadSingers(V22.area);
    bindV22Lists(host);
  }

  /* ---------------- 每日推荐 ---------------- */

  async function loadDaily() {
    const box = $('#dailyGrid');
    if (!box) return;
    try {
      const d = await api('/api/daily?limit=12');
      V21.daily = d && d.data;
      const items = (V21.daily && V21.daily.items) || [];
      S.lists.daily = fixIds(items);
      box.innerHTML = items.length
        ? items.map((s, i) => cardHTML(s, i, 'daily')).join('')
        : '<div class="hint">今天没取到推荐，过会儿再看看</div>';
      const sub = $('#dailySub');
      if (sub && V21.daily) {
        sub.textContent = V21.daily.date + ' · ' +
          (V21.daily.personalized ? '根据你收藏的 ' + (V21.daily.seeds || []).slice(0, 3).join('、') + ' 生成' : '还没收藏，先用热歌垫着');
      }
      bindV21Lists(box);
      markPlaying();
    } catch (e) {
      box.innerHTML = '<div class="hint">推荐加载失败：' + esc(e.message) + '</div>';
    }
  }

  /* ---------------- 场景电台 ---------------- */

  async function loadRadio(scene) {
    const body = $('#radioBody');
    if (!body) return;
    V21.radioScene = scene;
    $$('#radioTags [data-rscene]').forEach(b => b.classList.toggle('on', b.dataset.rscene === scene));
    body.innerHTML = skeletonRows(4);
    try {
      const d = await api('/api/radio?scene=' + encodeURIComponent(scene));
      const data = (d && d.data) || {};
      V21.radioName = data.name || '';
      const items = data.items || [];
      S.lists.radio = fixIds(items);
      body.innerHTML = items.length
        ? '<div class="rows">' + items.map((s, i) => rowHTML(s, i, 'radio')).join('') + '</div>'
        : '<div class="hint">这个场景暂时没排到歌</div>';
      bindV21Lists(body);
      markPlaying();
    } catch (e) {
      body.innerHTML = '<div class="hint">电台加载失败：' + esc(e.message) + '</div>';
    }
  }

  /* ---------------- 歌单详情 ---------------- */

  async function renderDiss(id) {
    S.dissId = id;
    viewEl.innerHTML = '<section class="sec"><div class="sec-head"><h2>歌单</h2><p>正在打开…</p></div>' + skeletonRows(6) + '</section>';
    try {
      const d = await api('/api/discover/detail?id=' + encodeURIComponent(id));
      const it = (d && d.data) || {};
      const songs = it.songs || [];
      S.lists['diss:' + id] = songs;
      viewEl.innerHTML =
        '<section class="sec diss-hero">' +
          '<div class="diss-hero-cover">' +
            (it.cover ? '<img src="' + esc(v21Cover(it.cover)) + '" alt="" onerror="this.remove()">' : '<span>♫</span>') +
          '</div>' +
          '<div class="diss-hero-main">' +
            '<h2>' + esc(it.name || '歌单') + '</h2>' +
            '<p class="diss-desc">' + esc((it.desc || '这个歌单没有简介').slice(0, 240)) + '</p>' +
            '<div class="diss-meta">' + songs.length + ' 首' + (it.virtual ? ' · 实时聚合' : '') + ' · 点任意一句开始播放</div>' +
            '<div class="row-btns">' +
              '<button class="btn-primary" data-v21play="diss">▶ 播放全部</button>' +
              '<button class="btn-ghost" data-dlall="diss">下载全部</button>' +
              '<button class="btn-ghost" data-goto="discover">返回发现</button>' +
            '</div>' +
          '</div>' +
        '</section>' +
        '<section class="sec"><div class="rows">' +
          (songs.length ? songs.map((s, i) => rowHTML(s, i, 'diss:' + id)).join('') : '<div class="hint">这个歌单是空的</div>') +
        '</div></section>';
      bindV21Lists(viewEl);
      markPlaying();
      window.scrollTo({ top: 0 });
    } catch (e) {
      viewEl.innerHTML = emptyBox('⚠', '歌单打不开', e.message || '请稍后再试');
    }
  }

  function openDiss(id) {
    try { hideSug(); } catch (e) {}
    S.dissId = id;
    S.view = 'diss';
    syncRail();
    setHash('#/diss/' + encodeURIComponent(id));
    renderDiss(id);
  }

  /* ---------------- 下载 ---------------- */

  function downloadSong(song) {
    if (!song) return;
    const q = new URLSearchParams({
      mid: song.mid || '', name: song.name || '', artist: song.artist || '',
      dur: String(song.dur || 0), album: song.album || '',
      quality: S.quality === 'low' ? 'low' : 'auto',
    });
    const a = document.createElement('a');
    a.href = '/api/download?' + q.toString();
    a.download = '';
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast('开始下载：' + song.name);
  }

  async function downloadAll(key) {
    const list = S.lists[key === 'diss' ? 'diss:' + S.dissId : key] || [];
    if (!list.length) return toast('列表里还没有歌');
    if (list.length > 3 && !window.confirm('要下载 ' + list.length + ' 首吗？浏览器可能会提示"允许下载多个文件"，每首之间间隔约 1.5 秒。')) return;
    toast('开始下载 ' + list.length + ' 首，别关页面等一会儿');
    for (let i = 0; i < list.length; i++) {
      downloadSong(list[i]);
      await new Promise(r => setTimeout(r, 1500));
    }
  }

  /* ---------------- 听歌排行 ---------------- */

  function statRowHTML(s, i) {
    return '<div class="row" data-list="stats" data-i="' + i + '" data-mid="' + esc(s.mid) + '">' +
      '<div class="rank' + (i < 3 ? ' top' : '') + '">' + (i + 1) + '</div>' +
      coverBox(s, 'r-cover') +
      '<div class="r-main"><div class="r-name">' + esc(s.name) + vipTag(s) + '</div>' +
        '<div class="r-artist">' + esc(s.artist) + '</div></div>' +
      '<div class="r-album">' + esc(s.album || '—') + '</div>' +
      '<div class="stats-plays">播放 <b>' + (s.plays || 0) + '</b> 次</div>' +
      '<div class="r-act">' + heartBtn(s) +
        '<button class="icon-btn row-play" data-play="' + i + '" data-list="stats" title="播放">' +
        '<svg viewBox="0 0 24 24"><path d="M8 5.5 19 12 8 18.5v-13Z" fill="currentColor" stroke="none"/></svg></button>' +
        '<button class="icon-btn row-more" data-more="1" title="更多操作">⋯</button>' +
      '</div></div>';
  }

  async function mountStats() {
    if (S.view !== 'library') return;
    let host = $('#statsBlock');
    if (!host) {
      host = document.createElement('section');
      host.className = 'sec';
      host.id = 'statsBlock';
      viewEl.appendChild(host);
    }
    try {
      const d = await api('/api/stats?limit=20');
      const items = ((d && d.data) || {}).items || [];
      S.lists.stats = fixIds(items);
      host.innerHTML = '<div class="sec-head"><h2>听歌排行</h2>' +
        '<p>本地统计，看得越多越懂你</p>' +
        '<div class="spacer"></div><span class="v21-hint">共听过 ' + (((d && d.data) || {}).total || 0) + ' 首</span></div>' +
        (items.length ? '<div class="rows">' + items.map(statRowHTML).join('') + '</div>'
                      : '<div class="hint">还没有播放记录，随便点一首就开始了</div>');
      bindV21Lists(host);
      markPlaying();
    } catch (e) {
      host.innerHTML = '<div class="sec-head"><h2>听歌排行</h2><p>统计暂时不可用</p></div>';
    }
  }

  /* ---------------- 绑定 ---------------- */

  function bindV21() {
    viewEl.addEventListener('click', ev => {
      const tab = ev.target.closest('[data-dtag]');
      if (tab) { loadDissSquare(tab.dataset.dtag); return; }
      const card = ev.target.closest('[data-diss]');
      if (card) { openDiss(card.dataset.diss); return; }
      const rs = ev.target.closest('[data-rscene]');
      if (rs) { loadRadio(rs.dataset.rscene); return; }
      const pl = ev.target.closest('[data-v21play]');
      if (pl) {
        const k = pl.dataset.v21play;
        const key = k === 'diss' ? 'diss:' + S.dissId : k;
        if ((S.lists[key] || []).length) { playAt(key, 0); } else { toast('列表还没准备好'); }
        return;
      }
      const dl = ev.target.closest('[data-dlall]');
      if (dl) { downloadAll(dl.dataset.dlall); return; }
    });
  }

  /* ================================================================== */
  /* v2.2 · 歌手分类 + 搜索增强                                          */
  /* ================================================================== */

  const SINGER_AREAS = [['all', '全部'], ['cn', '内地'], ['hk', '港台'], ['us', '欧美'],
                        ['jp', '日本'], ['kr', '韩国']];
  const V22 = { area: 'all', page: 0, list: [], cur: null, loading: false };

  function singerCardHTML(s, i) {
    return '<button class="sg-card" data-singer="' + i + '">' +
      '<span class="sg-av"><img loading="lazy" src="' + esc(s.cover) + '" alt="" ' +
        'onerror="this.dataset.n=1;this.style.visibility=\'hidden\'"></span>' +
      '<span class="sg-name">' + esc(s.name) + '</span>' +
      '<span class="sg-sub">' + esc(s.area || '歌手') + (s.alias ? ' · ' + esc(s.alias) : '') + '</span>' +
      '</button>';
  }

  function singerSectionHTML() {
    return '<section class="v21-sec">' +
      '<div class="sec-head"><h2>热门歌手</h2><p>按地区挑人，点开听他的热门歌</p>' +
      '<div class="spacer"></div>' +
      '<button class="link-btn" data-singer-more="1">换一批 ↻</button></div>' +
      '<div class="chip-row" id="singerAreas">' +
        SINGER_AREAS.map(a => '<button class="chip' + (a[0] === V22.area ? ' on' : '') +
          '" data-sarea="' + a[0] + '">' + a[1] + '</button>').join('') +
      '</div>' +
      '<div class="sg-grid" id="sgGrid">' + skeletonCards(6) + '</div>' +
    '</section>';
  }

  async function loadSingers(area, rot) {
    const grid = document.getElementById('sgGrid');
    if (!grid) return;
    if (area) V22.area = area;
    if (rot) V22.page += 1;
    V22.loading = true;
    try {
      const d = await api('/api/singers?area=' + encodeURIComponent(V22.area) + '&n=240');
      V22.list = (d && d.data) || [];
      const per = 12;
      const start = V22.list.length > per ? (V22.page * per) % V22.list.length : 0;
      const items = V22.list.slice(start, start + per);
      const rest = V22.list.slice(0, Math.max(0, start + per - V22.list.length));
      const show = items.concat(rest).slice(0, per);
      grid.innerHTML = show.length
        ? show.map((s, i) => singerCardHTML(s, i)).join('')
        : '<div class="hint">没取到歌手列表，稍后再试</div>';
      V22.shown = show;
    } catch (e) {
      grid.innerHTML = '<div class="hint">歌手加载失败：' + esc(e.message) + '</div>';
    } finally {
      V22.loading = false;
    }
  }

  async function openSinger(mid, name) {
    try { hideSug(); } catch (e) {}
    S.view = 'singer';
    S.sgMid = mid || '';
    S.sgName = name || '';
    S.sgData = null;
    syncRail();
    setHash('#/singer/' + encodeURIComponent(S.sgMid) + '/' + encodeURIComponent(S.sgName));
    viewEl.innerHTML = '<section class="sec"><div class="hint">正在找 ' + esc(S.sgName) + ' 的热门歌…</div></section>';
    try {
      const q = '/api/singer?id=' + encodeURIComponent(S.sgMid) +
        '&name=' + encodeURIComponent(S.sgName) + '&n=50';
      S.sgData = (await api(q)).data;
    } catch (e) {
      S.sgData = { songs: [], err: e.message };
    }
    if (S.view === 'singer') renderSingerPage();
  }

  function renderSingerPage() {
    const d = S.sgData || { songs: [] };
    const list = d.songs || [];
    const info = (V22.list || []).find(x => x.mid === S.sgMid) || {};
    S.lists.singer = fixIds(list);
    const hero = '<div class="sing-hero">' +
      '<span class="sing-av"><img src="' + esc(info.cover || ('https://y.qq.com/music/photo_new/T001R300x300M000' + S.sgMid + '.jpg')) +
        '" alt="" onerror="this.style.visibility=\'hidden\'"></span>' +
      '<div class="sing-main"><h2>' + esc(S.sgName) + '</h2>' +
        '<p>' + esc([info.area, info.alias, '热门 ' + list.length + ' 首'].filter(Boolean).join(' · ')) +
        ' · 音源自动匹配</p>' +
        '<div class="row-btns">' +
          '<button class="btn-primary" data-playall="singer" data-sname="' + esc(S.sgName) + '">播放全部</button>' +
          '<button class="btn-ghost" data-dlall="singer">下载全部</button>' +
          '<button class="btn-ghost" data-goto="discover">返回发现</button>' +
        '</div></div></div>';
    viewEl.innerHTML = '<section class="sec">' + hero +
      (list.length
        ? '<div class="list-head"><span></span><span></span><span>歌曲</span><span class="c-album">专辑</span><span>时长</span><span></span></div>' +
          '<div class="rows">' + list.map((s, i) => rowHTML(s, i, 'singer')).join('') + '</div>'
        : '<div class="empty"><div class="big">🎤</div><p><b>暂时没取到 ' + esc(S.sgName) + ' 的歌</b></p>' +
          '<p>点下面的按钮再试一次</p><button class="btn-ghost" data-retrysinger="1">重新加载</button></div>') +
      '</section>';
    markPlaying();
    window.scrollTo(0, 0);
    bindRows();
    bindV22Lists();
  }

  function srcTag(song) {
    const m = { migu: '咪咕', kuwo: '酷我', bili: 'B站' };
    const s = song && song.source;
    return s && s !== 'qq' && m[s] ? '<span class="src-tag">' + m[s] + '</span>' : '';
  }

  function bindV22Lists(root) {
    /* 歌手卡点击统一走 document 委托（bindV22），这里只保留占位以兼容旧调用 */
  }

  function bindV22() {
    document.addEventListener('click', ev => {
      const area = ev.target.closest('[data-sarea]');
      if (area) {
        V22.page = 0;
        document.querySelectorAll('#singerAreas .chip').forEach(c => c.classList.toggle('on', c === area));
        loadSingers(area.dataset.sarea);
        return;
      }
      if (ev.target.closest('[data-singer-more]')) { loadSingers(null, true); return; }
      const sg = ev.target.closest('[data-singer]');
      if (sg) {
        const s = (V22.shown || [])[Number(sg.dataset.singer)];
        if (s) openSinger(s.mid, s.name);
        return;
      }
      if (ev.target.closest('[data-retrysinger]') && S.sgName) { openSinger(S.sgMid, S.sgName); return; }
      const all = ev.target.closest('[data-playall="singer"]');
      if (all) {
        if (S.lists.singer && S.lists.singer.length) playAt('singer', 0);
        return;
      }
      const dl = ev.target.closest('[data-dlall="singer"]');
      if (dl) { downloadAll('singer'); return; }
    });
  }

  boot();
})();
