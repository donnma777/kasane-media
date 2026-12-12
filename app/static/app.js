'use strict';
// Kasane（重）の画面：タイムライン・写真・動画・お気に入り・フォルダ・同じファイル・ラベル、大きく見る画面
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const normStr = s => String(s ?? '').normalize('NFKC').toLowerCase();
const fmtDur = s => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`; };
const fmtSize = b => b >= 1e9 ? (b / 1e9).toFixed(2) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';
const WD = ['日', '月', '火', '水', '木', '金', '土'];
const fmtDate = (ts, withTime = true) => { const d = new Date(ts * 1000); return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日（${WD[d.getDay()]}）` + (withTime ? ` ${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}` : ''); };

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-MP': '1' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}
let toastT;
function toast(t, err = false) { const el = $('#toast'); el.textContent = t; el.className = 'toast' + (err ? ' err' : ''); el.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { el.hidden = true; }, err ? 5000 : 2500); }
// 確かめる（OK なら true）。input を渡すと文字を入れてもらう（入れた文字を返す。やめたら null）
function ask(text, okLabel = 'OK', input = null) {
  return new Promise(res => {
    const d = $('#ask'); $('#askText').textContent = text; $('#askYes').textContent = okLabel;
    const inp = $('#askInput'); inp.hidden = input === null;
    if (input !== null) { inp.value = input.value || ''; inp.placeholder = input.placeholder || ''; $('#askList').innerHTML = (input.list || []).map(x => `<option value="${esc(x)}">`).join(''); inp.setAttribute('list', 'askList'); }
    d.hidden = false; (input !== null ? inp : $('#askYes')).focus();
    const done = v => { d.hidden = true; $('#askYes').onclick = $('#askNo').onclick = inp.onkeydown = null; res(v); };
    $('#askYes').onclick = () => done(input !== null ? inp.value.trim() : true);
    $('#askNo').onclick = () => done(input !== null ? null : false);
    inp.onkeydown = e => { if (e.key === 'Enter') $('#askYes').click(); if (e.key === 'Escape') $('#askNo').click(); };
  });
}

// ---------- 状態 ----------
const S = {
  all: [], byId: new Map(), folders: [], roots: [], ver: -1,
  view: localStorage.getItem('ks.view') || 'timeline', arg: null,   // arg：ラベルの名前・フォルダの場所
  search: '', group: localStorage.getItem('ks.group') || 'day', asc: localStorage.getItem('ks.asc') === '1',
  zoom: +localStorage.getItem('ks.zoom') || 170,
  list: [], sel: new Set(), anchor: -1,
};
if (S.view === 'label' || S.view === 'folder') S.view = 'timeline';

function fromRows(r) {
  const F = r.fields;
  const ix = Object.fromEntries(F.map((f, i) => [f, i]));
  S.folders = r.folders; S.roots = r.roots;
  S.all = r.rows.map(a => ({
    id: a[ix.id], video: !!a[ix.video], taken: a[ix.taken], w: a[ix.w], h: a[ix.h], dur: a[ix.dur], rating: a[ix.rating], fav: !!a[ix.fav],
    folder: r.folders[a[ix.fi]], name: a[ix.name], ext: a[ix.ext], size: a[ix.size], labels: a[ix.labels] || [], mtime: a[ix.mtime],
    camera: a[ix.camera], gps: !!a[ix.gps],
  }));
  S.byId = new Map(S.all.map(m => [m.id, m]));
  S.ver = r.ver;
}
async function loadMedia() {
  try { fromRows(await api('/api/media')); } catch (e) { toast(e.message, true); return; }
  for (const id of [...S.sel]) if (!S.byId.has(id)) S.sel.delete(id);
  renderNav();
  render(true);
}

// ---------- 探す ----------
// 「2024」「2024-05」「2024-05-03」「2023-2024」：日付。type:動画・label:旅行・★4・fav・ext:heic・folder:旅行・camera:iPhone・len:>=60・gps
function dateTest(v) {
  let m;
  const d = ts => new Date(ts * 1000);
  if ((m = /^(\d{4})-(\d{4})$/.exec(v))) return x => { const y = d(x.taken).getFullYear(); return y >= +m[1] && y <= +m[2]; };
  if ((m = /^(\d{4})(?:[-/.](\d{1,2}))?(?:[-/.](\d{1,2}))?$/.exec(v))) {
    return x => { const t = d(x.taken); return t.getFullYear() === +m[1] && (!m[2] || t.getMonth() + 1 === +m[2]) && (!m[3] || t.getDate() === +m[3]); };
  }
  return null;
}
function numTest(v) {
  const m = /^(>=|<=|>|<|=)?\s*(\d+(?:\.\d+)?)$/.exec(v);
  if (!m) return null;
  const n = +m[2];
  return { '>=': x => x >= n, '<=': x => x <= n, '>': x => x > n, '<': x => x < n, '=': x => x === n }[m[1] || '>='];
}
function tokens(q) {
  const out = [];
  for (const m of String(q).matchAll(/(-?)(?:([^\s:"]+):)?(?:"([^"]*)"|(\S+))/g)) out.push({ neg: !!m[1], key: m[2] ? normStr(m[2]) : '', val: m[3] ?? m[4] ?? '' });
  return out;
}
const KEYS = { type: 'type', 種類: 'type', label: 'label', ラベル: 'label', rating: 'rating', 評価: 'rating', ext: 'ext', 形式: 'ext',
  folder: 'folder', フォルダ: 'folder', camera: 'camera', カメラ: 'camera', len: 'len', 長さ: 'len', date: 'date', 日付: 'date', name: 'name', 名前: 'name' };
function makeFilter(q) {
  const tests = [];
  for (const { neg, key, val } of tokens(q)) {
    const k = KEYS[key], v = normStr(val);
    let t = null;
    if (!k) {
      const w = normStr((key ? key + ':' : '') + val);
      if (/^(★|☆)[1-5]$/.test(w)) { const n = +w[1]; t = x => x.rating >= n; }
      else if (['fav', 'お気に入り', '♥'].includes(w)) t = x => x.fav;
      else if (['動画', 'video', 'videos'].includes(w)) t = x => x.video;
      else if (['写真', 'photo', 'photos'].includes(w)) t = x => !x.video;
      else if (['gps', '位置あり'].includes(w)) t = x => x.gps;
      else t = dateTest(w) || (x => normStr(`${x.name} ${x.folder} ${x.camera} ${x.labels.join(' ')}`).includes(w));
    } else if (k === 'type') t = ['動画', 'video'].includes(v) ? x => x.video : x => !x.video;
    else if (k === 'label') t = v.startsWith('=') ? x => x.labels.some(l => normStr(l) === v.slice(1)) : x => x.labels.some(l => normStr(l).includes(v));
    else if (k === 'rating') { const nt = numTest(v); t = nt ? x => nt(x.rating) : null; }
    else if (k === 'ext') t = x => normStr(x.ext) === v.replace(/^\./, '');
    else if (k === 'folder') t = x => normStr(x.folder).includes(v);
    else if (k === 'camera') t = x => normStr(x.camera).includes(v);
    else if (k === 'name') t = x => normStr(x.name).includes(v);
    else if (k === 'date') t = dateTest(v);
    else if (k === 'len') { const nt = numTest(v); t = nt ? x => x.video && nt(x.dur) : null; }
    if (!t) continue;
    tests.push(neg ? x => !t(x) : t);
  }
  return x => tests.every(t => t(x));
}

// ---------- 今の一覧 ----------
const VIEW_NAMES = { timeline: 'タイムライン', photos: '写真', videos: '動画', fav: 'お気に入り', folders: 'フォルダ', dups: '同じファイル' };
function currentList() {
  let xs = S.all;
  if (S.view === 'photos') xs = xs.filter(x => !x.video);
  else if (S.view === 'videos') xs = xs.filter(x => x.video);
  else if (S.view === 'fav') xs = xs.filter(x => x.fav);
  else if (S.view === 'label') xs = xs.filter(x => x.labels.includes(S.arg));
  else if (S.view === 'folder') { const p = S.arg.toLowerCase() + '\\'; xs = xs.filter(x => x.folder.toLowerCase() === S.arg.toLowerCase() || x.folder.toLowerCase().startsWith(p)); }
  if (S.search) { const f = makeFilter(S.search); xs = xs.filter(f); }
  xs = xs.slice().sort((a, b) => (a.taken - b.taken) * (S.asc ? 1 : -1) || (a.name < b.name ? -1 : 1));
  return xs;
}
const groupKey = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}` : S.group === 'month' ? `${d.getFullYear()}-${d.getMonth()}` : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`; };
const shortLabel = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}年` : S.group === 'month' ? `${d.getFullYear() % 100}年${d.getMonth() + 1}月`
  : d.getFullYear() === new Date().getFullYear() ? `${d.getMonth() + 1}/${d.getDate()}（${WD[d.getDay()]}）` : `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`; };
const groupLabel = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}年` : S.group === 'month' ? `${d.getFullYear()}年${d.getMonth() + 1}月` : fmtDate(ts, false); };

function navigate(view, arg = null) {
  if (view !== S.view || arg !== S.arg) {
    S.prev = { view: S.view, arg: S.arg };
    S.view = view; S.arg = arg; S.sel.clear();
    if (!['label', 'folder'].includes(view)) localStorage.setItem('ks.view', view);
  }
  $('#content').scrollTop = 0;
  render(true);
}

function renderNav() {
  $$('#nav [data-v]').forEach(b => b.classList.toggle('on', b.dataset.v === S.view || (b.dataset.v === 'folders' && S.view === 'folder')));
  $('#nAll').textContent = S.all.length || '';
  $('#nPhoto').textContent = S.all.filter(x => !x.video).length || '';
  $('#nVideo').textContent = S.all.filter(x => x.video).length || '';
  $('#nFav').textContent = S.all.filter(x => x.fav).length || '';
  const cnt = {};
  for (const x of S.all) for (const l of x.labels) cnt[l] = (cnt[l] || 0) + 1;
  const names = Object.keys(cnt).sort((a, b) => a.localeCompare(b, 'ja'));
  $('#labelHead').hidden = !names.length;
  $('#labelNav').innerHTML = names.map(n => `<button data-label="${esc(n)}" class="${S.view === 'label' && S.arg === n ? 'on' : ''}"><span>${esc(n)}</span><span class="n">${cnt[n]}</span></button>`).join('');
  S.labelNames = names;
}

// ---------- 一覧を描く（見えている分だけ並べる。数万件でも軽く） ----------
const G = { items: [], cell: 0, els: new Map(), spacer: null };
function render(rebuild = false) {
  renderNav();
  const c = $('#content');
  const title = S.view === 'label' ? `ラベル「${S.arg}」` : S.view === 'folder' ? S.arg.split('\\').pop() : VIEW_NAMES[S.view];
  $('#viewTitle').textContent = title;
  $('#btnBack').hidden = !(S.view === 'folder' || S.view === 'label');
  const gridView = !['folders', 'dups'].includes(S.view);
  $('#groupBy').hidden = $('#btnSort').hidden = $('#zoom').hidden = !gridView;
  if (!S.roots.length && S.ver >= 0) {
    $('#viewSub').textContent = '';
    c.innerHTML = `<div class="empty"><h2>写真・動画のフォルダを選んでください</h2><p>選んだフォルダの中（下のフォルダも）の写真・動画を、撮った日ごとに並べます。ファイルを動かしたり書き換えたりはしません。</p><div class="row"><button class="primary" id="emptyAdd">＋ フォルダを選ぶ</button></div></div>`;
    $('#emptyAdd').onclick = () => openSettings(true);
    G.spacer = null; updateSelbar(); return;
  }
  if (S.view === 'folders') { renderFolders(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'dups') { renderDups(c); G.spacer = null; updateSelbar(); return; }
  if (rebuild || !G.spacer || !c.contains(G.spacer)) {
    S.list = currentList();
    const nv = S.list.filter(x => x.video).length;
    $('#viewSub').textContent = S.list.length ? `${S.list.length.toLocaleString()}件${nv && nv < S.list.length ? `（動画 ${nv}）` : ''}` : '';
    if (!S.list.length) {
      c.innerHTML = `<div class="empty"><p>${S.search ? '見つかりませんでした。' : S.view === 'fav' ? 'お気に入りはまだありません。写真を大きく見て ♡ か F キーで付けられます。' : 'まだありません。'}</p></div>`;
      G.spacer = null; updateSelbar(); return;
    }
    c.innerHTML = '<div class="spacer"></div>';
    G.spacer = c.firstElementChild; G.els = new Map();
    layout();
  }
  draw();
  updateSelbar();
}
function layout() {
  const ct = $('#content');
  const W = ct.clientWidth - 36, gap = 4;
  const cols = Math.max(1, Math.floor((W + gap) / (S.zoom + gap)));
  const cell = (W - gap * (cols - 1)) / cols;
  // 件数の少ない日は、同じ段に並べる（1 枚だけの日が続いても間が空かないように）
  const items = [];
  const L = S.list, step = cell + gap;
  let i = 0, next = 0, band = 0, c = 0, open = false;   // band：今の段の見出しの y、c：段の中の次の列、open：段に空きがある
  while (i < L.length) {
    const k = groupKey(L[i].taken);
    let j = i;
    while (j < L.length && groupKey(L[j].taken) === k) j++;
    const len = j - i;
    if (!(open && c + len <= cols)) { band = next; c = 0; }
    const cy = band + 44;
    items.push({ h: true, y: band, by: band, x: 18 + c * step, w: Math.min(len, cols - c) * step - gap, start: i, end: j, ts: L[i].taken, key: 'h' + i });
    for (let q = 0; q < len; q++) {
      const n = c + q;
      items.push({ i: i + q, x: 18 + (n % cols) * step, y: cy + Math.floor(n / cols) * step, by: band, key: 'c' + (i + q) });
    }
    const rows = Math.ceil((c + len) / cols);
    open = rows === 1 && c + len < cols;
    c = rows === 1 ? c + len : 0;
    next = cy + rows * step + 10;
    i = j;
  }
  let mx = 0;
  for (const it of items) { mx = Math.max(mx, it.y + (it.h ? 44 : cell)); it.bot = mx; }   // ここまでの下の端（二分探索用。増えるだけ）
  G.items = items; G.cell = cell; G.cols = cols;
  G.spacer.style.height = (next + 30) + 'px';
}
function draw() {
  if (!G.spacer) return;
  const c = $('#content');
  const top = c.scrollTop - 400, bottom = c.scrollTop + c.clientHeight + 600;
  // 見えはじめの場所を二分探索で
  let lo = 0, hi = G.items.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (G.items[mid].bot < top) lo = mid + 1; else hi = mid; }
  const want = new Set();
  for (let k = lo; k < G.items.length && G.items[k].by <= bottom; k++) {
    const it = G.items[k];
    want.add(it.key);
    let el = G.els.get(it.key);
    if (!el) {
      el = it.h ? headEl(it) : cellEl(it);
      G.els.set(it.key, el);
      G.spacer.append(el);
    }
  }
  for (const [k, el] of G.els) if (!want.has(k)) { el.remove(); G.els.delete(k); }
  c.classList.toggle('selecting', S.sel.size > 0);
}
function headEl(it) {
  const el = document.createElement('div');
  const narrow = it.w < 260;
  el.className = 'gh' + (narrow ? ' narrow' : ''); el.style.cssText = `transform:translate(${it.x}px,${it.y}px);width:${it.w}px`;
  el.title = groupLabel(it.ts) + `（${it.end - it.start}件）`;
  el.innerHTML = `<b data-gsel="${it.start}:${it.end}">${narrow ? shortLabel(it.ts) : groupLabel(it.ts)}</b>${narrow ? '' : `<small>${it.end - it.start}件</small><button class="ghost gsel" data-gsel="${it.start}:${it.end}">まとめて選ぶ</button>`}`;
  return el;
}
function cellEl(it) {
  const m = S.list[it.i];
  const el = document.createElement('div');
  el.className = 'cell' + (S.sel.has(m.id) ? ' sel' : '');
  el.dataset.i = it.i;
  el.style.cssText = `width:${G.cell}px;height:${G.cell}px;transform:translate(${it.x}px,${it.y}px)`;
  el.innerHTML = `<img src="/thumb/${m.id}?m=${m.mtime}" alt="" draggable="false"><span class="ck" data-ck></span>`
    + (m.video ? `<span class="badge">▶ ${fmtDur(m.dur)}</span>` : '') + (m.fav ? '<span class="fv">♥</span>' : '') + (m.rating ? `<span class="rt">${'★'.repeat(m.rating)}</span>` : '');
  el.firstElementChild.onerror = () => { el.classList.add('broken'); el.firstElementChild.remove(); el.insertAdjacentHTML('afterbegin', `<span>${esc(m.ext.toUpperCase())}</span>`); };
  return el;
}
function refreshCells() {   // 選んだ・★などを変えたとき（並びは変えずに描き直す）
  for (const [k, el] of G.els) { if (k[0] === 'c') { el.remove(); G.els.delete(k); } }
  draw(); updateSelbar();
}
$('#content').addEventListener('scroll', () => requestAnimationFrame(draw), { passive: true });
let resizeT;
new ResizeObserver(() => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (G.spacer) { const c = $('#content'); const first = firstVisible(); layout(); for (const el of G.els.values()) el.remove(); G.els.clear(); scrollToIndex(first, false); draw(); } }, 80); }).observe($('#content'));
function firstVisible() {
  const st = $('#content').scrollTop;
  const it = G.items.find(x => !x.h && x.y + G.cell >= st);
  return it ? it.i : 0;
}
function scrollToIndex(i, smooth = true) {
  const it = G.items.find(x => !x.h && x.i === i);
  if (!it) return;
  const c = $('#content');
  if (smooth === false) { c.scrollTop = Math.max(0, it.y - 50); return; }
  if (it.y < c.scrollTop || it.y + G.cell > c.scrollTop + c.clientHeight) c.scrollTop = Math.max(0, it.y - c.clientHeight / 3);
}

// 押したとき：ふだんは大きく見る。選んでいるあいだ（○を押したあと）は選ぶ・外す。Ctrl・Shift でも選べる
$('#content').addEventListener('click', e => {
  const gs = e.target.closest('[data-gsel]');
  if (gs) { const [a, b] = gs.dataset.gsel.split(':').map(Number); const ids = S.list.slice(a, b).map(x => x.id); const allOn = ids.every(id => S.sel.has(id)); ids.forEach(id => allOn ? S.sel.delete(id) : S.sel.add(id)); refreshCells(); return; }
  const cell = e.target.closest('.cell');
  if (!cell) return;
  const i = +cell.dataset.i, m = S.list[i];
  if (e.shiftKey && S.anchor >= 0) {
    const [a, b] = [Math.min(S.anchor, i), Math.max(S.anchor, i)];
    for (let k = a; k <= b; k++) S.sel.add(S.list[k].id);
    refreshCells(); return;
  }
  if (e.target.closest('[data-ck]') || e.ctrlKey || S.sel.size) {
    S.sel.has(m.id) ? S.sel.delete(m.id) : S.sel.add(m.id);
    S.anchor = i; refreshCells(); return;
  }
  openViewer(i);
});
$('#content').addEventListener('contextmenu', e => {
  const cell = e.target.closest('.cell');
  if (!cell) return;
  e.preventDefault();
  const m = S.list[+cell.dataset.i];
  if (!S.sel.has(m.id)) { S.sel.clear(); S.sel.add(m.id); S.anchor = +cell.dataset.i; refreshCells(); }
  showMenu(e.clientX, e.clientY, selMenu());
});
function selIds() { return [...S.sel]; }
function updateSelbar() {
  $('#selbar').hidden = !S.sel.size;
  $('#selCount').textContent = `${S.sel.size}件 選んでいます`;
}
function selMenu() {
  const ids = selIds();
  return [
    { label: '大きく見る', fn: () => { const i = S.list.findIndex(x => x.id === ids[0]); if (i >= 0) openViewer(i); } },
    { label: '♥ お気に入りにする／外す', fn: () => toggleFav(ids) },
    { label: '★ 評価…', fn: () => rateMenu(ids) },
    { label: 'ラベルを付ける…', fn: () => addLabel(ids) },
    { sep: true },
    { label: 'エクスプローラーで表示', fn: () => api('/api/reveal', { id: ids[0] }) },
    { label: 'ほかのアプリで開く', fn: () => api('/api/open', { id: ids[0] }) },
    { sep: true },
    { label: `ごみ箱へ（${ids.length}件）`, fn: () => trashIds(ids) },
  ];
}
$('#selbar').onclick = e => {
  const a = e.target.closest('[data-sa]')?.dataset.sa;
  if (!a) return;
  const ids = selIds();
  if (a === 'fav') toggleFav(ids);
  else if (a === 'rate') { const r = e.target.getBoundingClientRect(); showMenu(r.left, r.bottom + 4, rateItems(ids)); }
  else if (a === 'label') addLabel(ids);
  else if (a === 'reveal') api('/api/reveal', { id: ids[0] });
  else if (a === 'trash') trashIds(ids);
  else if (a === 'all') { S.list.forEach(x => S.sel.add(x.id)); refreshCells(); }
  else if (a === 'clear') { S.sel.clear(); refreshCells(); }
};

// ---------- ★・お気に入り・ラベル・ごみ箱 ----------
async function toggleFav(ids, on = null) {
  const ms = ids.map(id => S.byId.get(id)).filter(Boolean);
  if (on === null) on = !ms.every(m => m.fav);
  try { await api('/api/fav', { ids, fav: on }); } catch (e) { toast(e.message, true); return; }
  ms.forEach(m => { m.fav = on; });
  toast(on ? `お気に入りにしました（${ms.length}件）` : 'お気に入りから外しました');
  afterEdit();
}
async function setRating(ids, n) {
  try { await api('/api/rate', { ids, rating: n }); } catch (e) { toast(e.message, true); return; }
  ids.forEach(id => { const m = S.byId.get(id); if (m) m.rating = n; });
  toast(n ? `★${n} にしました` : '評価を消しました');
  afterEdit();
}
const rateItems = ids => [5, 4, 3, 2, 1, 0].map(n => ({ label: n ? '★'.repeat(n) + '☆'.repeat(5 - n) : '評価を消す', fn: () => setRating(ids, n) }));
function rateMenu(ids) { showMenu(innerWidth / 2 - 100, innerHeight / 2 - 100, rateItems(ids)); }
async function addLabel(ids) {
  const v = await ask(`${ids.length}件に付けるラベル（「;」で区切るといくつも）`, '付ける', { list: S.labelNames || [], placeholder: '旅行・家族 など' });
  if (!v) return;
  const add = v.split(/[;；]/).map(s => s.trim()).filter(Boolean);
  try { await api('/api/labels', { ids, add }); } catch (e) { toast(e.message, true); return; }
  ids.forEach(id => { const m = S.byId.get(id); if (m) m.labels = [...new Set([...m.labels, ...add])]; });
  toast(`「${add.join('・')}」を付けました`);
  afterEdit();
}
async function removeLabel(id, name) {
  try { await api('/api/labels', { ids: [id], remove: [name] }); } catch (e) { toast(e.message, true); return; }
  const m = S.byId.get(id); if (m) m.labels = m.labels.filter(x => x !== name);
  afterEdit();
}
async function trashIds(ids) {
  if (!ids.length) return;
  if (!await ask(`${ids.length}件を Windows のごみ箱へ移しますか？（ごみ箱から戻せます）`, 'ごみ箱へ')) return false;
  let r;
  try { r = await api('/api/trash', { ids }); } catch (e) { toast(e.message, true); return false; }
  const gone = new Set(ids);
  if (r.errors.length) { toast(`移せなかったもの ${r.errors.length}件:\n${r.errors.slice(0, 3).join('\n')}`, true); await loadMedia(); return true; }
  S.all = S.all.filter(x => !gone.has(x.id)); gone.forEach(id => { S.byId.delete(id); S.sel.delete(id); });
  toast(`${r.done}件をごみ箱へ移しました`);
  if (!$('#viewer').hidden) return true;
  render(true);
  return true;
}
function afterEdit() {   // ★・お気に入り・ラベルを変えたあと
  if (S.view === 'fav' || S.view === 'label' || S.search) { const st = $('#content').scrollTop; render(true); $('#content').scrollTop = st; draw(); }
  else refreshCells();
  renderNav();
  if (!$('#viewer').hidden) drawViewerBar();
}

// ---------- メニュー ----------
function showMenu(x, y, items) {
  const m = $('#menu');
  m.innerHTML = items.map((it, i) => it.sep ? '<hr>' : `<button data-mi="${i}">${esc(it.label)}</button>`).join('');
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + 'px'; m.style.top = Math.min(y, innerHeight - r.height - 8) + 'px';
  m.onclick = e => { const b = e.target.closest('[data-mi]'); if (!b) return; m.hidden = true; items[+b.dataset.mi].fn(); };
}
document.addEventListener('mousedown', e => { if (!e.target.closest('#menu')) $('#menu').hidden = true; });

// ---------- フォルダ ----------
function renderFolders(c) {
  const by = new Map();
  for (const x of S.all) { const e = by.get(x.folder) || { n: 0, last: null }; e.n++; if (!e.last || x.taken > e.last.taken) e.last = x; by.set(x.folder, e); }
  const q = normStr(S.search);
  let html = '';
  for (const root of S.roots) {
    const pre = root.toLowerCase();
    const fs = [...by.keys()].filter(f => (f.toLowerCase() === pre || f.toLowerCase().startsWith(pre + '\\')) && (!q || normStr(f).includes(q))).sort((a, b) => a.localeCompare(b, 'ja'));
    if (!fs.length) continue;
    html += `<div class="froot">${esc(root)}</div>` + fs.map(f => {
      const e = by.get(f), rel = f.slice(root.length).replace(/^\\/, '') || '（いちばん上）';
      const depth = rel.split('\\').length - 1;
      return `<div class="frow" data-folder="${esc(f)}" style="padding-left:${10 + depth * 18}px"><img src="/thumb/${e.last.id}?m=${e.last.mtime}" alt=""><div class="fm"><b>${esc(rel.split('\\').pop())}</b><small>${e.n}件 · ${fmtDate(e.last.taken, false)}まで</small></div></div>`;
    }).join('');
  }
  $('#viewSub').textContent = `${by.size}フォルダ`;
  c.innerHTML = `<div class="flist">${html || '<div class="empty"><p>見つかりませんでした。</p></div>'}</div>`;
}
$('#content').addEventListener('click', e => { const f = e.target.closest('[data-folder]'); if (f) navigate('folder', f.dataset.folder); });

// ---------- 同じファイル ----------
let dupTimer;
function renderDups(c) {
  api('/api/dups').then(st => {
    if (S.view !== 'dups') return;
    if (st.running) {
      $('#viewSub').textContent = '';
      c.innerHTML = `<div class="empty"><h2>同じファイルを探しています…</h2><p>${st.done.toLocaleString()} / ${st.total.toLocaleString()}</p></div>`;
      clearTimeout(dupTimer); dupTimer = setTimeout(() => { if (S.view === 'dups') renderDups(c); }, 800);
      return;
    }
    const groups = st.groups.map(g => g.map(id => S.byId.get(id)).filter(Boolean)).filter(g => g.length > 1);
    if (!st.ran) {
      c.innerHTML = `<div class="empty"><h2>同じファイルを探す</h2><p>中身がまったく同じ写真・動画（コピーしたものなど）を探して、まとめて整理できます。大きさが同じものだけ中身を読んで確かめます。</p><div class="row"><button class="primary" id="dupStart">探す</button></div></div>`;
      $('#dupStart').onclick = () => api('/api/dups/start', {}).then(() => renderDups(c));
      return;
    }
    const waste = groups.reduce((a, g) => a + g.slice(1).reduce((s, m) => s + m.size, 0), 0);
    $('#viewSub').textContent = groups.length ? `${groups.length}組 · 重なっている分 ${fmtSize(waste)}` : '';
    if (!groups.length) {
      c.innerHTML = `<div class="empty"><h2>同じファイルはありませんでした</h2><div class="row"><button id="dupStart">もう一度探す</button></div></div>`;
      $('#dupStart').onclick = () => api('/api/dups/start', {}).then(() => renderDups(c));
      return;
    }
    // はじめは、1 つ目（撮った日の情報がある・古い・名前が短いもの）を残し、ほかにチェック
    c.innerHTML = `<div class="dups"><p class="muted">チェックしたものをごみ箱へ移します（はじめは各組の 1 つ目を残すようにしています。緑の枠が残すもの）。</p>`
      + groups.map((g, gi) => `<div class="dgroup"><div class="dh">${g.length}つ · ${fmtSize(g[0].size)}</div><div class="ditems">${g.map((m, k) => `<div class="ditem${k ? '' : ' keep'}"><img src="/thumb/${m.id}?m=${m.mtime}" data-dview="${m.id}" alt=""><label><input type="checkbox" data-dck="${m.id}"${k ? ' checked' : ''}><span><b>${esc(m.name)}</b><br><span class="p">${esc(m.folder)}</span><br>${fmtDate(m.taken)}</span></label></div>`).join('')}</div></div>`).join('')
      + `<div class="dfoot"><button class="danger" id="dupTrash"></button><button class="ghost" id="dupAgain">もう一度探す</button></div></div>`;
    const upd = () => {
      const n = $$('[data-dck]:checked', c).length;
      $('#dupTrash').textContent = `チェックしたものをごみ箱へ（${n}件）`; $('#dupTrash').disabled = !n;
      $$('.ditem', c).forEach(d => d.classList.toggle('keep', !$('[data-dck]', d).checked));
    };
    c.onchange = e => {
      if (!e.target.matches('[data-dck]')) return;
      const box = e.target.closest('.ditems');
      if ($$('[data-dck]', box).every(x => x.checked)) { e.target.checked = false; toast('1 つは残してください（全部消すときは一覧から）'); }
      upd();
    };
    upd();
    $('#dupTrash').onclick = async () => {
      const ids = $$('[data-dck]:checked', c).map(x => +x.dataset.dck);
      if (await trashIds(ids) !== false) { st.groups = []; api('/api/dups/start', {}).then(() => renderDups(c)); }
    };
    $('#dupAgain').onclick = () => api('/api/dups/start', {}).then(() => renderDups(c));
    c.onclick = e => { const v = e.target.closest('[data-dview]'); if (v) { S.list = groups.flat(); openViewer(S.list.findIndex(x => x.id === +v.dataset.dview)); } };
  }).catch(e => toast(e.message, true));
}

// ---------- 大きく見る ----------
const V = { i: -1, scale: 1, fit: 1, x: 0, y: 0, slide: null, info: localStorage.getItem('ks.info') === '1' };
function openViewer(i) {
  if (i < 0 || i >= S.list.length) return;
  V.i = i;
  $('#viewer').hidden = false;
  showItem();
}
function closeViewer() {
  stopSlide();
  $('#viewer').hidden = true;
  $('#vStage').innerHTML = '';
  if (G.spacer) { scrollToIndex(V.i); draw(); }
}
async function showItem() {
  const m = S.list[V.i];
  if (!m) { closeViewer(); return; }
  const st = $('#vStage');
  drawViewerBar();
  if (m.video) {
    const d = await api('/api/media/' + m.id).catch(() => ({ playable: true }));
    if (S.list[V.i] !== m) return;
    st.innerHTML = d.playable
      ? `<video src="/file/${m.id}" controls autoplay poster="/thumb/${m.id}?m=${m.mtime}"></video>`
      : `<div class="noplay"><img src="/thumb/${m.id}?m=${m.mtime}" alt=""><p>この形式（${esc(m.ext.toUpperCase())}）はこの画面では流せません。</p><button class="primary" data-va="open">ほかのアプリで開く</button></div>`;
    const vd = $('video', st);
    if (vd) vd.onended = () => { if (V.slide) next(1); };
  } else {
    const big = ['heic', 'heif', 'tif', 'tiff'].includes(m.ext) ? `/preview/${m.id}?m=${m.mtime}` : `/file/${m.id}`;
    st.innerHTML = `<img alt="" draggable="false" src="/thumb/${m.id}?m=${m.mtime}">`;
    const img = $('img', st);
    const full = new Image();
    full.onload = () => { if (S.list[V.i] === m) { img.src = full.src; fitImage(); } };
    full.src = big;
    img.onload = fitImage;
  }
  if (V.info) drawInfo();
  // 次の写真を先に読んでおく
  const n = S.list[V.i + 1];
  if (n && !n.video) { const pre = new Image(); pre.src = ['heic', 'heif', 'tif', 'tiff'].includes(n.ext) ? `/preview/${n.id}?m=${n.mtime}` : `/file/${n.id}`; }
}
function drawViewerBar() {
  const m = S.list[V.i]; if (!m) return;
  $('#vName').textContent = m.name;
  $('#vDate').textContent = `${fmtDate(m.taken)}　${V.i + 1} / ${S.list.length}`;
  $('#vFav').classList.toggle('on', m.fav); $('#vFav').textContent = m.fav ? '♥' : '♡';
  $('#vStars').innerHTML = [1, 2, 3, 4, 5].map(n => `<span data-vstar="${n}" class="${n <= m.rating ? 'on' : ''}">★</span>`).join('');
  $('#vSlide').textContent = V.slide ? '❚❚ 止める' : '▶ スライドショー';
  $('#viewer').classList.toggle('info-open', V.info);
  $('#vInfo').hidden = !V.info;
  if (V.info) drawInfo();
}
// 写真の大きさ：はじめは画面に収める。ホイールで大きく（マウスの場所を中心に）、つかんで動かす、ダブルクリックで等倍と行き来
function fitImage() {
  const img = $('#vStage img'), st = $('#vStage');
  if (!img || !img.naturalWidth) return;
  const m = S.list[V.i];
  const w = m.w || img.naturalWidth, h = m.h || img.naturalHeight;
  img.style.width = w + 'px'; img.style.height = h + 'px'; img.style.maxWidth = img.style.maxHeight = 'none';
  V.fit = Math.min(1, st.clientWidth / w, st.clientHeight / h);
  V.scale = V.fit; V.w = w; V.h = h;
  V.x = (st.clientWidth - w * V.scale) / 2; V.y = (st.clientHeight - h * V.scale) / 2;
  applyZoom();
}
function applyZoom() { const img = $('#vStage img'); if (img) img.style.transform = `translate(${V.x}px, ${V.y}px) scale(${V.scale})`; }
function zoomAt(f, cx, cy) {
  const ns = Math.max(V.fit, Math.min(8, V.scale * f));
  V.x = cx - (cx - V.x) * ns / V.scale; V.y = cy - (cy - V.y) * ns / V.scale; V.scale = ns;
  if (ns === V.fit) { const st = $('#vStage'); V.x = (st.clientWidth - V.w * ns) / 2; V.y = (st.clientHeight - V.h * ns) / 2; }
  applyZoom();
}
$('#vStage').addEventListener('wheel', e => {
  if (!$('#vStage img') || S.list[V.i]?.video) return;
  e.preventDefault();
  const r = e.currentTarget.getBoundingClientRect();
  zoomAt(e.deltaY < 0 ? 1.2 : 1 / 1.2, e.clientX - r.left, e.clientY - r.top);
}, { passive: false });
$('#vStage').addEventListener('dblclick', e => {
  if (!$('#vStage img') || S.list[V.i]?.video) return;
  const r = e.currentTarget.getBoundingClientRect();
  zoomAt(V.scale > V.fit ? V.fit / V.scale : 1 / V.scale, e.clientX - r.left, e.clientY - r.top);
});
$('#vStage').addEventListener('pointerdown', e => {
  if (!$('#vStage img') || e.button !== 0 || V.scale <= V.fit) return;
  const st = e.currentTarget, sx = e.clientX - V.x, sy = e.clientY - V.y;
  st.classList.add('dragging'); st.setPointerCapture(e.pointerId);
  const mv = ev => { V.x = ev.clientX - sx; V.y = ev.clientY - sy; applyZoom(); };
  const up = () => { st.classList.remove('dragging'); st.removeEventListener('pointermove', mv); st.removeEventListener('pointerup', up); };
  st.addEventListener('pointermove', mv); st.addEventListener('pointerup', up);
});
window.addEventListener('resize', () => { if (!$('#viewer').hidden) fitImage(); });
function next(d) {
  const ni = V.i + d;
  if (ni < 0 || ni >= S.list.length) { if (V.slide) stopSlide(); return; }
  V.i = ni; showItem();
}
function startSlide() { V.slide = setInterval(() => { if (!S.list[V.i]?.video) next(1); }, 4000); drawViewerBar(); }
function stopSlide() { clearInterval(V.slide); V.slide = null; if (!$('#viewer').hidden) drawViewerBar(); }
async function drawInfo() {
  const m = S.list[V.i]; if (!m) return;
  let d;
  try { d = await api('/api/media/' + m.id); } catch { return; }
  if (S.list[V.i] !== m) return;
  const src = { exif: '写真の情報から', shell: 'Windows の情報から', file: 'ファイルの日付から（撮った日の情報がありません）' }[d.taken_src] || '';
  const rows = [['撮った日', `${fmtDate(d.taken)}<br><small class="muted">${src}</small>`], ['名前', esc(d.name)], ['場所', esc(d.folder)],
    ['大きさ', `${d.width && d.height ? `${d.width} × ${d.height}　` : ''}${fmtSize(d.size)}`], ...(d.duration ? [['長さ', fmtDur(d.duration)]] : []),
    ...(d.camera ? [['カメラ', esc(d.camera)]] : []), ['形式', esc(d.ext.toUpperCase())],
    ...(d.lat != null ? [['位置', `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}<br><button class="ghost" data-map style="padding:2px 6px;font-size:12px">地図で見る（ブラウザで開きます）</button>`]] : [])];
  $('#vInfo').innerHTML = `<dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>
    <div class="lbls">${m.labels.map(l => `<span class="lbl">${esc(l)}<button data-lrm="${esc(l)}" title="外す">✕</button></span>`).join('')}</div>
    <input id="vLabelIn" placeholder="＋ ラベルを足す（Enter）" list="vLabelList" autocomplete="off"><datalist id="vLabelList">${(S.labelNames || []).map(x => `<option value="${esc(x)}">`).join('')}</datalist>
    <div class="row"><button data-va="reveal">エクスプローラーで表示</button><button data-va="trash" class="danger">ごみ箱へ</button></div>`;
  const inp = $('#vLabelIn');
  inp.onkeydown = async e => {
    e.stopPropagation();
    if (e.key !== 'Enter' || !inp.value.trim()) return;
    const add = inp.value.split(/[;；]/).map(s => s.trim()).filter(Boolean);
    try { await api('/api/labels', { ids: [m.id], add }); } catch (er) { toast(er.message, true); return; }
    m.labels = [...new Set([...m.labels, ...add])]; afterEdit();
  };
  $('[data-map]', $('#vInfo'))?.addEventListener('click', () => window.open(`https://www.openstreetmap.org/?mlat=${d.lat}&mlon=${d.lon}#map=16/${d.lat}/${d.lon}`, '_blank'));
}
$('#vInfo').addEventListener('click', e => { const b = e.target.closest('[data-lrm]'); if (b) removeLabel(S.list[V.i].id, b.dataset.lrm); });
$('#viewer').addEventListener('click', async e => {
  const st = e.target.closest('[data-vstar]');
  const m = S.list[V.i];
  if (st && m) { const n = +st.dataset.vstar; setRating([m.id], m.rating === n ? 0 : n); return; }
  const a = e.target.closest('[data-va]')?.dataset.va;
  if (!a || !m) return;
  if (a === 'close') closeViewer();
  else if (a === 'prev') next(-1);
  else if (a === 'next') next(1);
  else if (a === 'fav') toggleFav([m.id]);
  else if (a === 'slide') V.slide ? stopSlide() : startSlide();
  else if (a === 'info') { V.info = !V.info; localStorage.setItem('ks.info', V.info ? '1' : '0'); drawViewerBar(); setTimeout(fitImage, 0); }
  else if (a === 'open') api('/api/open', { id: m.id });
  else if (a === 'reveal') api('/api/reveal', { id: m.id });
  else if (a === 'trash') viewerTrash();
  else if (a === 'more') { const r = e.target.getBoundingClientRect(); showMenu(r.left - 150, r.bottom + 4, [
    { label: 'ラベルを付ける…', fn: () => addLabel([m.id]) },
    { label: 'エクスプローラーで表示', fn: () => api('/api/reveal', { id: m.id }) },
    { label: 'ほかのアプリで開く', fn: () => api('/api/open', { id: m.id }) },
    { sep: true }, { label: 'ごみ箱へ', fn: () => viewerTrash() }]); }
});
async function viewerTrash() {
  const m = S.list[V.i];
  if (!await trashIds([m.id])) return;
  S.list.splice(V.i, 1);
  if (!S.list.length) { closeViewer(); render(true); return; }
  if (V.i >= S.list.length) V.i = S.list.length - 1;
  showItem(); G.spacer = null;
}

// ---------- キー ----------
document.addEventListener('keydown', e => {
  if (!$('#ask').hidden || e.target.matches('input, select, textarea')) return;
  if (!$('#viewer').hidden) {
    const m = S.list[V.i];
    if (e.key === 'Escape') { closeViewer(); render(!G.spacer); }
    else if (e.key === 'ArrowRight') next(1);
    else if (e.key === 'ArrowLeft') next(-1);
    else if (e.key === ' ' && !m?.video) { e.preventDefault(); V.slide ? stopSlide() : startSlide(); }
    else if (e.key.toLowerCase() === 'f' && m) toggleFav([m.id]);
    else if (e.key.toLowerCase() === 'i') $('[data-va="info"]').click();
    else if (/^[0-5]$/.test(e.key) && m) setRating([m.id], +e.key);
    else if (e.key === 'Delete' && m) viewerTrash();
    else return;
    e.preventDefault();
    return;
  }
  if (!$('#settings').hidden) { if (e.key === 'Escape') closeSettings(); return; }
  if (e.key === 'Escape' && S.sel.size) { S.sel.clear(); refreshCells(); }
  else if (e.key === 'a' && e.ctrlKey && G.spacer) { e.preventDefault(); S.list.forEach(x => S.sel.add(x.id)); refreshCells(); }
  else if (e.key === 'Delete' && S.sel.size) trashIds(selIds());
  else if (e.key === 'f' && e.ctrlKey) { e.preventDefault(); $('#search').focus(); }
});

// ---------- 上の操作 ----------
$('#nav').onclick = e => { const b = e.target.closest('[data-v]'); if (b) navigate(b.dataset.v); };
$('#labelNav').onclick = e => { const b = e.target.closest('[data-label]'); if (b) navigate('label', b.dataset.label); };
$('#labelNav').oncontextmenu = e => {
  const b = e.target.closest('[data-label]'); if (!b) return;
  e.preventDefault();
  const name = b.dataset.label;
  showMenu(e.clientX, e.clientY, [
    { label: '名前を変える…', fn: async () => { const v = await ask(`ラベル「${name}」の新しい名前`, '変える', { value: name }); if (v && v !== name) { await api('/api/labels', { rename: [name, v] }); await loadMedia(); } } },
    { label: 'このラベルを消す…', fn: async () => { if (await ask(`ラベル「${name}」を全部の写真・動画から外しますか？（写真・動画はそのまま）`, '外す')) { await api('/api/labels', { delete: name }); if (S.view === 'label') S.view = 'timeline'; await loadMedia(); } } },
  ]);
};
$('#btnBack').onclick = () => navigate(S.view === 'folder' ? 'folders' : (S.prev?.view && !['label', 'folder'].includes(S.prev.view) ? S.prev.view : 'timeline'));
let searchT;
$('#search').oninput = () => { clearTimeout(searchT); searchT = setTimeout(() => { S.search = $('#search').value.trim(); $('#content').scrollTop = 0; render(true); }, 200); };
$('#groupBy').value = S.group;
$('#groupBy').onchange = e => { S.group = e.target.value; localStorage.setItem('ks.group', S.group); render(true); };
const sortLabel = () => { $('#btnSort').textContent = S.asc ? '古い順' : '新しい順'; };
sortLabel();
$('#btnSort').onclick = () => { S.asc = !S.asc; localStorage.setItem('ks.asc', S.asc ? '1' : '0'); sortLabel(); render(true); };
$('#zoom').value = S.zoom;
$('#zoom').oninput = e => {
  S.zoom = +e.target.value; localStorage.setItem('ks.zoom', S.zoom);
  if (!G.spacer) return;
  const first = firstVisible(); layout(); for (const el of G.els.values()) el.remove(); G.els.clear(); scrollToIndex(first, false); draw();
};

// ---------- 設定 ----------
async function openSettings(addNow = false) {
  $('#settings').hidden = false;
  await drawSettings();
  if (addNow && S.canPick) addFolder();
}
function closeSettings() { $('#settings').hidden = true; }
async function drawSettings() {
  const st = await api('/api/status');
  S.canPick = st.pick;
  $('#verText').textContent = ` ${st.version}`;
  $('#folderList').innerHTML = st.folders.map(f => `<div><span>${esc(f)}</span><button class="ghost" data-frm="${esc(f)}">外す</button></div>`).join('') || '<p class="muted">まだありません。</p>';
  $('#folderPath').hidden = $('#btnAddPath').hidden = st.pick;
}
async function addFolder(path = '') {
  try {
    const r = await api('/api/folders/add', path ? { path } : {});
    if (r.ok) { toast('読み込んでいます…'); $('#folderPath').value = ''; }
  } catch (e) { toast(e.message, true); }
  drawSettings(); poll();
}
$('#btnSettings').onclick = () => openSettings();
$('#btnSetClose').onclick = closeSettings;
$('#settings').onclick = e => { if (e.target.id === 'settings') closeSettings(); };
$('#btnAddFolder').onclick = () => S.canPick ? addFolder() : $('#folderPath').focus();
$('#btnAddPath').onclick = () => { const p = $('#folderPath').value.trim(); if (p) addFolder(p); };
$('#folderPath').onkeydown = e => { if (e.key === 'Enter') $('#btnAddPath').click(); };
$('#folderList').onclick = async e => {
  const b = e.target.closest('[data-frm]'); if (!b) return;
  if (!await ask(`「${b.dataset.frm}」を読み込むフォルダから外しますか？（ファイルはそのまま。★やラベルも消えます）`, '外す')) return;
  await api('/api/folders/remove', { path: b.dataset.frm }); drawSettings(); poll();
};
$('#btnRescan').onclick = async () => { await api('/api/scan', {}); toast('読み込み直しています…'); poll(); };

// ---------- 読み込みの様子（裏で読み込んでいるあいだは、ときどき一覧を読み直す） ----------
let lastLoad = 0;
async function poll() {
  let st;
  try { st = await api('/api/status'); } catch { return; }
  S.canPick = st.pick;
  const sc = st.scan, th = st.thumbs;
  let html = '';
  if (sc.running) {
    const pct = sc.total ? Math.round(sc.done / sc.total * 100) : 0;
    html = `${sc.phase}… ${sc.total ? `${sc.done.toLocaleString()} / ${sc.total.toLocaleString()}` : `${sc.found.toLocaleString()}件`}<div class="bar"><i style="width:${pct}%"></i></div>`;
  } else if (th.running) {
    html = `サムネイルを作っています ${th.done.toLocaleString()} / ${th.total.toLocaleString()}<div class="bar"><i style="width:${Math.round(th.done / th.total * 100)}%"></i></div>`;
  } else if (sc.error) html = `読み込めませんでした：${esc(sc.error)}`;
  $('#scanStatus').innerHTML = html;
  if (st.ver !== S.ver && (!sc.running || Date.now() - lastLoad > 4000) && $('#viewer').hidden) {
    lastLoad = Date.now();
    const keep = $('#content').scrollTop;
    await loadMedia();
    $('#content').scrollTop = keep; draw();
  }
}
setInterval(poll, 1500);
loadMedia().then(poll);
