// FreeMusic 前端真实浏览器冒烟：node tools/browser_test.mjs <appBase> <cdpPort>
// 需要先启动 headless Chrome（--remote-debugging-port）和应用服务。
const [, , APP = 'http://127.0.0.1:8952', CDP = '9223'] = process.argv;

const P = [], F = [];
const check = (name, ok, detail = '') => {
  (ok ? P : F).push(name);
  console.log(`  [${ok ? 'PASS' : 'FAIL'}] ${name.padEnd(42)} ${detail}`);
};
const sleep = ms => new Promise(r => setTimeout(r, ms));

const targets = await (await fetch(`http://127.0.0.1:${CDP}/json/list`)).json();
const page = targets.find(t => t.type === 'page');
if (!page) { console.error('no page target'); process.exit(2); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

let seq = 0;
const pending = new Map();
const exceptions = [];
ws.onmessage = ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const { res, rej } = pending.get(m.id);
    pending.delete(m.id);
    if (m.error) rej(new Error(JSON.stringify(m.error))); else res(m.result);
  } else if (m.method === 'Runtime.exceptionThrown') {
    exceptions.push(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || 'exception');
  }
};
const send = (method, params = {}) => new Promise((res, rej) => {
  const i = ++seq;
  pending.set(i, { res, rej });
  ws.send(JSON.stringify({ id: i, method, params }));
});
async function evalJS(expression) {
  const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'eval error').slice(0, 300));
  return r.result?.value;
}
async function waitFor(expression, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { if (await evalJS(expression)) return true; } catch (e) { /* retry */ }
    await sleep(120);
  }
  return false;
}

await send('Runtime.enable');
await send('Page.enable');
await send('Page.navigate', { url: APP + '/?browser_test=1' });
const loaded = await waitFor(`document.readyState === 'complete' && !!document.querySelector('.rail-btn')`, 10000);
check('page loaded', loaded);

// 1) 首页发现：推荐卡片应有内容
const discoverOk = await waitFor(`document.querySelectorAll('#view .card').length >= 6`, 12000);
const cardCount = await evalJS(`document.querySelectorAll('#view .card').length`);
check('discover renders cards', discoverOk && cardCount >= 6, `cards=${cardCount}`);

// 2) 切到榜单
await evalJS(`document.querySelector('.rail-btn[data-view="chart"]').click()`);
const chartOk = await waitFor(`document.querySelectorAll('#view .row-play[data-list="chart"]').length >= 10`, 15000);
const chartN = await evalJS(`document.querySelectorAll('#view .row-play[data-list="chart"]').length`);
check('chart list loaded', chartOk && chartN >= 10, `rows=${chartN}`);

// 3) 解析期间快速切歌：连点第 1、2 首，最终必须停在第二首且成功出声
const names = await evalJS(`Array.from(document.querySelectorAll('#view .row[data-list="chart"] .r-name')).slice(0, 2).map(e => e.textContent.replace('VIP', '').trim())`);
await evalJS(`(() => {
  const b = document.querySelectorAll('#view .row-play[data-list="chart"]');
  b[0].click();
  setTimeout(() => b[1].click(), 40);
})()`);
const switched = await waitFor(`document.querySelector('#npTitle').textContent === ${JSON.stringify(names[1])} && document.querySelector('#audio').currentSrc.includes('/api/stream') && /咪咕|酷我|B站|QQ/.test(document.querySelector('#srcBadge').textContent)`, 15000);
const state1 = await evalJS(`(() => { const a = document.querySelector('#audio'); return { title: document.querySelector('#npTitle').textContent, badge: document.querySelector('#srcBadge').textContent, src: a.currentSrc.slice(0, 60), ready: a.readyState, paused: a.paused, playingClass: document.querySelector('#btnPlay').classList.contains('playing') }; })()`);
check('rapid switch ends on 2nd song', switched && state1.title === names[1], JSON.stringify(state1));
const audible = await waitFor(`!document.querySelector('#audio').paused && document.querySelector('#audio').readyState >= 2`, 10000);
const state2 = await evalJS(`(() => { const a = document.querySelector('#audio'); return { t: +a.currentTime.toFixed(2), ready: a.readyState, paused: a.paused }; })()`);
check('audio actually plays', audible && state2.ready >= 2 && !state2.paused, JSON.stringify(state2));

// 4) Q 快捷键开关播放队列
await evalJS(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'q', bubbles: true }))`);
await sleep(350);
const qOpen = await evalJS(`document.querySelector('#drawer').hidden === false`);
check('Q opens queue drawer', qOpen);
const qBadge = await evalJS(`document.querySelector('#drCount').textContent`);
check('queue drawer has items text', /\d+\s*首/.test(qBadge), qBadge);
await evalJS(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'q', bubbles: true }))`);
await sleep(500);
const qClosed = await evalJS(`document.querySelector('#drawer').hidden === true`);
check('Q closes queue drawer', qClosed);

// 5) 音源损坏自动换源重试：把 src 改成坏地址，等待自动换回并重新播放
const titleBefore = await evalJS(`document.querySelector('#npTitle').textContent`);
await evalJS(`(() => {
  window.__fmToasts = [];
  const t = document.querySelector('#toast');
  if (t) new MutationObserver(() => { const s = t.textContent.trim(); if (s && !window.__fmToasts.includes(s)) window.__fmToasts.push(s); })
    .observe(t, { childList: true, subtree: true, characterData: true });
  const a = document.querySelector('#audio');
  a.src = '/api/stream?k=broken_for_test';
  a.play().catch(() => {});   // preload="none"：必须 play() 才会真正发起请求并触发 error
})()`);
const retried = await waitFor(`document.querySelector('#audio').currentSrc.includes('/api/stream?k=') && !document.querySelector('#audio').currentSrc.includes('broken_for_test') && document.querySelector('#audio').readyState >= 2`, 15000);
const toasts = await evalJS(`window.__fmToasts || []`);
const state3 = await evalJS(`(() => { const a = document.querySelector('#audio'); return { title: document.querySelector('#npTitle').textContent, badge: document.querySelector('#srcBadge').textContent, ready: a.readyState, paused: a.paused, toasts: window.__fmToasts }; })()`);
check('broken src auto-retries source', retried && state3.title === titleBefore, JSON.stringify(state3));
check('retry toast observed', Array.isArray(toasts) && toasts.some(t => t.includes('自动换个音源')), JSON.stringify(toasts));
const replaying = await waitFor(`!document.querySelector('#audio').paused && document.querySelector('#audio').currentTime > 0`, 8000);
check('auto-retry resumes playback', replaying);

// 6) 搜索框输入 + 搜索（真实接口）
await evalJS(`(() => { const k = document.querySelector('#kw'); k.value = '晴天'; k.dispatchEvent(new Event('input', { bubbles: true })); k.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); })()`);
const searchOk = await waitFor(`location.hash.startsWith('#/search') && document.querySelectorAll('#view .row-play[data-list="search"]').length >= 10`, 15000);
const sN = await evalJS(`document.querySelectorAll('#view .row-play[data-list="search"]').length`);
check('search works in browser', searchOk && sN >= 10, `rows=${sN}`);
const hasSrcTag = await evalJS(`!!document.querySelector('#view .row[data-list="search"] .src-tag')`);
check('search rows show source tag', hasSrcTag);

// 7) 无 JS 异常
check('no uncaught JS exceptions', exceptions.length === 0, exceptions.slice(0, 2).join(' | '));

console.log(`\n==== ${P.length} passed, ${F.length} failed ====`);
if (F.length) { console.log('FAILED: ' + F.join(', ')); process.exit(1); }
ws.close();
process.exit(0);
