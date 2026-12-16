'use strict';
// Kasane（重）の画面：タイムライン・写真・動画・お気に入り・フォルダ・同じファイル・ラベル、大きく見る画面
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const normStr = s => String(s ?? '').normalize('NFKC').toLowerCase();
const fmtDur = s => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`; };
const fmtSize = b => b >= 1e9 ? (b / 1e9).toFixed(2) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';
const WD = ['日', '月', '火', '水', '木', '金', '土'];
const tu = m => `/thumb/${m.id}?m=${m.mtime}_${m.rot || 0}`;   // サムネイル（回すと別のもの）
const bigUrl = m => (m.rot || ['heic', 'heif', 'tif', 'tiff'].includes(m.ext)) ? `/preview/${m.id}?m=${m.mtime}_${m.rot || 0}` : `/file/${m.id}`;
const today = () => window.KS_TODAY ? new Date(window.KS_TODAY) : new Date();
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
    inp.type = input?.password ? 'password' : 'text';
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
  view: localStorage.getItem('ks.view') || 'timeline', arg: null,   // arg：ラベルの名前・フォルダの場所・アルバムの id・地名
  albums: [], places: [],
  search: '', group: localStorage.getItem('ks.group') || 'day', asc: localStorage.getItem('ks.asc') === '1',
  zoom: +localStorage.getItem('ks.zoom') || 170,
  mode: localStorage.getItem('ks.mode') === 'list' ? 'list' : 'grid',   // 並べ方：サムネイル・リスト
  sortKey: localStorage.getItem('ks.sortKey') || 'taken',               // リストで並べる列
  list: [], sel: new Set(), anchor: -1,
};
if (['label', 'folder', 'album', 'place', 'smart', 'game'].includes(S.view)) S.view = 'timeline';
const SUB_VIEWS = ['label', 'folder', 'album', 'place', 'smart', 'game'];

function fromRows(r) {
  const F = r.fields;
  const ix = Object.fromEntries(F.map((f, i) => [f, i]));
  S.folders = r.folders; S.roots = r.roots; S.rootsHidden = r.roots_hidden || 0;
  S.all = r.rows.map(a => ({
    id: a[ix.id], video: !!a[ix.video], taken: a[ix.taken], w: a[ix.w], h: a[ix.h], dur: a[ix.dur], rating: a[ix.rating], fav: !!a[ix.fav],
    folder: r.folders[a[ix.fi]], name: a[ix.name], ext: a[ix.ext], size: a[ix.size], labels: a[ix.labels] || [], mtime: a[ix.mtime],
    camera: a[ix.camera], gps: !!a[ix.gps], rot: a[ix.rot] || 0, place: r.places[a[ix.pl]] || '', fixed: !!a[ix.fixed], hidden: !!a[ix.hid], priv: !!a[ix.pv],
    cap: a[ix.cap] || 0, game: (r.games || [])[a[ix.gm]] || '',
  }));
  S.albums = r.albums || [];
  S.smart = r.smart || [];
  S.byId = new Map(S.all.map(m => [m.id, m]));   // 非表示のものも入れておく（非表示中の画面・戻すときに使う）
  S.priv = r.priv || { shown: false, count: 0, pin: false, folders: [] };
  if (!S.priv.shown) S.privOnly = false;
  splitHidden();
  S.ver = r.ver;
}
// 非表示にしたものは S.all（ふつうの画面・探す・思い出・場所など）から外して、S.hid へ
// 「隠したフォルダだけ」のときは、隠すフォルダの中のものだけにする（どの画面も）
function splitHidden() {
  let all = [...S.byId.values()];
  if (S.privOnly) all = all.filter(m => m.priv);
  S.all = all.filter(m => !m.hidden); S.hid = all.filter(m => m.hidden);
  S.vis = new Set(S.all.map(m => m.id));
}
const shownIds = ids => ids.filter(id => S.vis.has(id));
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
  folder: 'folder', フォルダ: 'folder', camera: 'camera', カメラ: 'camera', len: 'len', 長さ: 'len', date: 'date', 日付: 'date', name: 'name', 名前: 'name',
  place: 'place', 場所: 'place', 地名: 'place', game: 'game', ゲーム: 'game' };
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
      else if (['スクショ', 'スクリーンショット', 'screenshot'].includes(w)) t = x => x.cap === 1;
      else if (['録画', 'クリップ', 'clip', 'clips'].includes(w)) t = x => x.cap === 2;
      else if (['ゲーム', 'game', 'games'].includes(w)) t = x => x.cap > 0;
      else t = dateTest(w) || (x => normStr(`${x.name} ${x.folder} ${x.camera} ${x.place} ${x.labels.join(' ')} ${x.game}`).includes(w));
    } else if (k === 'type') t = ['動画', 'video'].includes(v) ? x => x.video : ['スクショ', 'screenshot'].includes(v) ? x => x.cap === 1 : ['録画', 'clip'].includes(v) ? x => x.cap === 2 : x => !x.video;
    else if (k === 'game') t = x => normStr(x.game).includes(v);
    else if (k === 'label') t = v.startsWith('=') ? x => x.labels.some(l => normStr(l) === v.slice(1)) : x => x.labels.some(l => normStr(l).includes(v));
    else if (k === 'rating') { const nt = numTest(v); t = nt ? x => nt(x.rating) : null; }
    else if (k === 'ext') t = x => normStr(x.ext) === v.replace(/^\./, '');
    else if (k === 'folder') t = x => normStr(x.folder).includes(v);
    else if (k === 'camera') t = x => normStr(x.camera).includes(v);
    else if (k === 'name') t = x => normStr(x.name).includes(v);
    else if (k === 'place') t = x => normStr(x.place).includes(v);
    else if (k === 'date') t = dateTest(v);
    else if (k === 'len') { const nt = numTest(v); t = nt ? x => x.video && nt(x.dur) : null; }
    if (!t) continue;
    tests.push(neg ? x => !t(x) : t);
  }
  return x => tests.every(t => t(x));
}

// ---------- 今の一覧 ----------
const VIEW_NAMES = { timeline: 'タイムライン', photos: '写真', videos: '動画', fav: 'お気に入り', folders: 'フォルダ', dups: '同じファイル',
  albums: 'アルバム', places: '場所', similar: '似た写真', hidden: '非表示中', captures: 'スクショ・録画', privs: '🔒 隠したフォルダ' };
const LIST_VIEWS = ['folders', 'dups', 'albums', 'places', 'similar', 'captures', 'privs'];   // 写真を並べない画面
const PARENT = { folder: 'folders', album: 'albums', place: 'places', smart: 'albums', game: 'captures' };
const smartOf = id => S.smart.find(a => a.id === id);
const gameName = g => g || 'その他（ゲーム名がわからないもの）';
S.hideCaps = localStorage.getItem('ks.hideCaps') === '1';   // スクショ・録画をタイムライン・写真・動画・思い出に出さない
const capsOut = xs => S.hideCaps ? xs.filter(x => !x.cap) : xs;
const albumOf = id => S.albums.find(a => a.id === id);
function currentList() {
  let xs = S.all;
  if (['timeline', 'photos', 'videos'].includes(S.view) && !S.search) xs = capsOut(xs);   // 探したときは出す
  if (S.view === 'photos') xs = xs.filter(x => !x.video);
  else if (S.view === 'videos') xs = xs.filter(x => x.video);
  else if (S.view === 'smart') { const a = smartOf(S.arg); xs = a ? xs.filter(makeFilter(a.q)) : []; }
  else if (S.view === 'game') xs = xs.filter(x => x.cap && gameName(x.game) === S.arg && (!S.capKind || x.cap === S.capKind));
  else if (S.view === 'fav') xs = xs.filter(x => x.fav);
  else if (S.view === 'label') xs = xs.filter(x => x.labels.includes(S.arg));
  else if (S.view === 'folder') { const a = S.arg.toLowerCase(), p = a + '\\'; xs = xs.filter(x => x.folder.toLowerCase() === a || S.deep && x.folder.toLowerCase().startsWith(p)); }
  else if (S.view === 'place') xs = xs.filter(x => x.place === S.arg);
  else if (S.view === 'hidden') xs = S.hid;
  else if (S.view === 'album') {   // アルバムは自分で決めた順のまま
    const a = albumOf(S.arg);
    xs = shownIds(a ? a.items : []).map(id => S.byId.get(id));
    if (S.search) { const f = makeFilter(S.search); xs = xs.filter(f); }
    return xs;
  }
  if (S.search) { const f = makeFilter(S.search); xs = xs.filter(f); }
  const key = S.mode === 'list' ? S.sortKey : 'taken', dir = S.asc ? 1 : -1;
  const val = SORTS[key] || SORTS.taken;
  xs = xs.slice().sort((a, b) => { const p = val(a), q = val(b); return (p < q ? -1 : p > q ? 1 : 0) * dir || (a.taken - b.taken) * dir || (a.name < b.name ? -1 : 1); });
  return xs;
}
const SORTS = { taken: x => x.taken, name: x => normStr(x.name), px: x => x.w * x.h || (x.video ? x.dur : 0), size: x => x.size, place: x => x.place || '\uffff',
  rating: x => x.rating * 2 + x.fav, folder: x => normStr(x.folder) };
const grouped = () => S.view !== 'album' && (S.mode !== 'list' || S.sortKey === 'taken');   // 日付の見出しで分けるか
const groupKey = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}` : S.group === 'month' ? `${d.getFullYear()}-${d.getMonth()}` : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`; };
const shortLabel = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}年` : S.group === 'month' ? `${d.getFullYear() % 100}年${d.getMonth() + 1}月`
  : d.getFullYear() === new Date().getFullYear() ? `${d.getMonth() + 1}/${d.getDate()}（${WD[d.getDay()]}）` : `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`; };
const groupLabel = ts => { const d = new Date(ts * 1000); return S.group === 'year' ? `${d.getFullYear()}年` : S.group === 'month' ? `${d.getFullYear()}年${d.getMonth() + 1}月` : fmtDate(ts, false); };

// push=true：今の画面を「戻る」の履歴に積む（ブラウザのように。進む履歴は消える）。同じ画面へは積まない
S.back = []; S.fwd = [];
function navigate(view, arg = null, push = true, scroll = 0) {
  if (view !== S.view || arg !== S.arg) {
    if (push) {
      S.back.push({ view: S.view, arg: S.arg, scroll: $('#content').scrollTop, search: S.search });
      if (S.back.length > 100) S.back.shift();
      S.fwd = [];
    }
    S.prev = { view: S.view, arg: S.arg };
    S.view = view; S.arg = arg; S.sel.clear();
    if (view === 'privs') S.privTrail = true; else if (view !== 'folder') S.privTrail = false;   // 隠したフォルダから入ったら、戻るでそこへ
    if (!SUB_VIEWS.includes(view)) localStorage.setItem('ks.view', view);
  }
  $('#content').scrollTop = 0;
  render(true);
  if (scroll) { $('#content').scrollTop = scroll; draw(); }   // 戻る・進むでは見ていた場所へ
}
// 戻れる画面か（消したアルバム・隠したフォルダなどは飛ばす）
function historyOk(h) {
  if (h.view === S.view && h.arg === S.arg) return false;
  if (h.view === 'album') return !!albumOf(h.arg);
  if (h.view === 'smart') return !!smartOf(h.arg);
  if (h.view === 'privs') return !!(S.priv?.shown && S.priv.count);
  if (h.view === 'label') return (S.labelNames || []).includes(h.arg);
  if (h.view === 'folder') { const a = String(h.arg).toLowerCase(); return S.all.some(x => x.folder.toLowerCase() === a || x.folder.toLowerCase().startsWith(a + '\\')); }
  if (h.view === 'place') return S.all.some(x => x.place === h.arg);
  return true;
}
// 戻る・進む（マウスの横のボタン・Alt+←→・Backspace）。大きく見る画面・設定を開いていれば、まずそれを閉じる
function goHistory(dir) {
  if (!$('#ask').hidden || ['#dateDlg', '#exportDlg', '#importDlg', '#propDlg'].some(d => $(d) && !$(d).hidden)) return;
  if (dir < 0 && !$('#viewer').hidden) { if (V.full) viewerFull(false); closeViewer(); render(!G.spacer); return; }
  if (dir < 0 && !$('#settings').hidden) { closeSettings(); return; }
  if (!$('#viewer').hidden || !$('#settings').hidden) return;
  const from = dir < 0 ? S.back : S.fwd, to = dir < 0 ? S.fwd : S.back;
  let h;
  while ((h = from.pop()) && !historyOk(h));
  if (!h) return;
  to.push({ view: S.view, arg: S.arg, scroll: $('#content').scrollTop, search: S.search });
  if ((h.search || '') !== S.search) { S.search = h.search || ''; $('#search').value = S.search; }
  navigate(h.view, h.arg, false, h.scroll);
}
const goBack = () => goHistory(-1), goForward = () => goHistory(1);
// マウスの「戻る」(button 3)・「進む」(button 4)。WebView2 自身のページ移動は止める
for (const ev of ['mousedown', 'auxclick']) window.addEventListener(ev, e => { if (e.button === 3 || e.button === 4) e.preventDefault(); }, true);
window.addEventListener('mouseup', e => {
  if (e.button !== 3 && e.button !== 4) return;
  e.preventDefault();
  $('#menu').hidden = true;
  e.button === 3 ? goBack() : goForward();
}, true);
document.addEventListener('keydown', e => {
  const alt = e.altKey && !e.ctrlKey && !e.metaKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight');
  const bs = e.key === 'Backspace' && !e.altKey && !e.ctrlKey && !e.metaKey;
  if (!alt && !bs) return;
  if (e.target.closest?.('input, textarea, select, [contenteditable]')) return;
  e.preventDefault(); e.stopPropagation();
  e.key === 'ArrowRight' ? goForward() : goBack();
}, true);

// テレビ（DLNA）にも隠したもの・非表示を見せている時間：上に出しっぱなしにする
let dlnaEnd = 0;
function dlnaLeft() { return Math.max(0, Math.round((dlnaEnd - Date.now()) / 1000)); }
function drawDlnaBadge() {
  if (S.priv && 'dlna_left' in S.priv && S.priv._dlnaSeen !== S.priv) { dlnaEnd = Date.now() + S.priv.dlna_left * 1000; S.priv._dlnaSeen = S.priv; }
  const left = dlnaLeft();
  $('#dlnaBadge').hidden = !left;
  if (left) $('#dlnaInfo').textContent = `📺 テレビに隠したものを見せています（あと ${Math.ceil(left / 60)} 分）`;
}
setInterval(() => { const was = !$('#dlnaBadge').hidden; drawDlnaBadge(); if (was && $('#dlnaBadge').hidden && !$('#settings').hidden) drawPriv(); }, 15000);
$('#dlnaX').onclick = () => privAct({ action: 'dlna_close' }).then(ok => { if (ok) toast('テレビに見せるのをやめました'); });
$('#dlnaInfo').onclick = () => openSettings(false, 'priv');
function drawPrivBadge() {
  drawDlnaBadge();
  const b = $('#privBadge');
  b.hidden = !(S.priv?.shown && S.priv.count);
  b.classList.toggle('only', !!S.privOnly);
  $('#privOnly').textContent = S.privOnly ? '隠したフォルダだけ表示中' : '隠したフォルダを表示中';
  $('#privOnly').title = S.privOnly ? '押すと全部を出す（Ctrl+Shift+J）' : '押すと隠したフォルダの中だけにする（Ctrl+Shift+J）';
}
function setPrivOnly(on) {
  if (on && !S.priv.shown) return;
  const v = S.view;
  S.privOnly = on; S.sel.clear(); splitHidden();
  if (v === 'folder' && !S.all.some(x => x.folder.toLowerCase().startsWith(S.arg.toLowerCase()))) navigate('folders');
  else { $('#content').scrollTop = 0; render(true); }
  toast(on ? '隠したフォルダの中だけを出しています（Ctrl+Shift+J で全部に戻す）' : '全部を出しています');
}
function renderNav() {
  drawPrivBadge();
  const parent = PARENT[S.view] || S.view;
  $$('#nav [data-v]').forEach(b => b.classList.toggle('on', b.dataset.v === parent));
  $('#nAlb').textContent = (S.albums.length + S.smart.length) || '';
  $('#albumHead').hidden = !S.albums.length && !S.smart.length;
  $('#albumNav').innerHTML = S.albums.slice(0, 30).map(a => `<button data-album="${a.id}" class="${S.view === 'album' && S.arg === a.id ? 'on' : ''}"><span>${esc(a.name)}</span><span class="n">${shownIds(a.items).length}</span></button>`).join('')
    + S.smart.slice(0, 30).map(a => `<button data-smart="${a.id}" class="${S.view === 'smart' && S.arg === a.id ? 'on' : ''}" title="条件：${esc(a.q)}"><span>⚡ ${esc(a.name)}</span></button>`).join('');
  const nc = S.all.filter(x => x.cap).length; $('#nCap').textContent = nc || '';
  $('#nAll').textContent = S.all.length || '';
  $('#nPhoto').textContent = S.all.filter(x => !x.video).length || '';
  $('#nVideo').textContent = S.all.filter(x => x.video).length || '';
  $('#nFav').textContent = S.all.filter(x => x.fav).length || '';
  $('#navPriv').hidden = !(S.priv?.shown && S.priv.count);   // 隠しているあいだは入口ごと出さない
  $('#nPriv').textContent = S.priv?.shown ? (S.all.filter(x => x.priv).length || '') : '';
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
  if (S.view === 'album' && !albumOf(S.arg)) { S.view = 'albums'; S.arg = null; }
  if (S.view === 'smart' && !smartOf(S.arg)) { S.view = 'albums'; S.arg = null; }
  if (S.view === 'privs' && !(S.priv?.shown && S.priv.count)) { S.view = 'timeline'; S.arg = null; }
  const title = S.view === 'label' ? `ラベル「${S.arg}」` : S.view === 'folder' ? S.arg.split('\\').pop()
    : S.view === 'album' ? albumOf(S.arg).name : S.view === 'place' || S.view === 'game' ? S.arg : S.view === 'smart' ? '⚡ ' + smartOf(S.arg).name : VIEW_NAMES[S.view];
  $('#viewTitle').textContent = title;
  $('#btnBack').hidden = !SUB_VIEWS.includes(S.view);
  const gridView = !LIST_VIEWS.includes(S.view);
  $('#groupBy').hidden = !gridView || !grouped();
  $('#btnSort').hidden = !gridView || S.view === 'album' || S.mode === 'list';
  $('#zoom').hidden = !gridView || S.mode === 'list';
  $('#btnMode').hidden = !gridView;
  drawModeBtn();
  drawViewActions();
  if (!S.roots.length && !S.rootsHidden && S.ver >= 0) {
    $('#viewSub').textContent = '';
    c.innerHTML = `<div class="empty"><h2>写真・動画のフォルダを選んでください</h2><p>選んだフォルダの中（下のフォルダも）の写真・動画を、撮った日ごとに並べます。ファイルを動かしたり書き換えたりはしません。</p><div class="row"><button class="primary" id="emptyAdd">＋ フォルダを選ぶ</button></div></div>`;
    $('#emptyAdd').onclick = () => openSettings(true);
    G.spacer = null; updateSelbar(); return;
  }
  if (S.view === 'folders') { renderFolders(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'privs') { renderPrivs(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'dups') { renderDups(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'similar') { renderSimilar(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'albums') { renderAlbums(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'places') { renderPlaces(c); G.spacer = null; updateSelbar(); return; }
  if (S.view === 'captures') { renderCaptures(c); G.spacer = null; updateSelbar(); return; }
  if (rebuild || !G.spacer || !c.contains(G.spacer)) {
    S.list = currentList();
    const nv = S.list.filter(x => x.video).length;
    $('#viewSub').textContent = S.list.length ? `${S.list.length.toLocaleString()}件${nv && nv < S.list.length ? `（動画 ${nv}）` : ''}` : '';
    const fstrip = S.view === 'folder' ? folderStrip() : '';
    if (!S.list.length && !fstrip.includes('data-sub')) {
      c.innerHTML = fstrip + `<div class="empty"><p>${S.search ? '見つかりませんでした。' : S.view === 'fav' ? 'お気に入りはまだありません。写真を大きく見て ♡ か F キーで付けられます。'
        : S.view === 'album' ? 'まだ空です。写真を選んで「アルバムへ」から足せます。'
        : S.view === 'hidden' ? '非表示にしたものはありません。<br>見せたくない写真・動画は、選んで右クリック →「非表示にする」（または H キー）で、ふつうの画面・思い出・スマホで見る画面などから外せます。ファイルはそのままで、ここから戻せます。' : 'まだありません。'}</p></div>`;
      G.spacer = null; updateSelbar(); return;
    }
    c.innerHTML = (S.mode === 'list' ? listHead() : '') + '<div class="spacer"></div>';
    c.classList.toggle('lst', S.mode === 'list');
    G.spacer = $('.spacer', c); G.els = new Map();
    G.mem = S.view === 'timeline' && !S.search && S.mode !== 'list' ? memories() : [];
    G.top = G.mem.length ? 262 : 0;
    if (G.mem.length) G.spacer.insertAdjacentHTML('afterbegin', memHtml(G.mem));
    if (fstrip) { G.spacer.insertAdjacentHTML('afterbegin', fstrip); G.top = G.spacer.firstElementChild.offsetHeight + 4; }
    layout();
  }
  draw();
  updateSelbar();
}
function layout() {
  const fs = G.spacer && $('.fstrip', G.spacer); if (fs) G.top = fs.offsetHeight + 4;   // 幅が変わると下のフォルダの段の数も変わる
  if (S.mode === 'list') return layoutList();
  const ct = $('#content');
  const W = ct.clientWidth - 36, gap = 4;
  const cols = Math.max(1, Math.floor((W + gap) / (S.zoom + gap)));
  const cell = (W - gap * (cols - 1)) / cols;
  // 件数の少ない日は、同じ段に並べる（1 枚だけの日が続いても間が空かないように）
  const items = [];
  const L = S.list, step = cell + gap;
  const flat = S.view === 'album';   // アルバム：日付で分けない（自分で決めた順）
  let i = 0, next = G.top || 0, band = 0, c = 0, open = false;   // band：今の段の見出しの y、c：段の中の次の列、open：段に空きがある
  if (flat) next += 8;
  while (i < L.length) {
    const k = groupKey(L[i].taken);
    let j = i;
    while (j < L.length && (flat || groupKey(L[j].taken) === k)) j++;
    const len = j - i;
    if (!(open && c + len <= cols)) { band = next; c = 0; }
    const cy = band + (flat ? 0 : 44);
    if (!flat) items.push({ h: true, y: band, by: band, x: 18 + c * step, w: Math.min(len, cols - c) * step - gap, start: i, end: j, ts: L[i].taken, key: 'h' + i });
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
  G.items = items; G.cell = cell; G.cols = cols; G.step = step; G.flat = flat; G.list = false;
  G.spacer.style.height = (next + 30) + 'px';
}
// リスト：1 件 1 行。撮った日で並べているときは日付の見出しも入れる
const ROW = 46, LHEAD = 36;
function layoutList() {
  const W = $('#content').clientWidth - 36;
  const L = S.list, items = [], grp = grouped();
  let y = 6 + (G.top || 0);
  for (let i = 0; i < L.length;) {
    let j = i + 1;
    if (grp) { if (i) y += 12; const k = groupKey(L[i].taken); while (j < L.length && groupKey(L[j].taken) === k) j++; items.push({ h: true, y, by: y, x: 18, w: W, start: i, end: j, ts: L[i].taken, key: 'h' + i }); y += LHEAD; }
    else j = L.length;
    for (let q = i; q < j; q++) { items.push({ i: q, x: 18, y, by: y, key: 'c' + q }); y += ROW; }
    i = j;
  }
  let mx = 0;
  for (const it of items) { mx = Math.max(mx, it.y + (it.h ? LHEAD : ROW)); it.bot = mx; }
  G.items = items; G.cell = ROW; G.cols = 1; G.step = ROW; G.flat = !grp; G.list = true; G.w = W;
  const lh = $('.lhead'); if (lh) lh.style.width = (W + 36) + 'px';   // 見出しの列を行と同じ幅に（スクロールバーが出入りしても）
  G.spacer.style.height = (y + 30) + 'px';
}
const LCOLS = [['name', '名前'], ['taken', '撮った日'], ['px', '大きさ'], ['size', 'ファイル'], ['place', '場所'], ['rating', '評価'], ['', 'ラベル'], ['folder', 'フォルダ']];
function listHead() {
  const arrow = k => k === S.sortKey && S.view !== 'album' ? (S.asc ? ' ▲' : ' ▼') : '';
  return `<div class="lhead"><span></span>${LCOLS.map(([k, t]) => k && S.view !== 'album' ? `<button class="ghost" data-lsort="${k}">${t}${arrow(k)}</button>` : `<span>${t}</span>`).join('')}</div>`;
}
$('#content').addEventListener('click', e => {
  const b = e.target.closest('[data-lsort]'); if (!b) return;
  const k = b.dataset.lsort;
  if (k === S.sortKey) S.asc = !S.asc; else { S.sortKey = k; S.asc = ['name', 'place', 'folder'].includes(k); }
  localStorage.setItem('ks.sortKey', S.sortKey); localStorage.setItem('ks.asc', S.asc ? '1' : '0'); sortLabel();
  $('#content').scrollTop = 0; render(true);
});
function rowEl(it) {
  const m = S.list[it.i];
  const el = document.createElement('div');
  el.className = 'cell row' + (S.sel.has(m.id) ? ' sel' : '');
  el.dataset.i = it.i;
  el.style.cssText = `width:${G.w}px;height:${ROW - 2}px;transform:translate(${it.x}px,${it.y}px)`;
  const d = new Date(m.taken * 1000);
  const when = `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`;
  el.innerHTML = `<span class="th"><img src="${tu(m)}" alt="" draggable="false" loading="lazy"><span class="ck" data-ck></span></span>`
    + `<span class="nm" title="${esc(m.name)}">${m.video ? '<i class="vd">▶</i>' : ''}${esc(m.name)}</span>`
    + `<span>${when}${m.fixed ? ' <i class="muted" title="Kasane で直した日付">✎</i>' : ''}</span>`
    + `<span>${m.video ? fmtDur(m.dur) + (m.w ? ` · ${m.w}×${m.h}` : '') : m.w ? `${m.w}×${m.h}` : ''}</span>`
    + `<span>${fmtSize(m.size)} <small class="muted">${esc(m.ext.toUpperCase())}</small></span>`
    + `<span title="${esc(m.place)}">${esc(m.place.replace(/（.+）$/, ''))}</span>`
    + `<span>${m.fav ? '<i class="fv">♥</i>' : ''}${m.rating ? `<i class="rt">${'★'.repeat(m.rating)}</i>` : ''}</span>`
    + `<span class="lb" title="${esc(m.labels.join('、'))}">${m.labels.map(l => `<i>${esc(l)}</i>`).join('')}</span>`
    + `<span class="fd" title="${esc(m.folder)}">${esc(m.folder.split('\\').pop())}</span>`;
  const img = $('img', el);
  img.onerror = () => img.remove();
  return el;
}
function drawModeBtn() {
  const b = $('#btnMode'), list = S.mode === 'list';
  b.innerHTML = list
    ? '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="3" width="6" height="6" rx="1"/><rect x="11" y="3" width="6" height="6" rx="1"/><rect x="3" y="11" width="6" height="6" rx="1"/><rect x="11" y="11" width="6" height="6" rx="1"/></svg>'
    : '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M7 5h10M7 10h10M7 15h10"/><circle cx="3.5" cy="5" r=".9" fill="currentColor"/><circle cx="3.5" cy="10" r=".9" fill="currentColor"/><circle cx="3.5" cy="15" r=".9" fill="currentColor"/></svg>';
  b.title = list ? 'サムネイルで並べる（L）' : 'リストで並べる（L）';
}
function setMode(mode) {
  if (mode === S.mode) return;
  const first = G.spacer ? firstVisible() : 0;
  S.mode = mode; localStorage.setItem('ks.mode', mode);
  render(true);
  if (G.spacer) { scrollToIndex(first, false); draw(); }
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
      el = it.h ? headEl(it) : G.list ? rowEl(it) : cellEl(it);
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
  el.className = 'gh' + (narrow ? ' narrow' : '') + (G.list ? ' lgh' : ''); el.style.cssText = `transform:translate(${it.x}px,${it.y}px);width:${it.w}px`;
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
  el.innerHTML = `<img src="${tu(m)}" alt="" draggable="false"><span class="ck" data-ck></span>`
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
  if (smooth === false) { c.scrollTop = Math.max(0, it.y - (G.list ? 0 : 50)); return; }
  if (it.y < c.scrollTop || it.y + G.cell > c.scrollTop + c.clientHeight) c.scrollTop = Math.max(0, it.y - c.clientHeight / 3);
}

// 押したとき：ふだんは大きく見る。選んでいるあいだ（○を押したあと）は選ぶ・外す。Ctrl・Shift でも選べる
$('#content').addEventListener('click', e => {
  if (Date.now() - (S.dragEnd || 0) < 300) return;
  const gs = e.target.closest('[data-gsel]');
  if (gs) { const [a, b] = gs.dataset.gsel.split(':').map(Number); const ids = S.list.slice(a, b).map(x => x.id); const allOn = ids.every(id => S.sel.has(id)); ids.forEach(id => allOn ? S.sel.delete(id) : S.sel.add(id)); refreshCells(); return; }
  const cell = e.target.closest('.spacer > .cell');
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
  $('[data-sa="unalbum"]').hidden = $('[data-sa="cover"]').hidden = S.view !== 'album';
  $('[data-sa="hide"]').textContent = S.view === 'hidden' ? '表示に戻す' : '非表示';
  $('[data-sa="hide"]').title = S.view === 'hidden' ? '' : 'ふつうの画面・思い出・スマホで見る画面などから外す（ファイルはそのまま。整理 →「非表示中」で戻せる）';
}
function selMenu() {
  const ids = selIds();
  return [
    { label: '大きく見る', fn: () => { const i = S.list.findIndex(x => x.id === ids[0]); if (i >= 0) openViewer(i); } },
    { label: '♥ お気に入りにする／外す', fn: () => toggleFav(ids) },
    { label: '★ 評価…', fn: () => rateMenu(ids) },
    { label: 'ラベルを付ける…', fn: () => addLabel(ids) },
    { label: 'アルバムへ…', fn: () => albumMenu(ids, innerWidth / 2 - 100, innerHeight / 3) },
    ...(S.view === 'album' ? [{ label: 'このアルバムから外す', fn: () => albumRemove(ids) }, { label: '表紙にする', fn: () => albumCover(ids[0]) }] : []),
    { sep: true },
    { label: '右へ回す', fn: () => rotate(ids, 90) },
    { label: '左へ回す', fn: () => rotate(ids, -90) },
    { label: '撮った日を直す…', fn: () => openDate(ids) },
    { label: '書き出す…', fn: () => openExport(ids) },
    { sep: true },
    S.view === 'hidden' ? { label: `表示に戻す（${ids.length}件）`, fn: () => setHidden(ids, false) } : { label: `非表示にする（${ids.length}件）`, fn: () => setHidden(ids, true) },
    { label: 'エクスプローラーで表示', fn: () => api('/api/reveal', { id: ids[0] }) },
    { label: 'ほかのアプリで開く', fn: () => api('/api/open', { id: ids[0] }) },
    { sep: true },
    { label: `ごみ箱へ（${ids.length}件）`, fn: () => trashIds(ids) },
    { label: `完全に消す（${ids.length}件）`, fn: () => trashIds(ids, true) },
  ];
}
$('#selbar').onclick = e => {
  const a = e.target.closest('[data-sa]')?.dataset.sa;
  if (!a) return;
  const ids = selIds();
  if (a === 'fav') toggleFav(ids);
  else if (a === 'rate') { const r = e.target.getBoundingClientRect(); showMenu(r.left, r.bottom + 4, rateItems(ids)); }
  else if (a === 'label') addLabel(ids);
  else if (a === 'album') { const r = e.target.getBoundingClientRect(); albumMenu(ids, r.left, r.bottom + 4); }
  else if (a === 'unalbum') albumRemove(ids);
  else if (a === 'cover') albumCover(ids[0]);
  else if (a === 'rotate') rotate(ids, 90);
  else if (a === 'date') openDate(ids);
  else if (a === 'export') openExport(ids);
  else if (a === 'hide') setHidden(ids, S.view !== 'hidden');
  else if (a === 'more') { const r = e.target.getBoundingClientRect(); showMenu(r.left, r.bottom + 4, selMenu()); }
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
// permanent：ごみ箱に入れずに消す（Shift+Delete）。ごみ箱がないドライブ（USB メモリ・NAS など）のものは、消す前に聞く
async function trashIds(ids, permanent = false) {
  if (!ids.length) return;
  if (!await ask(permanent ? `${ids.length}件を完全に消しますか？（ごみ箱に入れないので、元に戻せません）`
    : `${ids.length}件を Windows のごみ箱へ移しますか？（ごみ箱から戻せます）`, permanent ? '完全に消す' : 'ごみ箱へ')) return false;
  let r;
  try { r = await api('/api/trash', { ids, permanent }); } catch (e) { toast(e.message, true); return false; }
  const gone = [...r.ids], errors = [...r.errors];
  let kept = 0;
  if (r.nobin?.length) {
    if (await ask(`${r.nobin.length}件は、ごみ箱がないドライブ（USB メモリ・SD カード・NAS など）にあります。完全に消しますか？（元に戻せません）`, '完全に消す')) {
      try { const r2 = await api('/api/trash', { ids: r.nobin, permanent: true }); gone.push(...r2.ids); errors.push(...r2.errors); }
      catch (e) { errors.push(e.message); }
    } else kept = r.nobin.length;
  }
  gone.forEach(id => { S.byId.delete(id); S.sel.delete(id); }); splitHidden();
  if (errors.length) toast(`消せなかったもの ${errors.length}件:\n${errors.slice(0, 3).join('\n')}`, true);
  else if (!gone.length && kept) toast('ごみ箱がないドライブなので、消さずに残しました');
  else if (permanent) toast(`${gone.length}件を消しました`);
  else toast(`${gone.length}件をごみ箱へ移しました${r.nobin?.length ? kept ? `（${kept}件は残しました）` : `（うち ${r.nobin.length}件は完全に消しました）` : ''}`);
  if (!gone.length) return false;
  if (!$('#viewer').hidden) return true;
  render(true);
  return true;
}
// 非表示：ファイルはそのまま。Kasane のふつうの画面・探す・思い出・場所・アルバム・スマホで見る画面から外す
async function setHidden(ids, on) {
  if (!ids.length) return false;
  try { await api('/api/hide', { ids, hidden: on }); } catch (e) { toast(e.message, true); return false; }
  ids.forEach(id => { const m = S.byId.get(id); if (m) m.hidden = on; S.sel.delete(id); });
  splitHidden();
  toast(on ? `${ids.length}件を非表示にしました（整理 →「非表示中」で戻せます）` : `${ids.length}件を表示に戻しました`);
  if (!$('#viewer').hidden) return true;
  const st = $('#content').scrollTop; render(true); $('#content').scrollTop = st; draw();
  return true;
}
async function viewerHide() {   // 大きく見ているときは、外して次へ
  const m = S.list[V.i]; if (!m) return;
  if (!await setHidden([m.id], !m.hidden)) return;
  S.list.splice(V.i, 1); G.spacer = null;
  if (!S.list.length) { closeViewer(); render(true); return; }
  if (V.i >= S.list.length) V.i = S.list.length - 1;
  showItem();
}
function afterEdit() {   // ★・お気に入り・ラベルを変えたあと
  if (S.view === 'fav' || S.view === 'label' || S.search || LIST_VIEWS.includes(S.view) || (S.mode === 'list' && S.sortKey === 'rating')) { const st = $('#content').scrollTop; render(true); $('#content').scrollTop = st; draw(); }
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
// たどる：開いたフォルダの上に、パンくず（読み込むフォルダから）と下のフォルダを並べる。ふつうはそのフォルダの中だけを出す
S.deep = localStorage.getItem('ks.deep') === '1';
const rootOf = f => S.roots.find(r => f.toLowerCase() === r.toLowerCase() || f.toLowerCase().startsWith(r.toLowerCase() + '\\'));
function folderParent(f) {
  const r = rootOf(f);
  if (!r || f.toLowerCase() === r.toLowerCase()) return null;
  return f.slice(0, f.lastIndexOf('\\'));
}
function subFolders(f) {   // すぐ下のフォルダ：{path, n（下も全部）, last}
  const a = f.toLowerCase() + '\\', by = new Map();
  for (const x of S.all) {
    const lf = x.folder.toLowerCase();
    if (!lf.startsWith(a)) continue;
    const name = x.folder.slice(a.length).split('\\')[0];
    const path = f + '\\' + name;
    const e = by.get(name) || { path, name, n: 0, last: null };
    e.n++; if (!e.last || x.taken > e.last.taken) e.last = x;
    by.set(name, e);
  }
  return [...by.values()].sort((p, q) => p.name.localeCompare(q.name, 'ja', { numeric: true }));
}
function folderStrip() {
  const f = S.arg, r = rootOf(f) || f;
  const parts = [{ path: r, name: r.split('\\').pop() || r }];
  for (const seg of f.slice(r.length).split('\\').filter(Boolean)) parts.push({ path: parts[parts.length - 1].path + '\\' + seg, name: seg });
  const subs = subFolders(f);
  const direct = S.all.filter(x => x.folder.toLowerCase() === f.toLowerCase()).length;
  return `<div class="fstrip"><div class="crumbs"><button class="ghost" data-crumb="">フォルダ</button>${parts.map((p, i) => `<span>›</span>${i === parts.length - 1 ? `<b>${esc(p.name)}</b>` : `<button class="ghost" data-crumb="${esc(p.path)}">${esc(p.name)}</button>`}`).join('')}
    <small>${subs.length ? `フォルダ ${subs.length} · ` : ''}ここに ${direct}件</small></div>
    ${subs.length ? `<div class="subs">${subs.map(e => `<div class="sub" data-sub="${esc(e.path)}" title="${esc(e.path)}"><img src="${tu(e.last)}" alt=""><span><b>📁 ${esc(e.name)}</b><small>${e.n.toLocaleString()}件</small></span></div>`).join('')}</div>` : ''}
    ${!direct && !S.deep && subs.length ? '<p class="muted small">このフォルダには、じかに入っている写真・動画はありません（下のフォルダを開くか、右上の「下のフォルダの中も出す」）。</p>' : ''}</div>`;
}
$('#content').addEventListener('click', e => {
  const s = e.target.closest('[data-sub]'); if (s) { navigate('folder', s.dataset.sub); return; }
  const c = e.target.closest('[data-crumb]'); if (c) navigate(c.dataset.crumb ? 'folder' : 'folders', c.dataset.crumb || null);
});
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
      return `<div class="frow" data-folder="${esc(f)}" style="padding-left:${10 + depth * 18}px"><img src="${tu(e.last)}" alt=""><div class="fm"><b>${esc(rel.split('\\').pop())}</b><small>${e.n}件 · ${fmtDate(e.last.taken, false)}まで</small></div></div>`;
    }).join('');
  }
  $('#viewSub').textContent = `${by.size}フォルダ`;
  c.innerHTML = `<div class="flist">${html || '<div class="empty"><p>見つかりませんでした。</p></div>'}</div>`;
}
$('#content').addEventListener('click', e => { const f = e.target.closest('[data-folder]'); if (f) navigate('folder', f.dataset.folder); });

// ---------- 隠したフォルダ（見せているあいだだけ。隠すフォルダごとに、中の数と最後の 1 枚） ----------
const inFolder = (x, f) => { const a = x.folder.toLowerCase(), p = f.toLowerCase(); return a === p || a.startsWith(p + '\\'); };
const isPrivRoot = f => (S.priv?.folders || []).some(p => p.toLowerCase() === (f || '').toLowerCase());
function renderPrivs(c) {
  const fs = (S.priv.folders || []).slice().sort((a, b) => a.split('\\').pop().localeCompare(b.split('\\').pop(), 'ja', { numeric: true }));
  const q = normStr(S.search);
  const rows = fs.filter(f => !q || normStr(f).includes(q)).map(f => {
    const xs = S.all.filter(x => inFolder(x, f));
    const last = xs.reduce((a, x) => !a || x.taken > a.taken ? x : a, null);
    return `<div class="frow" data-pfolder="${esc(f)}" title="${esc(f)}">${last ? `<img src="${tu(last)}" alt="">` : '<span class="fimg-none">📁</span>'}<div class="fm"><b>${esc(f.split('\\').pop() || f)}</b>
      <small>${xs.length ? `${xs.length.toLocaleString()}件 · ${fmtDate(last.taken, false)}まで` : '写真・動画がありません（読み込むフォルダの外か、まだ読み込んでいないかもしれません）'} · ${esc(f)}</small></div></div>`;
  }).join('');
  const n = S.all.filter(x => x.priv).length;
  $('#viewSub').textContent = `${fs.length}フォルダ · ${n.toLocaleString()}件`;
  c.innerHTML = `<div class="flist"><div class="row privs-bar"><button data-privs="only">${S.privOnly ? '全部を出す' : '隠したものだけでタイムラインなどを見る'}<small> Ctrl+Shift+J</small></button>
      <button data-privs="hide" class="ghost">また隠す<small> Ctrl+Shift+H</small></button></div>
    ${rows || '<div class="empty"><p>見つかりませんでした。</p></div>'}</div>`;
}
$('#content').addEventListener('click', e => {
  const f = e.target.closest('[data-pfolder]'); if (f) { navigate('folder', f.dataset.pfolder); return; }
  const b = e.target.closest('[data-privs]'); if (!b) return;
  if (b.dataset.privs === 'hide') privHide();
  else { setPrivOnly(!S.privOnly); if (S.privOnly) navigate('timeline'); }
});
$('#content').addEventListener('contextmenu', e => {
  const f = e.target.closest('[data-folder]'); if (!f) return;
  e.preventDefault();
  const p = f.dataset.folder;
  showMenu(e.clientX, e.clientY, [
    { label: '開く', fn: () => navigate('folder', p) },
    { label: 'このフォルダを隠す…', fn: () => privAddFolder(p) },
    { label: 'エクスプローラーで開く', fn: () => { const m = S.all.find(x => x.folder === p); if (m) api('/api/reveal', { id: m.id }); } },
  ]);
});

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
    const groups = st.groups.map(g => shownIds(g).map(id => S.byId.get(id))).filter(g => g.length > 1);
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
      + groups.map((g, gi) => `<div class="dgroup"><div class="dh">${g.length}つ · ${fmtSize(g[0].size)}</div><div class="ditems">${g.map((m, k) => `<div class="ditem${k ? '' : ' keep'}"><img src="${tu(m)}" data-dview="${m.id}" alt=""><label><input type="checkbox" data-dck="${m.id}"${k ? ' checked' : ''}><span><b>${esc(m.name)}</b><br><span class="p">${esc(m.folder)}</span><br>${fmtDate(m.taken)}</span></label></div>`).join('')}</div></div>`).join('')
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
const V = { i: -1, scale: 1, fit: 1, x: 0, y: 0, slide: null, full: false, info: localStorage.getItem('ks.info') === '1' };
function openViewer(i) {
  if (i < 0 || i >= S.list.length) return;
  V.i = i; V.temp = false;
  $('#viewer').hidden = false;
  showItem();
}
function openViewerList(list, i) {   // 思い出・似た写真など、今の一覧と別の並びで見る
  S.list = list; G.spacer = null;
  openViewer(i); V.temp = true;
}
// 全画面：アプリの窓ごと画面いっぱいにする（ブラウザで開いているときは画面の全画面）。マウスを止めるとボタン・カーソルを隠す
async function viewerFull(on) {
  if (on === V.full) return;
  V.full = on;
  if (S.canPick) {   // アプリの窓：窓ごと全画面
    try { await api('/api/window', { full: on }); } catch (e) { V.full = false; toast('全画面にできませんでした：' + e.message, true); }
  } else {   // ブラウザで開いている：ブラウザの全画面（押したすぐあとに呼ぶ）
    try { if (on && !document.fullscreenElement) await document.documentElement.requestFullscreen(); else if (!on && document.fullscreenElement === document.documentElement) await document.exitFullscreen(); }
    catch { V.full = false; if (on) toast('全画面にできませんでした', true); }
  }
  $('#viewer').classList.toggle('full', V.full);
  $('#vFullBtn').textContent = V.full ? '⛶ 戻す' : '⛶';
  $('#vFullBtn').title = V.full ? '全画面をやめる（F11・Esc）' : '全画面（F11）';
  fullWake();
  setTimeout(fitImage, 120);
}
let fullT = 0, fullOverUi = false;
function fullWake() {
  $('#viewer').classList.remove('idle'); clearTimeout(fullT);
  if (!V.full || $('#viewer').hidden) return;
  fullT = setTimeout(() => { if (V.full && !$('#viewer').hidden && !fullOverUi) $('#viewer').classList.add('idle'); }, 2500);
}
$('#viewer').addEventListener('pointermove', e => { fullOverUi = !!e.target.closest('.v-top, .v-nav, .v-ctl, .v-cut, .v-info, .menu'); fullWake(); });
$('#viewer').addEventListener('pointerdown', fullWake);
document.addEventListener('fullscreenchange', () => {   // ブラウザで Esc などで全画面が終わったとき
  if (V.full && !document.fullscreenElement) { V.full = true; viewerFull(false); }
});
function closeViewer() {
  if (V.full) viewerFull(false);
  stopSlide(); cutClose();
  $('#viewer').hidden = true;
  pipKeep();
  $('#vStage').innerHTML = '';
  if (V.temp) { V.temp = false; const st = $('#content').scrollTop; render(true); $('#content').scrollTop = st; draw(); return; }
  if (G.spacer) { scrollToIndex(V.i); draw(); }
}
async function showItem() {
  const m = S.list[V.i];
  if (!m) { closeViewer(); return; }
  V.slideT = Date.now();   // スライドショーの時間は、出したときから
  const st = $('#vStage');
  drawViewerBar();
  pipKeep();
  const held = m.video && $$('#pipHold video').find(v => +v.dataset.id === m.id);
  if (held) {   // 小窓で流している動画に戻ってきた：そのまま続きを
    st.innerHTML = ''; st.append(held);
    held.onended = () => { if (V.slide) next(1); };
  } else if (m.video) {
    const d = await api('/api/media/' + m.id).catch(() => ({ playable: true }));
    if (S.list[V.i] !== m) return;
    pipKeep();
    if (d.playable) pipDrop();   // ほかの動画を開いたら、小窓の動画は止めて閉じる（2 つ同時に流さない）
    st.innerHTML = d.playable
      ? `<video src="/file/${m.id}" data-id="${m.id}" autoplay poster="${tu(m)}"></video>`
      : `<div class="noplay"><img src="${tu(m)}" alt=""><p>この形式（${esc(m.ext.toUpperCase())}）はこの画面では流せません。</p><button class="primary" data-va="open">ほかのアプリで開く</button></div>`;
    const vd = $('video', st);
    if (vd) vd.onended = () => { if (V.slide) next(1); };
  } else {
    // 先に読んでおいた写真ならそのまま出す。まだなら小さい絵を同じ大きさに広げて出しておき、読めたら差し替える（小さく出ないように）
    const big = bigUrl(m), ready = preReady(big);
    st.innerHTML = `<img alt="" draggable="false" src="${ready ? big : tu(m)}">`;
    const img = $('img', st);
    fitImage();
    img.onload = fitImage;
    if (!ready) {
      const full = preload(big);
      const swap = () => { if (S.list[V.i] === m && $('#vStage img') === img) { img.src = big; fitImage(); } };
      full.decode ? full.decode().then(swap, () => { if (full.complete && full.naturalWidth) swap(); }) : (full.onload = swap);
    }
  }
  vcBind();
  castFollow(m);
  if (V.info) drawInfo();
  // 次の写真（と前の写真）を先に読んでおく
  for (const d of [1, -1, 2]) { const n = S.list[V.i + d]; if (n && !n.video) preload(bigUrl(n)); }
}
// 先に読んだ写真（いくつかだけ持っておく）
const PRE = new Map();
function preload(url) {
  let im = PRE.get(url);
  if (!im) {
    im = new Image(); im.src = url; PRE.set(url, im);
    if (im.decode) im.decode().catch(() => { });
    while (PRE.size > 6) PRE.delete(PRE.keys().next().value);
  }
  return im;
}
const preReady = url => { const im = PRE.get(url); return !!(im && im.complete && im.naturalWidth); };
function drawViewerBar() {
  const m = S.list[V.i]; if (!m) return;
  $('#vName').textContent = m.name;
  $('#vDate').textContent = `${fmtDate(m.taken)}${m.place ? '　' + m.place : ''}　${V.i + 1} / ${S.list.length}`;
  $('#viewer').classList.toggle('outside', m.id < 0);
  if (m.id < 0) $('#vDate').insertAdjacentHTML('beforeend', '<span class="v-out" title="エクスプローラーから開いたファイル。★・ラベルなどは付けられません">ライブラリの外</span>');
  $('[data-va="rotate"]').hidden = m.video;
  $('[data-va="cut"]').hidden = !m.video;
  $('[data-va="pip"]').hidden = !m.video || !PIP;
  if (!m.video && !$('#vCut').hidden) cutClose();
  $('#vFav').classList.toggle('on', m.fav); $('#vFav').textContent = m.fav ? '♥' : '♡';
  $('#vStars').innerHTML = [1, 2, 3, 4, 5].map(n => `<span data-vstar="${n}" class="${n <= m.rating ? 'on' : ''}">★</span>`).join('');
  $('#vSlide').textContent = V.slide ? '❚❚ 止める' : '▶ スライドショー';
  const sv = $('#vStage video'); if (sv) sv.loop = VC.loop && !V.slide;   // スライドショーのあいだはくり返さない（終わったら次へ）
  $('#viewer').classList.toggle('info-open', V.info);
  $('#vInfo').hidden = !V.info;
  if (V.info) drawInfo();
}
// 写真の大きさ：はじめは画面に収める。ホイールで大きく（マウスの場所を中心に）、つかんで動かす、ダブルクリックで等倍と行き来
function fitImage() {
  const img = $('#vStage img'), st = $('#vStage');
  const m = S.list[V.i];
  if (!img || !(img.naturalWidth || m?.w && m?.h)) return;   // 大きさがわかっていれば、読み込む前から合わせておく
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
  if (!$('#vCut').hidden) cutClose();
  let ni = V.i + d;
  if (V.slide && SS.video === 'skip') while (S.list[ni]?.video) ni += d > 0 ? 1 : -1;   // スライドショーで動画を飛ばす
  if (ni < 0 || ni >= S.list.length) { if (V.slide) stopSlide(); return; }
  V.i = ni; showItem();
}
// スライドショー：写真は決めた秒数、動画は最後まで・はじめの何秒か・飛ばす。動画の音は消すこともできる（設定の「背景・スライドショー」）
const SS = { sec: +(localStorage.getItem('ks.ssSec') || 4), video: localStorage.getItem('ks.ssVideo') || 'full', mute: localStorage.getItem('ks.ssMute') === '1' };
function slideTick() {
  const m = S.list[V.i]; if (!m) return;
  const el = Date.now() - (V.slideT || 0), playing = m.video && $('#vStage video');
  if (!playing) { if (el >= SS.sec * 1000) next(1); }   // 写真（と、ここで流せない動画）
  else if (/^\d+$/.test(SS.video) && el >= +SS.video * 1000) next(1);   // 動画は、はじめの何秒かだけ
}
function startSlide() {
  V.slideT = Date.now();
  V.slide = setInterval(slideTick, 250);
  if (SS.video === 'skip' && S.list[V.i]?.video) next(1);
  drawViewerBar(); vcBind();
}
// 動画の操作バー：いつも出しておく（シークバー・くり返し・速さ・音量・全画面）
const VC = { loop: localStorage.getItem('ks.loop') === '1', rate: 1, vol: +(localStorage.getItem('ks.vol') ?? 1), muted: localStorage.getItem('ks.muted') === '1', seeking: false };
const fmtS = t => { t = Math.max(0, Math.floor(t || 0)); const h = Math.floor(t / 3600), mi = Math.floor(t / 60) % 60, s = t % 60; return (h ? h + ':' + String(mi).padStart(2, '0') : mi) + ':' + String(s).padStart(2, '0'); };
const vcVideo = () => $('#vStage video');
function vcBind() {
  const v = vcVideo();
  $('#vCtl').hidden = !v;
  if (!v) return;
  v.controls = false;
  v.loop = VC.loop && !V.slide;
  v.playbackRate = VC.rate;
  v.volume = Math.min(1, Math.max(0, VC.vol)); v.muted = S.cast || (V.slide && SS.mute) ? true : VC.muted;   // スライドショーの動画は音を消す（選んだとき）。テレビに出しているときは音はテレビから
  if (!v.dataset.vc) {
    v.dataset.vc = '1';
    ['timeupdate', 'play', 'pause', 'loadedmetadata', 'durationchange', 'volumechange', 'ratechange'].forEach(ev => v.addEventListener(ev, () => { if (v === vcVideo()) vcDraw(); }));
    v.addEventListener('click', () => { if (v === vcVideo()) vcToggle(); });
    v.addEventListener('dblclick', () => { if (v === vcVideo()) vcFull(); });
  }
  vcDraw();
}
function vcDraw() {
  const v = vcVideo(); if (!v) return;
  const d = isFinite(v.duration) ? v.duration : 0;
  $('#vcPlay').textContent = v.paused ? '▶' : '❚❚';
  $('#vcTime').textContent = `${fmtS(v.currentTime)} / ${fmtS(d)}`;
  if (!VC.seeking) $('#vcSeek').value = d ? Math.round(v.currentTime / d * 1000) : 0;
  $('#vcLoop').classList.toggle('on', VC.loop);
  $('#vcRate').textContent = VC.rate + '×';
  $('#vcMute').textContent = v.muted || !v.volume ? '🔇' : '🔊';
  $('#vcVol').value = v.muted ? 0 : Math.round(v.volume * 100);
}
function vcToggle() { const v = vcVideo(); if (v) v.paused ? v.play().catch(() => { }) : v.pause(); }
function vcSeekBy(s) { const v = vcVideo(); if (v) { v.currentTime = Math.max(0, Math.min((v.duration || 0) - 0.05, v.currentTime + s)); vcDraw(); } }
function vcLoopToggle() {
  VC.loop = !VC.loop; localStorage.setItem('ks.loop', VC.loop ? '1' : '0');
  const v = vcVideo(); if (v) v.loop = VC.loop && !V.slide;
  vcDraw(); toast(VC.loop ? 'くり返し流します' : 'くり返しをやめました');
}
function vcMuteToggle() {
  const v = vcVideo(); if (!v) return;
  if (v.muted || !v.volume) { v.muted = false; if (!v.volume) v.volume = 0.5; } else v.muted = true;
  VC.muted = v.muted; VC.vol = v.volume; localStorage.setItem('ks.muted', VC.muted ? '1' : '0'); localStorage.setItem('ks.vol', String(VC.vol));
}
function vcFull() {
  const v = vcVideo(); if (!v) return;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
  else v.requestFullscreen().catch(e => toast('全画面にできませんでした：' + e.message, true));
}
document.addEventListener('fullscreenchange', () => { const v = vcVideo(); if (v) v.controls = document.fullscreenElement === v; });   // 全画面のあいだは標準の操作を出す
$('#vcPlay').onclick = vcToggle;
$('#vcLoop').onclick = vcLoopToggle;
$('#vcMute').onclick = vcMuteToggle;
$('#vcFull').onclick = vcFull;
$('#vcRate').onclick = () => {
  const rs = [1, 1.25, 1.5, 2, 0.5];
  VC.rate = rs[(rs.indexOf(VC.rate) + 1) % rs.length];
  const v = vcVideo(); if (v) v.playbackRate = VC.rate;
  vcDraw();
};
$('#vcSeek').oninput = e => {
  const v = vcVideo(); if (!v || !v.duration) return;
  VC.seeking = true;
  v.currentTime = e.target.value / 1000 * v.duration;
  $('#vcTime').textContent = `${fmtS(v.currentTime)} / ${fmtS(v.duration)}`;
};
$('#vcSeek').onchange = () => { VC.seeking = false; vcDraw(); };
$('#vcVol').oninput = e => {
  const v = vcVideo(); if (!v) return;
  v.volume = e.target.value / 100; v.muted = false;
  VC.vol = v.volume; VC.muted = false; localStorage.setItem('ks.vol', String(VC.vol)); localStorage.setItem('ks.muted', '0');
};
// 小窓の中の ⏪ ⏩（10 秒）
if ('mediaSession' in navigator) {
  const pv = () => document.pictureInPictureElement || vcVideo();
  try {
    navigator.mediaSession.setActionHandler('seekbackward', () => { const v = pv(); if (v) v.currentTime = Math.max(0, v.currentTime - 10); });
    navigator.mediaSession.setActionHandler('seekforward', () => { const v = pv(); if (v) v.currentTime = Math.min((v.duration || 0) - 0.05, v.currentTime + 10); });
  } catch { }
}

// 小窓（ピクチャインピクチャ）：小窓で流している動画は、ほかの写真へ移っても・閉じても流れ続ける
const PIP = !!document.pictureInPictureEnabled;
function pipKeep() {   // ステージを入れ替える前に、小窓の動画だけ #pipHold へ逃がす
  const v = document.pictureInPictureElement;
  if (v && $('#vStage').contains(v)) { v.onended = null; $('#pipHold').append(v); }
}
async function pipToggle() {
  const v = $('#vStage video'); if (!v || !PIP) return;
  try {
    if (document.pictureInPictureElement === v) await document.exitPictureInPicture();
    else { await v.requestPictureInPicture(); if (v.paused) v.play().catch(() => { }); closeViewer(); }   // 小窓にしたら一覧へ戻る
  } catch (e) { toast('小窓にできませんでした：' + e.message, true); }
}
function pipDrop() {   // 隠すときなど：小窓をすぐ閉じる
  if (document.pictureInPictureElement) document.exitPictureInPicture().catch(() => { });
  $$('#pipHold video').forEach(v => { v.pause(); v.remove(); });
}
document.addEventListener('leavepictureinpicture', e => {
  const v = e.target;
  if (!$('#pipHold').contains(v)) return;
  // 「タブに戻る」で戻ったとき（流れたまま）は、その動画を大きく見る画面で続ける。✕ で閉じたとき（止まる）は片づける
  const i = S.list.findIndex(x => x.id === +v.dataset.id);
  if (!v.paused && i >= 0 && !document.hidden) { V.i = i; $('#viewer').hidden = false; showItem(); }
  else { v.pause(); v.remove(); }
}, true);
function stopSlide() { clearInterval(V.slide); V.slide = null; if (!$('#viewer').hidden) { drawViewerBar(); vcBind(); } }   // 動画の音も元に
async function drawInfo() {
  const m = S.list[V.i]; if (!m) return;
  let d;
  try { d = await api('/api/media/' + m.id); } catch { return; }
  if (S.list[V.i] !== m) return;
  const src = d.taken_user ? `Kasane で直した日付（元は ${fmtDate(d.taken)}）`
    : { exif: '写真の情報から', shell: 'Windows の情報から', name: 'ファイルの名前から', file: 'ファイルの日付から（撮った日の情報がありません）' }[d.taken_src] || '';
  const ins = S.albums.filter(a => a.items.includes(m.id));
  const rows = [['撮った日', `${fmtDate(m.taken)}<br><small class="muted">${esc(src)}</small> <button class="ghost tiny" data-va="date">直す</button>`],
    ...(d.place ? [['地名', esc(d.place)]] : []), ['名前', esc(d.name)], ['フォルダ', esc(d.folder)],
    ['大きさ', `${d.width && d.height ? `${d.width} × ${d.height}　` : ''}${fmtSize(d.size)}`], ...(d.duration ? [['長さ', fmtDur(d.duration)]] : []),
    ...(d.camera ? [['カメラ', esc(d.camera)]] : []), ['形式', esc(d.ext.toUpperCase())],
    ...(d.lat != null ? [['位置', `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}<br><button class="ghost tiny" data-map>地図で見る（ブラウザで開きます）</button>`]] : []),
    ...(ins.length ? [['アルバム', ins.map(a => esc(a.name)).join('、')]] : [])];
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
  if (st && m && m.id >= 0) { const n = +st.dataset.vstar; setRating([m.id], m.rating === n ? 0 : n); return; }
  const a = e.target.closest('[data-va]')?.dataset.va;
  if (!a || !m) return;
  if (m.id < 0 && !['close', 'prev', 'next', 'slide', 'info', 'open', 'reveal', 'pip', 'full', 'cast'].includes(a)) return;   // ライブラリの外：見るだけ
  if (a === 'close') closeViewer();
  else if (a === 'prev') next(-1);
  else if (a === 'next') next(1);
  else if (a === 'fav') toggleFav([m.id]);
  else if (a === 'slide') V.slide ? stopSlide() : startSlide();
  else if (a === 'full') viewerFull(!V.full);
  else if (a === 'info') { V.info = !V.info; localStorage.setItem('ks.info', V.info ? '1' : '0'); drawViewerBar(); setTimeout(fitImage, 0); }
  else if (a === 'open') api('/api/open', { id: m.id });
  else if (a === 'reveal') api('/api/reveal', { id: m.id });
  else if (a === 'trash') viewerTrash();
  else if (a === 'rotate') rotate([m.id], e.shiftKey ? -90 : 90);
  else if (a === 'date') openDate([m.id]);
  else if (a === 'cut') cutOpen();
  else if (a === 'pip') pipToggle();
  else if (a === 'cast') castMenu(e.target.closest('button'));
  else if (a === 'more') { const r = e.target.getBoundingClientRect(); showMenu(r.left - 150, r.bottom + 4, [
    { label: 'ラベルを付ける…', fn: () => addLabel([m.id]) },
    { label: 'アルバムへ…', fn: () => albumMenu([m.id], r.left - 150, r.bottom + 4) },
    { label: '左へ回す', fn: () => rotate([m.id], -90) },
    { label: '撮った日を直す…', fn: () => openDate([m.id]) },
    { label: '書き出す…', fn: () => openExport([m.id]) },
    { label: m.hidden ? '表示に戻す（H）' : '非表示にする（H）', fn: () => viewerHide() },
    { label: 'エクスプローラーで表示', fn: () => api('/api/reveal', { id: m.id }) },
    { label: 'ほかのアプリで開く', fn: () => api('/api/open', { id: m.id }) },
    { sep: true }, { label: 'ごみ箱へ', fn: () => viewerTrash() }, { label: '完全に消す（Shift+Delete）', fn: () => viewerTrash(true) }]); }
});
async function viewerTrash(permanent = false) {
  const m = S.list[V.i];
  if (!await trashIds([m.id], permanent) || S.byId.has(m.id)) return;
  S.list.splice(V.i, 1);
  if (!S.list.length) { closeViewer(); render(true); return; }
  if (V.i >= S.list.length) V.i = S.list.length - 1;
  showItem(); G.spacer = null;
}

// ---------- キー ----------
// F1：キー操作の一覧（どの画面からでも。もう一度 F1 か Esc で閉じる）
function keysDlg(show = $('#keysDlg').hidden) { $('#keysDlg').hidden = !show; if (show) $('#keysClose').focus(); }
$('#keysClose').onclick = () => keysDlg(false);
$('#keysDlg').onclick = e => { if (e.target.id === 'keysDlg') keysDlg(false); };
$('#btnKeys').onclick = () => keysDlg(true);
document.addEventListener('keydown', e => {
  if (e.key === 'F1') { e.preventDefault(); if ($('#ask').hidden) keysDlg(); return; }
  if (!$('#ask').hidden || e.target.matches('input, select, textarea')) return;
  const dlg = ['#keysDlg', '#dateDlg', '#exportDlg', '#importDlg'].find(d => !$(d).hidden);
  if (dlg) { if (e.key === 'Escape') $(dlg).hidden = true; return; }
  if (!$('#viewer').hidden) {
    const m0 = S.list[V.i], m = m0?.id >= 0 ? m0 : null;   // ライブラリの外のものは、★・回転などのキーを効かせない
    if (e.key === 'Escape') { if (document.fullscreenElement) return; if (V.full) { viewerFull(false); e.preventDefault(); return; } closeViewer(); render(!G.spacer); }
    else if (e.key === 'F11') viewerFull(!V.full);
    else if (e.shiftKey && (e.key === 'ArrowRight' || e.key === 'ArrowLeft') && vcVideo()) vcSeekBy(e.key === 'ArrowRight' ? 5 : -5);
    else if (e.key === ' ' && vcVideo()) vcToggle();
    else if (e.key.toLowerCase() === 'l' && vcVideo() && !e.ctrlKey) vcLoopToggle();
    else if (e.key.toLowerCase() === 'm' && vcVideo() && !e.ctrlKey) vcMuteToggle();
    else if (e.key === 'ArrowRight') next(1);
    else if (e.key === 'ArrowLeft') next(-1);
    else if (e.key === ' ' && !m0?.video) { e.preventDefault(); V.slide ? stopSlide() : startSlide(); }
    else if (e.key.toLowerCase() === 'f' && m) toggleFav([m.id]);
    else if (e.key.toLowerCase() === 'i') $('[data-va="info"]').click();
    else if (e.key.toLowerCase() === 'p' && m0?.video && !e.ctrlKey) pipToggle();
    else if (/^[0-5]$/.test(e.key) && m) setRating([m.id], +e.key);
    else if (e.key === 'Delete' && m) viewerTrash(e.shiftKey);
    else if (e.key.toLowerCase() === 'r' && m && !m.video) rotate([m.id], e.shiftKey ? -90 : 90);
    else if (e.key.toLowerCase() === 'h' && m && !e.ctrlKey) viewerHide();
    else if (e.key.toLowerCase() === 'x' && m?.video) $('#vCut').hidden ? cutOpen() : cutClose();
    else if (e.key === '[' && !$('#vCut').hidden) cutSet('start');
    else if (e.key === ']' && !$('#vCut').hidden) cutSet('end');
    else return;
    e.preventDefault();
    return;
  }
  if (!$('#settings').hidden) { if (e.key === 'Escape') closeSettings(); return; }
  if (e.key === 'Escape' && S.sel.size) { S.sel.clear(); refreshCells(); }
  else if (e.key === 'a' && e.ctrlKey && G.spacer) { e.preventDefault(); S.list.forEach(x => S.sel.add(x.id)); refreshCells(); }
  else if (e.key === 'Delete' && S.sel.size) trashIds(selIds(), e.shiftKey);
  else if (e.key === 'f' && e.ctrlKey) { e.preventDefault(); $('#search').focus(); }
  else if (e.key.toLowerCase() === 'b' && e.ctrlKey) { e.preventDefault(); toggleSide(); }
  else if (e.key.toLowerCase() === 'j' && e.ctrlKey && e.shiftKey) { e.preventDefault(); if (S.priv.shown) setPrivOnly(!S.privOnly); else privShow().then(() => { if (S.priv.shown) setPrivOnly(true); }); }
  else if (e.key.toLowerCase() === 'h' && e.ctrlKey && e.shiftKey) { e.preventDefault(); S.priv.shown ? privHide() : privShow(); }
  else if (e.key.toLowerCase() === 'h' && !e.ctrlKey && S.sel.size && G.spacer) setHidden(selIds(), S.view !== 'hidden');
  else if (e.key.toLowerCase() === 'l' && !e.ctrlKey && !$('#btnMode').hidden) setMode(S.mode === 'list' ? 'grid' : 'list');
});

// ---------- サイドバーを隠す ----------
function toggleSide(off = !document.body.classList.contains('side-off')) {
  document.body.classList.toggle('side-off', off);
  localStorage.setItem('ks.sideOff', off ? '1' : '0');
  const t = off ? 'サイドバーを出す' : 'サイドバーを隠す';
  $('#btnSide').title = t + '（Ctrl+B）';
  $('#btnSide').setAttribute('aria-label', t);
}
toggleSide(localStorage.getItem('ks.sideOff') === '1');
$('#btnSide').onclick = () => toggleSide();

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
$('#btnBack').onclick = () => S.view === 'folder' && isPrivRoot(S.arg) && S.priv.shown && S.privTrail ? navigate('privs') : S.view === 'folder' && folderParent(S.arg) ? navigate('folder', folderParent(S.arg)) : navigate(PARENT[S.view]
  || (S.prev?.view && !SUB_VIEWS.includes(S.prev.view) ? S.prev.view : 'timeline'));
$('#albumNav').onclick = e => { const b = e.target.closest('[data-album]'); if (b) navigate('album', +b.dataset.album); const sm = e.target.closest('[data-smart]'); if (sm) navigate('smart', +sm.dataset.smart); };
let searchT;
$('#search').oninput = () => { clearTimeout(searchT); searchT = setTimeout(() => { S.search = $('#search').value.trim(); $('#content').scrollTop = 0; render(true); }, 200); };
$('#groupBy').value = S.group;
$('#groupBy').onchange = e => { S.group = e.target.value; localStorage.setItem('ks.group', S.group); render(true); };
const sortLabel = () => { $('#btnSort').textContent = S.asc ? '古い順' : '新しい順'; };
sortLabel();
$('#btnSort').onclick = () => { S.asc = !S.asc; localStorage.setItem('ks.asc', S.asc ? '1' : '0'); sortLabel(); render(true); };
$('#btnMode').onclick = () => setMode(S.mode === 'list' ? 'grid' : 'list');
$('#zoom').value = S.zoom;
$('#zoom').oninput = e => {
  S.zoom = +e.target.value; localStorage.setItem('ks.zoom', S.zoom);
  if (!G.spacer) return;
  const first = firstVisible(); layout(); for (const el of G.els.values()) el.remove(); G.els.clear(); scrollToIndex(first, false); draw();
};

// ---------- 設定 ----------
// 画面全体で開く。左の項目で切り替える（前に開いていた項目を覚える）
function showSetTab(tab) {
  if (!$(`#settings section[data-sec="${tab}"]`)) tab = 'lib';
  $$('#setTabs button').forEach(b => b.classList.toggle('on', b.dataset.st === tab));
  $$('#settings section').forEach(s => { s.hidden = s.dataset.sec !== tab; });
  $('.set-main').scrollTop = 0;
  localStorage.setItem('ks.setTab', tab);
}
$('#setTabs').onclick = e => { const b = e.target.closest('[data-st]'); if (b) showSetTab(b.dataset.st); };
async function openSettings(addNow = false, tab = null) {
  showSetTab(addNow === true ? 'lib' : tab || localStorage.getItem('ks.setTab') || 'lib');
  $('#settings').hidden = false;
  await drawSettings();
  if (addNow === true && S.canPick) addFolder();
}
function closeSettings() { $('#settings').hidden = true; }
async function drawSettings() {
  const st = await api('/api/status');
  S.canPick = st.pick;
  $('#verText').textContent = `バージョン ${st.version}`;
  $('#aboutData').textContent = st.data || 'data フォルダ';
  const off = new Set((st.scan.offline || []).map(f => f.toLowerCase()));
  $('#folderList').innerHTML = st.folders.map(f => `<div><span>${esc(f)}${off.has(f.toLowerCase()) ? ' <b class="err-text">見つかりません</b>' : ''}</span>
    ${off.has(f.toLowerCase()) ? `<button class="ghost" data-freloc="${esc(f)}" title="ドライブの文字が変わった・別の PC に移したとき。★・ラベル・アルバムを引き継ぎます">場所を付け替える…</button>` : ''}<button class="ghost" data-frm="${esc(f)}">外す</button></div>`).join('') || '<p class="muted">まだありません。</p>';
  if (st.folders.some(f => off.has(f.toLowerCase()))) $('#folderList').insertAdjacentHTML('beforeend', '<p class="muted small">見つからないフォルダの写真・動画は、★・ラベル・アルバムを消さずに残してあります（一覧には出しません）。外付けのドライブならつないでから「読み込み直す」、場所が変わったなら「場所を付け替える」。</p>');
  if (st.folders_hidden) $('#folderList').insertAdjacentHTML('beforeend', `<p class="muted small">ほかに${st.folders_hidden}個（隠しているので出していません。「隠すフォルダ」で「いまだけ見せる」と出ます）</p>`);
  $('#folderPath').hidden = $('#btnAddPath').hidden = st.pick;
  drawWatch(st.watch);
  drawLan(await api('/api/lan'));
  drawPriv();
  drawMcp();
  drawMcpHttp();
  drawFreg();
  drawObs();
  drawTools();
}
// ---------- 新しい版があるか（GitHub の Releases に聞く。β 版もプレリリースとして出すので、一覧から下書きでない最新のものを） ----------
const verNum = v => String(v || '').split('.').map(n => parseInt(n, 10) || 0);
const verNewer = (a, b) => { const x = verNum(a), y = verNum(b); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };
async function fetchLatest() {
  const r = await fetch('https://api.github.com/repos/donnma777/kasane-media/releases?per_page=10', { headers: { Accept: 'application/vnd.github+json' } });
  if (!r.ok) throw new Error(`GitHub：${r.status}`);
  const rel = (await r.json()).filter(x => !x.draft && /^v?\d+\.\d+/.test(x.tag_name || ''))
    .sort((a, b) => verNewer(String(a.tag_name).replace(/^v/, ''), String(b.tag_name).replace(/^v/, '')) ? -1 : 1)[0];
  if (!rel) return { latest: '' };
  // ZIP を直接落とすリンク（リリースのページには、Kasane.exe の入っていない「Source code」も並んでいてまぎらわしいので）
  const zip = (rel.assets || []).find(a => /^Kasane-[\d.]+-win64\.zip$/.test(a.name)) || (rel.assets || []).find(a => /win64\.zip$/.test(a.name));
  return { latest: String(rel.tag_name || '').replace(/^v/, ''), page: rel.html_url || '', zip: zip ? zip.browser_download_url : '', zipName: zip ? zip.name : '', pre: !!rel.prerelease };
}
function saveLatest(u) { localStorage.setItem('ks.updateInfo', JSON.stringify(u)); localStorage.setItem('ks.updateAt', String(Date.now())); }
$('#btnUpdateCheck').onclick = async () => {
  const out = $('#updateResult');
  out.textContent = '確認しています…';
  try {
    const u = await fetchLatest(); saveLatest(u);
    out.innerHTML = u.latest && verNewer(u.latest, S.version || '0')
      ? `新しいバージョン <b>${esc(u.latest)}</b> があります。${u.zip ? `<a href="${esc(u.zip)}" target="_blank" rel="noopener">${esc(u.zipName)} をダウンロード ↓</a>（Kasane を終了して、同じ場所に上書きで展開）・<a href="${esc(u.page)}" target="_blank" rel="noopener">更新内容 ↗</a>` : `<a href="${esc(u.page)}" target="_blank" rel="noopener">ダウンロード ↗</a>（同じ場所に上書きで展開）`}`
      : `最新のバージョンです（${esc(S.version || u.latest)}）`;
    showUpdateNote(u);
  } catch (e) { out.textContent = '確認できませんでした：' + e.message; }
};
// 起動したときに確かめる（1 日 1 回まで。そのあいだは前の答えを使う）。新しい版があれば左下に出す。✕ でその版は出さない
$('#updateAuto').checked = localStorage.getItem('ks.updateAuto') !== '0';
$('#updateAuto').onchange = e => { localStorage.setItem('ks.updateAuto', e.target.checked ? '1' : '0'); if (!e.target.checked) $('#updateNote').hidden = true; };
function showUpdateNote(u) {
  const el = $('#updateNote');
  if (!u || !u.latest || !S.version || !verNewer(u.latest, S.version) || localStorage.getItem('ks.updateSkip') === u.latest || localStorage.getItem('ks.updateAuto') === '0') { el.hidden = true; return; }
  el.innerHTML = `<b>アップデートがあります（${esc(u.latest)}）</b>
    <div class="row">${u.zip ? `<a class="btn" href="${esc(u.zip)}" target="_blank" rel="noopener" title="${esc(u.zipName)}。Kasane を終了して、同じ場所に上書きで展開してください">ダウンロード ↓</a>` : ''}
      <a href="${esc(u.page)}" target="_blank" rel="noopener">更新内容</a><button class="ghost" data-skip title="このバージョンはもう知らせない">✕</button></div>`;
  el.hidden = false;
  el.querySelector('[data-skip]').onclick = () => { localStorage.setItem('ks.updateSkip', u.latest); el.hidden = true; };
}
async function autoUpdateCheck() {
  if (localStorage.getItem('ks.updateAuto') === '0') return;
  for (let n = 0; !S.version && n < 20; n++) await new Promise(r => setTimeout(r, 500));   // 版を読み終えるまで
  if (!S.version) return;
  let u = null;
  try { u = JSON.parse(localStorage.getItem('ks.updateInfo') || 'null'); } catch { /* 壊れていれば聞き直す */ }
  if (!u || Date.now() - (+localStorage.getItem('ks.updateAt') || 0) > 20 * 3600 * 1000) {
    try { u = await fetchLatest(); saveLatest(u); }
    catch { return; }   // つながらないときは黙っておく
  }
  showUpdateNote(u);
}
setTimeout(autoUpdateCheck, window.KS_UPDATE_DELAY ?? 5000);
// ---------- テレビに出す（Google Cast：Chromecast・Google TV・Nest Hub など） ----------
// 大きく見る画面で選ぶと、いま見ているものをテレビに出す。前・次・スライドショーでもテレビが一緒に替わる
S.cast = null;   // つないでいる機器 {name, …}
async function castMenu(btn) {
  const r = btn.getBoundingClientRect(), x = r.left - 160, y = r.bottom + 4;
  if (S.cast) {
    showMenu(x, y, [{ label: `📺 ${S.cast.name} に出しています`, fn: () => {} }, { sep: true },
      { label: 'いまのものをもう一度送る', fn: () => castFollow(S.list[V.i], true) },
      { label: 'テレビに出すのをやめる', fn: castStop }]);
    return;
  }
  toast('テレビを探しています…');
  let devs;
  try { devs = (await api('/api/cast/discover', {})).devices; } catch (e) { toast(e.message, true); return; }
  if (!devs.length) { toast('テレビが見つかりませんでした。同じ Wi-Fi につながっているか、テレビの電源が入っているか確かめてください', true); return; }
  $('#toast').hidden = true;
  showMenu(x, y, devs.map(d => ({ label: `📺 ${d.name}${d.model ? `（${d.model}）` : ''}`, fn: () => castStart(d) })));
}
async function castStart(d) {
  const m = S.list[V.i];
  toast(`${d.name} につないでいます…`);
  try { await api('/api/cast/connect', { device: d }); } catch (e) { toast(e.message, true); return; }
  S.cast = { name: d.name }; S.castCur = null;
  drawCast();
  await castFollow(m, true);
  castWatch();
}
async function castStop() {
  S.cast = null; S.castCur = null; drawCast();
  try { await api('/api/cast/disconnect', {}); } catch { }
  const v = vcVideo(); if (v) v.muted = VC.muted;
  toast('テレビに出すのをやめました');
}
function drawCast() {
  const b = $('#vCast');
  b.classList.toggle('on', !!S.cast);
  b.textContent = S.cast ? `📺 ${S.cast.name}` : '📺';
  b.title = S.cast ? `${S.cast.name} に出しています（押すとやめる・送り直す）` : 'テレビに出す（Chromecast・Google TV など）';
}
let castT = 0;
function castFollow(m, now = false) {
  if (!S.cast || !m) return;
  const v = m.video ? vcVideo() : null;
  if (v) { v.muted = true; castBindVideo(v, m); }   // 音はテレビから
  if (S.castCur === m.id && !now) return;
  clearTimeout(castT);
  return new Promise(res => { castT = setTimeout(async () => {   // 続けて送ったら最後のものだけ
    if (!S.cast || S.list[V.i] !== m) return res();
    if (m.id < 0) { toast('ライブラリの外のファイルはテレビに出せません', true); return res(); }
    S.castCur = m.id;
    try { await api('/api/cast/show', { id: m.id }); } catch (e) { toast(e.message, true); }
    res();
  }, now ? 0 : 250); });
}
// パソコンで動画を止めた・動かした・飛ばした：テレビも同じように
function castBindVideo(v, m) {
  if (v._castBound) return;
  v._castBound = true;
  const send = (action, value) => { if (S.cast && S.castCur === m.id) api('/api/cast/control', { action, value }).catch(() => { }); };
  v.addEventListener('pause', () => { if (!v.ended) send('PAUSE'); });
  v.addEventListener('play', () => send('PLAY'));
  v.addEventListener('seeked', () => send('SEEK', v.currentTime));
}
// つながりが切れていないか（テレビでほかのものを流した・電源を切った）
let castWT = 0;
function castWatch() {
  clearTimeout(castWT);
  castWT = setTimeout(async () => {
    if (!S.cast) return;
    try {
      const st = await api('/api/cast');
      if (!st.connected) { S.cast = null; S.castCur = null; drawCast(); toast('テレビとのつながりが切れました', true); return; }
      if (st.error && st.error !== S.castErr) { S.castErr = st.error; toast(st.error, true); }
    } catch { }
    castWatch();
  }, 5000);
}
// ---------- 配信（OBS）：ブラウザソースの URL を作る（見た目はこの PC に覚える） ----------
const OBS_KEYS = ['Src', 'Album', 'Label', 'Sec', 'Order', 'Fit', 'Bg', 'Cap', 'Place', 'Pos', 'Zoom', 'Video', 'Sound', 'Vmax', 'Caps'];
const OBS_DEF = { Src: 'all', Sec: '8', Order: 'shuffle', Fit: 'contain', Bg: 'blur', Cap: 'none', Pos: 'left', Vmax: '0' };
function obsConf() { try { return { ...OBS_DEF, ...JSON.parse(localStorage.getItem('ks.obs') || '{}') }; } catch { return { ...OBS_DEF }; } }
function obsUrl(c) {
  const q = new URLSearchParams({ src: c.Src, sec: c.Sec, order: c.Order, fit: c.Fit, bg: c.Bg, cap: c.Cap });
  if (c.Src === 'album' && c.Album) q.set('album', c.Album);
  if (c.Src === 'label' && c.Label) q.set('label', c.Label);
  if (c.Cap !== 'none' && c.Place) q.set('place', '1');
  if (c.Cap !== 'none' && c.Pos === 'right') q.set('pos', 'right');
  if (c.Zoom) q.set('zoom', '1');
  if (c.Video) { q.set('video', '1'); if (c.Sound) q.set('sound', '1'); if (+c.Vmax) q.set('vmax', c.Vmax); }
  if (c.Caps) q.set('caps', '1');
  return `${location.origin}/obs?${q}`;
}
async function drawObs() {
  const c = obsConf();
  $('#obsAlbum').innerHTML = S.albums.map(a => `<option value="${a.id}">${esc(a.name)}</option>`).join('') || '<option value="">（アルバムがありません）</option>';
  $('#obsLabel').innerHTML = (S.labelNames || []).map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('') || '<option value="">（ラベルがありません）</option>';
  for (const k of OBS_KEYS) { const el = $('#obs' + k); if (el.type === 'checkbox') el.checked = !!c[k]; else if (c[k] != null && [...el.options].some(o => o.value === String(c[k]))) el.value = String(c[k]); }
  $('#obsAlbum').hidden = c.Src !== 'album'; $('#obsLabel').hidden = c.Src !== 'label';
  $('#obsVidRow').hidden = !c.Video;
  $('#obsPlace').closest('label').hidden = $('#obsPos').hidden = c.Cap === 'none';
  const u = obsUrl({ ...c, Album: $('#obsAlbum').value, Label: $('#obsLabel').value });
  $('#obsUrl').value = u; $('#obsTry').href = u;
  try {
    const r = await api('/api/obs/list?' + new URL(u).searchParams);
    const nv = r.items.filter(x => x.v).length;
    $('#obsCount').textContent = r.items.length ? `いまの設定で流れるもの：${r.items.length.toLocaleString()}件${nv ? `（動画 ${nv}）` : ''}` : 'いまの設定で流れるものがありません。';
  } catch { $('#obsCount').textContent = ''; }
}
for (const k of OBS_KEYS) $('#obs' + k).onchange = e => {
  const c = obsConf();
  c[k] = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
  if (k === 'Src') { c.Album = $('#obsAlbum').value; c.Label = $('#obsLabel').value; }
  localStorage.setItem('ks.obs', JSON.stringify(c));
  drawObs();
};
$('#obsCopy').onclick = () => navigator.clipboard.writeText($('#obsUrl').value).then(() => toast('URL をコピーしました。OBS のブラウザソースに貼ってください'), () => { $('#obsUrl').select(); toast('コピーできませんでした。URL を選んだので Ctrl+C で', true); });
// ---------- フォルダの見張り ----------
function drawWatch(w) {
  if (!w) return;
  $('#watchOn').checked = w.on;
  $('#watchNote').textContent = w.on ? (w.watching ? 'エクスプローラーやほかのアプリで写真を入れても、「読み込み直す」を押さなくても出てきます。' : '見張れるフォルダがありません（見つからないフォルダは、つなげば見張ります）。') : 'オフのときは、開いたときと「読み込み直す」を押したときだけ読み込みます。';
}
$('#watchOn').onchange = async e => { try { const w = await api('/api/watch', { on: e.target.checked }); drawWatch(w); } catch (er) { toast(er.message, true); } };
// ---------- 起動（サインインしたら開く・タスクトレイ）・背景・スライドショー ----------
async function drawTools() {
  $('#ssSec').value = String(SS.sec); $('#ssVideo').value = SS.video; $('#ssMute').checked = SS.mute;
  try {
    const a = await api('/api/autostart');
    $('#autoOn').checked = a.on; $('#autoMin').checked = a.minimized; $('#autoMin').disabled = !a.on;
    $('#autoNote').textContent = (a.stale ? 'ショートカットの行き先がこの Kasane と違います（オンにし直すと直ります）。' : '') + 'Windows の「設定 → アプリ → スタートアップ」にも出るので、そちらからも止められます。';
  } catch { }
  try { $('#trayClose').checked = (await api('/api/tray')).close; } catch { }
  try { drawBackup(await api('/api/backup')); } catch { }
  try { drawWall(await api('/api/wallpaper')); } catch { }
}
const WP = { sel: null, w: null, t: 0 };
function drawWall(w) {
  WP.w = w;
  $('#wpOn').checked = w.on; $('#wpBox').hidden = !w.on;
  $('#wpMode').value = w.mode; $('#wpPer').checked = w.per; $('#wpSame').checked = w.same;
  $('#wpPause').checked = w.pause_full; $('#wpAccent').checked = w.accent;
  const mons = w.monitors || [];
  if (!mons.some(m => m.id === WP.sel)) WP.sel = (mons.find(m => m.primary) || mons[0] || {}).id || null;
  const sel = w.per ? mons.find(m => m.id === WP.sel) : null;
  const o = sel ? sel.opts : w;
  // 画面の並び（実際の位置を縮めて）
  const box = $('#wpMons');
  if (mons.length) {
    const L = Math.min(...mons.map(m => m.rect[0])), T = Math.min(...mons.map(m => m.rect[1]));
    const R = Math.max(...mons.map(m => m.rect[2])), B = Math.max(...mons.map(m => m.rect[3]));
    const k = Math.min((box.clientWidth || 400) / (R - L), 130 / (B - T));
    box.style.height = Math.round((B - T) * k) + 'px';
    box.innerHTML = mons.map(m => `<button type="button" class="wp-mon${w.per ? ' per' : ''}${sel && sel.id === m.id ? ' sel' : ''}${m.off ? ' off' : ''}" data-wpmon="${esc(m.id)}"
      style="left:${(m.rect[0] - L) * k}px;top:${(m.rect[1] - T) * k}px;width:${m.w * k - 3}px;height:${m.h * k - 3}px;${m.current ? `background-image:url('/thumb/${m.current.id}')` : ''}"
      title="${esc(m.current ? m.current.name : '')}"><span>${m.n}${m.primary ? '（メイン）' : ''}<br>${m.w}×${m.h}</span></button>`).join('');
  } else box.innerHTML = '';
  box.hidden = !mons.length;
  $('#wpPerRow').hidden = mons.length < 2 && !w.per;
  $('#wpSameRow').hidden = w.per || mons.length < 2;
  $('#wpFor').hidden = $('#wpMonRow').hidden = !sel;
  if (sel) { $('#wpFor').textContent = `${sel.n} の画面（${sel.w}×${sel.h}）の設定`; $('#wpMonOn').checked = !sel.off; }
  $('#wpEvery').value = String(o.every); $('#wpSource').value = o.source; $('#wpFit').value = o.fit; $('#wpCaps').checked = o.caps;
  $('#wpVideo').checked = !!o.video; $('#wpVideoRow').hidden = w.mode !== 'behind';
  $('#wpAlbum').innerHTML = S.albums.map(a => `<option value="${a.id}">${esc(a.name)}</option>`).join('');
  $('#wpAlbum').hidden = o.source !== 'album';
  if (o.album != null) $('#wpAlbum').value = String(o.album);
  const d = w.desk;
  $('#wpModeNote').textContent = w.mode === 'behind'
    ? 'Windows の背景の設定は変えずに、アイコンの後ろに Kasane の窓を置いて出します（動画も使えます）。Kasane を閉じると元の背景に戻ります。メモリを少し多く使います。'
      + (d && w.on ? (d.seen ? `　いま ${d.seen} つの画面に出しています。` : '　準備しています…') : '')
    : 'Windows の背景の設定を替えます。Kasane を閉じると最後の写真のままです。オフにすると、始める前の背景に戻します。';
  const left = s => s == null ? '' : s < 60 ? 'まもなく次へ' : `あと ${Math.round(s / 60)} 分で次へ`;
  const lines = [];
  if (w.on) {
    for (const m of mons) {
      if (m.off) { lines.push(`${m.n}：出さない`); continue; }
      lines.push(`${mons.length > 1 ? m.n + '：' : ''}${m.current ? `いま ${m.current.name}${m.current.kind === 'video' ? '（動画）' : ''}` : '準備中…'}${m.next_in != null ? '　' + left(m.next_in) : ''}${m.count != null ? `　${m.count.toLocaleString()} 枚から` : ''}`);
    }
    if (w.count != null) lines.push(`${w.count.toLocaleString()} 枚から選びます`);
    if (w.busy === 'full' || w.busy === 'game' || w.busy === 'present') lines.push('全画面のアプリが動いているので、終わるまで替えずに待っています');
  }
  $('#wpStat').className = w.error ? 'err-text' : 'muted';
  $('#wpStat').textContent = w.error || lines.join('\n');
  $('#wpAccentNote').hidden = !w.accent;
  $('#wpAccentNote').textContent = 'Windows のアクセントカラー（個人用設定の「色」）を写真に合わせて替えます。オフにすると元の色に戻します。'
    + (w.mode === 'behind' ? 'Kasane を閉じたときも元の色に戻します。' : '')
    + (w.light ? '　いま Windows がライトモードなので、タスクバーには色が付きません（設定 → 個人用設定 → 色 で「ダーク」にすると付きます）。' : '');
  clearTimeout(WP.t);   // 開いているあいだは、ときどき見直す
  if (w.on) WP.t = setTimeout(() => { if ($('#wpBox').offsetParent) api('/api/wallpaper').then(drawWall).catch(() => { }); }, 5000);
}
// ---------- バックアップ ----------
const BK = { t: 0 };
const fmtBytes = n => n < 1024 ** 2 ? `${Math.round(n / 1024)} KB` : n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${(n / 1024 ** 3).toFixed(2)} GB`;
function bkRow(path, note, check, onX) {
  const l = document.createElement(check ? 'label' : 'div'); l.className = check ? 'chk' : 'bk-x';
  if (check) { const c = document.createElement('input'); c.type = 'checkbox'; c.checked = check.on; c.onchange = () => { BK.fk = ''; check.set(c.checked); }; l.append(c); }
  const t = document.createElement('span'); t.textContent = path; l.append(t);
  if (note) { const n = document.createElement('b'); n.className = 'err-text small'; n.textContent = note; l.append(n); }
  if (onX) { const x = document.createElement('button'); x.className = 'ghost'; x.textContent = '外す'; x.onclick = onX; l.append(x); }
  return l;
}
function drawBackup(b) {
  BK.last = b;
  for (const [id, k] of [['#bkDest', 'dest'], ['#bkDestVideo', 'dest_video'], ['#bkDestOther', 'dest_other']])
    if (document.activeElement !== $(id)) $(id).value = b[k] || '';
  $('#bkPriv').checked = b.priv; $('#bkOthers').checked = b.others;
  $('#bkRemoved').value = b.removed; $('#bkWhen').value = b.when;
  if (document.activeElement !== $('#bkAt')) $('#bkAt').value = b.at;
  $('#bkAt').hidden = b.when !== 'time';
  $('#bkRemovedNote').textContent = { keep: '元で消しても、コピー先には残ります（あとから元に戻せます）。', trash: 'コピー先の「_消したもの\\日付」フォルダへ移します。いらなくなったら、そのフォルダを消してください。', delete: 'コピー先からも消します（元に戻せません）。自動のときに一度にたくさん消すことになったら、念のため消さずに止めます。' }[b.removed] || '';
  $('#bkWhenNote').textContent = { off: '', daily: 'コピー先がつながっていれば、前のバックアップから 20 時間たったころに始めます。', time: `毎日 ${b.at} ごろに始めます。その時刻に Kasane を開いていなかったり、コピー先がつながっていなかったりしたら、あとで開いた・つないだときに始めます。`, change: '写真・動画を入れたり消したり、★・アルバムなどを変えたりしたら、少し待ってから始めます（増えた・変わったものだけをコピーします）。' }[b.when] + (b.when !== 'off' ? '（Kasane を開いているあいだ。トレイにしまっていても動きます）' : '');
  $('#bkPrivRow').hidden = !b.priv_show;
  $$('.bk-pick').forEach(x => x.hidden = !S.canPick);
  $('#bkExtraPath').hidden = $('#bkExtraAdd').hidden = !!S.canPick;
  const fs = b.folders || [], ex = b.extra || [], fk = JSON.stringify([fs, ex]);
  if (BK.fk !== fk) {
    BK.fk = fk;
    $('#bkFolders').replaceChildren(...(fs.length ? fs.map(f => bkRow(f.path, f.ok ? '' : 'いまは見つかりません', { on: f.on, set: on => setBackup({ folder: f.path, on }) })) : [Object.assign(document.createElement('p'), { className: 'muted small', textContent: '読み込むフォルダがまだありません。' })]));
    $('#bkExtra').replaceChildren(...ex.map(f => bkRow(f.path, f.ok ? '' : 'いまは見つかりません', null, async () => { if (await ask(`「${f.path}」をバックアップから外しますか？（コピー先にコピーした分は残ります）`, '外す')) setBackup({ extra_remove: f.path }); })));
  }
  const miss = (b.dest_missing || []).map(k => ({ photo: '写真', video: '動画', other: 'その他' }[k]));
  $('#bkDestNote').textContent = !b.dest ? '写真のコピー先を選んでください（外付けの HDD・USB メモリ・NAS など）。動画・その他は空なら写真と同じところに入ります。'
    : miss.length ? `いまは${miss.join('・')}のコピー先が見つかりません（外付けのドライブならつないでください）。` : '';
  const st = b.state, run = st.running;
  $('#bkRun').hidden = run; $('#bkCancel').hidden = !run; $('#bkRun').disabled = !b.dest_ok || !b.roots;
  $('#bkRun').title = !b.roots ? 'バックアップするフォルダを 1 つ以上選んでください' : '';
  $('#bkBar').hidden = !run;
  if (run) {
    if (st.phase === 'copy' && st.bytes_total) { $('#bkBar').max = st.bytes_total; $('#bkBar').value = st.bytes_done; }
    else if (st.total) { $('#bkBar').max = st.total; $('#bkBar').value = st.done; } else $('#bkBar').removeAttribute('value');
  }
  $('#bkText').className = st.error ? 'err-text' : 'muted';
  $('#bkText').textContent = run ? ({ plan: `調べています…（${st.done.toLocaleString()} 件）`, copy: `コピーしています ${st.done.toLocaleString()} / ${st.total.toLocaleString()} 件（${fmtBytes(st.bytes_done)} / ${fmtBytes(st.bytes_total)}）`,
    remove: `元で消したものを片付けています ${st.done} / ${st.total} 件`, data: 'Kasane のデータを保存しています…' }[st.phase] || '準備しています…') + (st.auto ? '（自動）' : '')
    : st.error || '';
  const L = b.last;
  $('#bkLast').textContent = L ? `前回：${new Date(L.at * 1000).toLocaleString()}${L.auto ? '（自動）' : ''}　${L.copied ? `${L.copied.toLocaleString()} 件コピー（${fmtBytes(L.bytes)}）` : '変わったものはありませんでした'}${L.removed ? (L.removed_mode === 'delete' ? `・${L.removed} 件をコピー先から消しました` : `・${L.removed} 件を「_消したもの」へ`) : ''}${L.errors ? `・${L.errors} 件コピーできませんでした` : ''}` : 'まだバックアップしていません。';
  if (run && st.errors.length) $('#bkLast').textContent += `　（コピーできないもの ${st.errors.length} 件：${st.errors[st.errors.length - 1]}）`;
  clearTimeout(BK.t);
  if (run || $('#bkDest').offsetParent) BK.t = setTimeout(() => { if ($('#bkDest').offsetParent) api('/api/backup').then(drawBackup).catch(() => { }); }, run ? 800 : 8000);
}
async function setBackup(body) { try { drawBackup(await api('/api/backup', body)); return true; } catch (e) { toast(e.message, true); api('/api/backup').then(drawBackup).catch(() => { }); return false; } }
for (const id of ['#bkDest', '#bkDestVideo', '#bkDestOther']) $(id).onchange = e => setBackup({ [e.target.dataset.k]: e.target.value });
$$('.bk-pick').forEach(x => x.onclick = () => setBackup({ action: 'pick', key: x.dataset.k }));
$('#bkOthers').onchange = e => setBackup({ others: e.target.checked });
$('#bkAddExtra').onclick = () => S.canPick ? setBackup({ action: 'pick', key: 'extra' }) : $('#bkExtraPath').focus();
$('#bkExtraAdd').onclick = async () => { const v = $('#bkExtraPath').value.trim(); if (v && await setBackup({ extra_add: v })) $('#bkExtraPath').value = ''; };
$('#bkRemoved').onchange = async e => {
  if (e.target.value === 'delete' && !(await ask('元で消したファイルを、コピー先からも消します。消したものは元に戻せません。よろしいですか？', '消すようにする'))) { e.target.value = BK.last?.removed || 'keep'; return; }
  setBackup({ removed: e.target.value });
};
$('#bkWhen').onchange = e => setBackup({ when: e.target.value });
$('#bkAt').onchange = e => { if (e.target.value) setBackup({ at: e.target.value }); };
$('#bkPriv').onchange = e => setBackup({ priv: e.target.checked });
$('#bkRun').onclick = async () => { if (await setBackup({ action: 'start' })) toast('バックアップを始めました'); };
$('#bkCancel').onclick = () => setBackup({ action: 'cancel' });

async function setWall(body) { try { drawWall(await api('/api/wallpaper', body)); } catch (e) { toast(e.message, true); } }
async function setAuto(body) {
  try { await api('/api/autostart', body); } catch (e) { toast(e.message, true); }
  drawTools();
}
$('#autoOn').onchange = e => setAuto({ on: e.target.checked });
$('#trayClose').onchange = async e => {
  try { e.target.checked = (await api('/api/tray', { close: e.target.checked })).close; toast(e.target.checked ? '✕ で閉じたらタスクトレイにしまいます' : '✕ で閉じたら終わります'); }
  catch (er) { toast(er.message, true); }
};
$('#autoMin').onchange = e => setAuto({ minimized: e.target.checked });
$('#wpOn').onchange = async e => {
  const on = e.target.checked;
  await setWall({ on });
  toast(on ? 'デスクトップの背景を替えていきます' : 'デスクトップの背景を元に戻しました');
  if (on) setTimeout(() => api('/api/wallpaper').then(drawWall).catch(() => { }), 2500);
};
function setWpOpt(k, v) {
  const w = WP.w;
  if (w && w.per && WP.sel) return setWall({ mon: WP.sel, opts: { [k]: v } });
  return setWall(k === 'source' && v === 'album' ? { source: v, album: +($('#wpAlbum').value || S.albums[0].id) } : { [k]: v });
}
$('#wpMode').onchange = async e => {
  await setWall({ mode: e.target.value });
  toast(e.target.value === 'behind' ? 'アイコンの後ろに出します（Windows の背景は元に戻します）' : 'Windows の背景を替えます');
};
$('#wpMons').onclick = e => {
  const b = e.target.closest('[data-wpmon]');
  if (!b || !WP.w || !WP.w.per) return;
  WP.sel = b.dataset.wpmon; drawWall(WP.w);
};
$('#wpPer').onchange = e => setWall({ per: e.target.checked });
$('#wpSame').onchange = e => setWall({ same: e.target.checked });
$('#wpMonOn').onchange = e => setWall({ mon: WP.sel, opts: { off: !e.target.checked } });
$('#wpEvery').onchange = e => setWpOpt('every', +e.target.value);
$('#wpSource').onchange = e => {
  const v = e.target.value;
  if (v === 'album' && !S.albums.length) { toast('アルバムがまだありません', true); e.target.value = 'all'; return; }
  if (v === 'album' && WP.w && WP.w.per && WP.sel) return setWall({ mon: WP.sel, opts: { source: v, album: +($('#wpAlbum').value || S.albums[0].id) } });
  setWpOpt('source', v);
};
$('#wpAlbum').onchange = e => (WP.w && WP.w.per && WP.sel) ? setWall({ mon: WP.sel, opts: { source: 'album', album: +e.target.value } }) : setWall({ source: 'album', album: +e.target.value });
$('#wpFit').onchange = e => setWpOpt('fit', e.target.value);
$('#wpCaps').onchange = e => setWpOpt('caps', e.target.checked);
$('#wpVideo').onchange = e => setWpOpt('video', e.target.checked);
$('#wpPause').onchange = e => setWall({ pause_full: e.target.checked });
$('#wpAccent').onchange = async e => {
  await setWall({ accent: e.target.checked });
  toast(e.target.checked ? 'タスクバーの色を写真に合わせます' : 'タスクバーの色を元に戻しました');
};
$('#wpNow').onclick = async () => {
  await setWall(WP.w && WP.w.per && WP.sel ? { mon: WP.sel, now: true } : { now: true });
  toast('次の写真にします…'); setTimeout(() => api('/api/wallpaper').then(drawWall).catch(() => { }), 2500);
};
$('#ssSec').onchange = e => { SS.sec = +e.target.value; localStorage.setItem('ks.ssSec', String(SS.sec)); };
$('#ssVideo').onchange = e => { SS.video = e.target.value; localStorage.setItem('ks.ssVideo', SS.video); };
$('#ssMute').onchange = e => { SS.mute = e.target.checked; localStorage.setItem('ks.ssMute', SS.mute ? '1' : '0'); vcBind(); };
// ---------- エクスプローラーから開く ----------
async function drawFreg() {
  let st; try { st = await api('/api/filereg'); } catch { return; }
  $('#fregBox').innerHTML = `<div class="row"><span>${st.registered ? (st.moved ? '登録してあります（前の場所の Kasane を指しています。登録し直してください）' : '登録してあります') : 'まだ登録していません'}</span><span class="sp"></span>
    ${st.registered ? `${st.moved || st.old ? '<button data-freg="1" class="primary">登録し直す</button>' : ''}<button data-freg="0">外す</button>` : '<button data-freg="1" class="primary">登録する</button>'}</div>
    ${st.registered ? `<label class="chk"><input type="checkbox" id="fregDir"${st.folders ? ' checked' : ''}> フォルダの右クリックにも出す（ライブラリの中のフォルダはそのフォルダへ、外のフォルダは中の写真を大きく見る）</label>` : ''}`;
  const d = $('#fregDir');
  if (d) d.onchange = async () => {
    try { await api('/api/filereg', { on: true, folders: d.checked }); toast(d.checked ? 'フォルダの右クリックにも出すようにしました' : 'フォルダの右クリックから外しました'); }
    catch (er) { toast(er.message, true); }
    drawFreg();
  };
}
$('#fregBox').onclick = async e => {
  const b = e.target.closest('[data-freg]'); if (!b) return;
  try { await api('/api/filereg', { on: b.dataset.freg === '1' }); toast(b.dataset.freg === '1' ? 'エクスプローラーから開けるようにしました' : 'エクスプローラーの登録を外しました'); }
  catch (er) { toast(er.message, true); }
  drawFreg();
};
// エクスプローラーで開いたファイルを大きく見る（ライブラリにあればその前後と、外ならそのフォルダの中と）
async function takeOpen() {
  let r; try { r = await api('/api/open-files/take', {}); } catch { return; }
  const q = r.requests.at(-1); if (!q) return;
  if (q.error) { toast(q.error, true); return; }
  if (!$('#viewer').hidden) closeViewer();
  if (q.dir) {   // ライブラリの中のフォルダを開いた：そのフォルダへ（大文字・小文字は今のライブラリの書き方に合わせる）
    const lo = q.dir.toLowerCase(), hit = S.all.find(x => x.folder.toLowerCase() === lo || x.folder.toLowerCase().startsWith(lo + '\\'));
    navigate('folder', hit ? hit.folder.slice(0, q.dir.length) : (S.roots.find(r => r.toLowerCase() === lo) || q.dir));
    return;
  }
  if (q.items) { openViewerList(q.items, Math.max(0, q.items.findIndex(x => x.id === q.id))); return; }
  let m = S.byId.get(q.id);
  if (!m) { await loadMedia(); m = S.byId.get(q.id); }
  if (!m) { toast('見つかりませんでした（読み込み直しているところかもしれません）', true); return; }
  const list = S.all.filter(x => x.folder === m.folder);
  if (!list.includes(m)) list.push(m);
  list.sort((a, b) => a.name.localeCompare(b.name, 'ja', { numeric: true }));
  openViewerList(list, list.indexOf(m));
}

// ---------- Claude から操作（MCP の登録・変更案） ----------
async function drawMcp() {
  let st; try { st = await api('/api/mcp'); } catch { return; }
  const row = (k, label, x) => `<div class="row"><span>${label}</span><span class="muted">${x.registered ? 'つないであります' : x.found === false ? '見つかりません' : 'まだつないでいません'}</span><span class="sp"></span>
    <button data-mcp="${k}" data-on="${x.registered ? 0 : 1}"${x.found === false && !x.registered ? ' disabled' : ''}>${x.registered ? '外す' : 'つなぐ'}</button></div>`;
  $('#mcpBox').innerHTML = row('desktop', 'Claude Desktop', st.desktop) + row('code', 'Claude Code', st.code)
    + `<label class="chk"><input type="checkbox" id="mcpImg"${st.images ? ' checked' : ''}> AI に写真を見せる（Claude・下の HTTP でつないだ AI。小さいサムネイル。オフのときは名前・日付・ラベルなどの情報だけ）</label>
    <p class="muted small">Claude Desktop はつないだあと開き直すと使えます。</p>`;
  $('#mcpImg').onchange = e => api('/api/agent/settings', { images: e.target.checked }).catch(er => toast(er.message, true));
}
// ほかの AI から使う HTTP の入口（mcp_server.py --http をアプリが動かす。トークンはいつも必須）
function mcpHttpPrompt(st) {   // 相手の AI に貼る文章。トークンは入れない（チャットに残るため）
  const local = st.host === '127.0.0.1';
  return `写真・動画の整理アプリ Kasane の MCP サーバーにつないで、使えるようにしてください。

■ つなぎ先
- 方式: MCP の Streamable HTTP（JSON-RPC 2.0 を POST、返事はいつも JSON。SSE の GET はなし）
- URL: ${st.url}
- 認証: HTTP ヘッダー「Authorization: Bearer <トークン>」を毎回付ける。トークンはこのチャットには書きません。設定画面のトークン・シークレットの欄に私が自分で入れるので、入れる場所を教えてください
${local ? '- この URL は同じ PC の中からしかつながりません。Tailscale Serve などの https の中継を使うときは、URL をその https の URL（最後は /mcp）に読み替えてください'
    : '- この URL は Tailscale の中だけで届きます。こちらの PC とあなたの動いている PC が、同じ Tailscale のネットワークにつながっている必要があります'}

■ やってほしいこと
1. あなたの MCP（リモート MCP・カスタムコネクタ）の設定に、名前「kasane」で上のつなぎ先を登録してください。
   自分で設定を変えられない場合は、私がどこに何を入れればよいかを、画面の場所つきで短く教えてください。
2. つながったら tools/list で道具の一覧を確かめ、overview を呼んで結果を見せてください。
3. つながらないときは、URL の最後が /mcp か、401 ならトークンの写し間違い、接続できないなら Kasane が開いているか・設定の「始める」が押されているかを確かめてください。

■ 使うときの決まり
- ラベル・★・アルバムは直接変えられません。propose_changes で「変更案」を出すと、私がアプリの画面で見て承認したものだけ反映されます。
- ファイルの削除・移動・書き換えはできませんし、しないでください。
- トークンは、ほかの場所に書き写したり、人に見せたりしないでください。`;
}
async function drawMcpHttp(st = null) {
  const box = $('#mcpHttp');
  if (!st) { try { st = await api('/api/mcp/http'); } catch (e) { box.innerHTML = `<p class="err-text">${esc(e.message)}</p>`; return; } }
  const ts = st.addresses.filter(a => a.host !== '127.0.0.1');
  const state = st.running ? '<span class="ok-text">● 待っています</span>'
    : st.on && st.error ? `<span class="err-text">${esc(st.error)}</span>` : '<span class="muted">止まっています</span>';
  box.innerHTML = `<div class="row"><span>HTTP の入口</span>${state}<span class="sp"></span>
      <button class="${st.on ? 'ghost' : 'primary'}" data-h="toggle">${st.on ? '止める' : '始める'}</button></div>
    <div class="row"><span>どこから</span><select data-h="host">${st.addresses.map(a =>
      `<option value="${esc(a.host)}"${a.host === st.host ? ' selected' : ''}>${esc(a.label)}</option>`).join('')}</select>
      <span>ポート</span><input data-h="port" type="number" min="1024" max="65535" value="${st.port}" style="width:90px;flex:none"></div>
    ${ts.length ? '' : '<p class="muted small">Tailscale の IP が見つかりません（Tailscale Serve を使うときは「この PC だけ」のままで大丈夫です）。</p>'}
    <div class="row"><span>URL</span><code data-h="url">${esc(st.url)}</code><button class="ghost" data-h="copyurl">コピー</button></div>
    <div class="row"><span>トークン</span><code data-h="tok">${'•'.repeat(24)}</code><button class="ghost" data-h="show">表示</button><button class="ghost" data-h="copytok">コピー</button><button class="ghost" data-h="renew" title="前のトークンは使えなくなります">作り直す</button></div>
    <p class="muted small">相手の AI の設定で、ヘッダーに <code>Authorization: Bearer &lt;トークン&gt;</code> として入れます。チャットには貼らず、設定画面の欄に入れてください。ほかの人に見せないでください。</p>
    <div class="row"><button class="ghost" data-h="prompt">相手の AI に貼るプロンプトをコピー</button><span class="muted small">トークンは入っていません</span></div>`;
  const send = async (body, msg) => {
    box.querySelectorAll('button,select,input').forEach(x => x.disabled = true);
    try { const r = await api('/api/mcp/http', body); drawMcpHttp(r); if (r.on && r.error) toast(r.error, true); else if (msg) toast(msg); }
    catch (er) { toast(er.message, true); drawMcpHttp(); }
  };
  box.onclick = async e => {
    const b = e.target.closest('[data-h]'); if (!b) return;
    const h = b.dataset.h;
    if (h === 'toggle') send({ on: !st.on }, st.on ? '止めました' : null);
    if (h === 'copyurl') { if (await copyText(st.url)) toast('URL をコピーしました'); else toast('コピーできませんでした', true); }
    if (h === 'copytok') { if (await copyText(st.token)) toast('トークンをコピーしました'); else toast('コピーできませんでした', true); }
    if (h === 'prompt') { if (await copyText(mcpHttpPrompt(st))) toast('プロンプトをコピーしました'); else toast('コピーできませんでした', true); }
    if (h === 'show') { const t = box.querySelector('[data-h="tok"]'); const shown = b.textContent === '隠す'; t.textContent = shown ? '•'.repeat(24) : st.token; b.textContent = shown ? '表示' : '隠す'; }
    if (h === 'renew' && await ask('トークンを作り直しますか？\n相手の AI の設定も新しいトークンに直す必要があります。', '作り直す')) send({ new_token: true }, '作り直しました。相手の AI の設定も直してください');
  };
  box.onchange = e => {
    if (e.target.dataset.h === 'host') send({ host: e.target.value });
    if (e.target.dataset.h === 'port') send({ port: e.target.value });
  };
}
$('#mcpBox').addEventListener('click', async e => {
  const b = e.target.closest('[data-mcp]'); if (!b) return;
  b.disabled = true;
  try { await api('/api/mcp/register', { target: b.dataset.mcp, on: b.dataset.on === '1' }); toast(b.dataset.on === '1' ? 'つなぎました' : '外しました'); } catch (er) { toast(er.message, true); }
  drawMcp();
});
const OPS = { labels: 'ラベル', rating: '★', fav: 'お気に入り', album: 'アルバム', smart: '自動のアルバム' };
function propLine(ch) {
  const n = ch.ids ? `${ch.ids.length}件` : '';
  if (ch.op === 'labels') return `${n}に ${ch.add.length ? `「${ch.add.map(esc).join('・')}」を付ける` : ''}${ch.add.length && ch.remove.length ? '、' : ''}${ch.remove.length ? `「${ch.remove.map(esc).join('・')}」を外す` : ''}`;
  if (ch.op === 'rating') return `${n}を ${ch.rating ? '★' + ch.rating : '評価なし'} にする`;
  if (ch.op === 'fav') return `${n}を お気に入り${ch.fav ? 'にする' : 'から外す'}`;
  if (ch.op === 'album') return `${n}を アルバム「${esc(ch.name)}」に入れる${S.albums.some(a => a.name === ch.name) ? "" : "（新しく作る）"}`;
  if (ch.op === 'smart') return `自動のアルバム「${esc(ch.name)}」を作る（条件：${esc(ch.q)}、いま ${S.all.filter(makeFilter(ch.q)).length}件）`;
  return esc(ch.op);
}
let propCur = null;
$('#propBtn').onclick = async () => {
  const r = await api('/api/proposals').catch(() => null);
  propCur = r?.proposals?.[0]; if (!propCur) { $('#propBtn').hidden = true; return; }
  $('#propTitle').textContent = propCur.title; $('#propNote').textContent = propCur.note || '';
  $('#propList').innerHTML = propCur.changes.map((ch, i) => { const thumbs = (ch.ids || []).slice(0, 8).map(id => S.byId.get(id)).filter(Boolean);
    return `<label class="prop"><input type="checkbox" data-pi="${i}" checked><span><b>${OPS[ch.op] || ch.op}</b> ${propLine(ch)}<span class="pthumbs">${thumbs.map(m => `<img src="${tu(m)}" alt="">`).join('')}${(ch.ids || []).length > 8 ? `<i>ほか ${(ch.ids.length - 8)}件</i>` : ''}</span></span></label>`; }).join('');
  $('#propDlg').hidden = false;
};
async function propDecide(accept) {
  if (!propCur) return;
  const skip = $$('[data-pi]').filter(x => !x.checked).map(x => +x.dataset.pi);
  try { await api('/api/proposals/decide', { id: propCur.id, accept, skip }); } catch (e) { toast(e.message, true); return; }
  $('#propDlg').hidden = true; toast(accept ? '反映しました' : '見送りました'); propCur = null;
  await loadMedia(); poll();
}
$('#propYes').onclick = () => propDecide(true);
$('#propNo').onclick = () => propDecide(false);
$('#propLater').onclick = () => { $('#propDlg').hidden = true; };

// ---------- 動画：マウスを乗せると流れる（横に動かすとその場所へ） ----------
let hov = null;
function hoverStop() { if (!hov) return; clearTimeout(hov.t); hov.v?.remove(); hov.bar?.remove(); hov = null; }
$('#content').addEventListener('pointerover', e => {
  const cell = e.target.closest('.spacer > .cell:not(.row)');
  if (hov && hov.cell === cell) return;
  hoverStop();
  if (!cell || S.dragging) return;
  const m = S.list[+cell.dataset.i];
  if (!m?.video) return;
  hov = { cell, m, t: setTimeout(() => {
    if (!hov || hov.cell !== cell) return;
    const v = document.createElement('video');
    v.className = 'hov'; v.muted = true; v.loop = true; v.playsInline = true; v.preload = 'auto'; v.src = `/file/${m.id}`;
    v.onerror = () => hoverStop();
    v.onloadedmetadata = () => { if (v.duration > 30) v.currentTime = v.duration * 0.1; v.play().catch(() => { }); };
    const bar = document.createElement('div'); bar.className = 'hov-bar'; bar.innerHTML = '<i></i>';
    v.ontimeupdate = () => { if (v.duration) bar.firstChild.style.width = (v.currentTime / v.duration * 100) + '%'; };
    cell.append(v, bar); hov.v = v; hov.bar = bar;
  }, 350) };
});
$('#content').addEventListener('pointermove', e => {
  if (!hov?.v?.duration || !e.shiftKey && !hov.scrub && Math.abs(e.movementX) < 2) return;
  hov.scrub = true;
  const r = hov.cell.getBoundingClientRect();
  hov.v.currentTime = Math.max(0, Math.min(0.999, (e.clientX - r.left) / r.width)) * hov.v.duration;
});
$('#content').addEventListener('pointerleave', hoverStop);
$('#content').addEventListener('scroll', hoverStop, { passive: true });

// ---------- 動画の切り出し ----------
const CUT = { start: 0, end: 0, can: null };
const fmtT = t => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, '0')}`;
async function cutOpen() {
  const v = $('#vStage video'); const m = S.list[V.i];
  if (!v || !m?.video) { toast('この動画は画面で流せないので、切り出せません', true); return; }
  if (CUT.can === null) { const st = await api('/api/cut').catch(() => ({})); CUT.can = !!st.available; }
  if (!CUT.can) { toast('この PC では切り出せません（Windows の動画編集の部品が見つかりません）', true); return; }
  CUT.id = m.id; CUT.start = 0; CUT.end = v.duration || m.dur || 0;
  $('#vCut').hidden = false; $('#viewer').classList.add('cutting');
  v.ontimeupdate = cutDraw; cutDraw();
}
function cutClose() { $('#vCut').hidden = true; $('#viewer').classList.remove('cutting'); CUT.playTo = null; }
function cutSet(which) {
  const v = $('#vStage video'); if (!v) return;
  CUT[which] = v.currentTime;
  if (CUT.start >= CUT.end) { if (which === 'start') CUT.end = v.duration; else CUT.start = 0; }
  cutDraw();
}
function cutDraw() {
  const v = $('#vStage video'); if (!v || $('#vCut').hidden) return;
  const d = v.duration || 1;
  $('#cutStart').textContent = fmtT(CUT.start); $('#cutEnd').textContent = fmtT(CUT.end);
  $('#cutLen').textContent = `${(CUT.end - CUT.start).toFixed(1)} 秒`;
  $('#cutRange').style.left = (CUT.start / d * 100) + '%'; $('#cutRange').style.width = ((CUT.end - CUT.start) / d * 100) + '%';
  $('#cutNow').style.left = (v.currentTime / d * 100) + '%';
  if (CUT.playTo != null && v.currentTime >= CUT.playTo) { v.pause(); CUT.playTo = null; }
}
$('#cutBar').addEventListener('pointerdown', e => {
  const v = $('#vStage video'); if (!v?.duration) return;
  const r = e.currentTarget.getBoundingClientRect();
  v.currentTime = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * v.duration; cutDraw();
});
$('#vCut').addEventListener('click', async e => {
  const a = e.target.closest('[data-cut]')?.dataset.cut; if (!a) return;
  const v = $('#vStage video');
  if (a === 'start' || a === 'end') cutSet(a);
  else if (a === 'play' && v) { v.currentTime = CUT.start; CUT.playTo = CUT.end; v.play(); }
  else if (a === 'close') cutClose();
  else if (a === 'go') {
    if (CUT.end - CUT.start < 0.3) { toast('短すぎます。始めと終わりを決めてください', true); return; }
    try { await api('/api/cut', { id: CUT.id, start: CUT.start, end: CUT.end }); } catch (er) { toast(er.message, true); return; }
    CUT.watch = true; $('#cutProg').textContent = '作っています… 0%';
  }
});
function watchCut(c) {
  if (!CUT.watch || !c) return;
  if (c.running) { $('#cutProg').textContent = `作っています… ${Math.round(c.progress || 0)}%`; return; }
  CUT.watch = false;
  if (c.error) { $('#cutProg').textContent = ''; toast('切り出せませんでした：' + c.error, true); return; }
  $('#cutProg').textContent = '';
  toast(`切り出しました：${c.out.split('\\').pop()}（元の動画と同じフォルダ）`);
  cutClose();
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
$('#btnAddFolder').onclick = () => S.canPick ? addFolder() : $('#folderPath').focus();
$('#btnAddPath').onclick = () => { const p = $('#folderPath').value.trim(); if (p) addFolder(p); };
$('#folderPath').onkeydown = e => { if (e.key === 'Enter') $('#btnAddPath').click(); };
async function relocateFolder(old) {
  let nw = '';
  if (!S.canPick) { nw = $('#folderPath').value.trim(); if (!nw) { toast('下の欄に新しい場所を入れてから押してください', true); $('#folderPath').focus(); return; } }
  let r;
  try { r = await api('/api/relocate', { old, new: nw, dry: true }); } catch (er) { toast(er.message, true); return; }
  if (!r.ok) return;
  const miss = r.count - r.found;
  if (!await ask(`「${old}」を「${r.new}」に付け替えますか？\n${r.count.toLocaleString()}件のうち ${r.found.toLocaleString()}件が新しい場所で見つかりました。${miss ? `\n見つからない ${miss.toLocaleString()}件は、次に読み込んだときに一覧から外れます（★・ラベルも消えます）。` : ''}${r.merged ? `\n新しい場所でもう読み込んだ ${r.merged.toLocaleString()}件は、前の★・ラベル・アルバムのほうにまとめます。` : ''}`, '付け替える')) return;
  try { r = await api('/api/relocate', { old, new: r.new }); toast(`付け替えました（${r.count.toLocaleString()}件）。読み込み直しています…`); $('#folderPath').value = ''; }
  catch (er) { toast(er.message, true); }
  drawSettings(); poll();
}
$('#folderList').onclick = async e => {
  const rl = e.target.closest('[data-freloc]'); if (rl) { relocateFolder(rl.dataset.freloc); return; }
  const b = e.target.closest('[data-frm]'); if (!b) return;
  if (!await ask(`「${b.dataset.frm}」を読み込むフォルダから外しますか？（ファイルはそのまま。★やラベルも消えます）`, '外す')) return;
  await api('/api/folders/remove', { path: b.dataset.frm }); drawSettings(); poll();
};
$('#btnRescan').onclick = async () => { await api('/api/scan', {}); toast('読み込み直しています…'); poll(); };

// ---------- 回す（Kasane の中だけ） ----------
async function rotate(ids, by) {
  const ms = ids.map(id => S.byId.get(id)).filter(m => m && !m.video);
  if (!ms.length) return;
  try { await api('/api/rotate', { ids: ms.map(m => m.id), by }); } catch (e) { toast(e.message, true); return; }
  ms.forEach(m => { m.rot = ((m.rot + by) % 360 + 360) % 360; [m.w, m.h] = [m.h, m.w]; });
  afterEdit();
  if (!$('#viewer').hidden && ms.includes(S.list[V.i])) showItem();
}

// ---------- 撮った日を直す ----------
function openDate(ids) {
  const ms = ids.map(id => S.byId.get(id)).filter(Boolean).sort((a, b) => a.taken - b.taken);
  if (!ms.length) return;
  const d = new Date(ms[0].taken * 1000);
  const pad = n => String(n).padStart(2, '0');
  $('#dateIn').value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  $('#dateInfo').textContent = ms.length > 1 ? `${ms.length}件（いちばん古いもの：${fmtDate(ms[0].taken)}）` : `${ms[0].name}（今：${fmtDate(ms[0].taken)}）`;
  $$('[name=dateMode]').forEach(r => { r.closest('label').hidden = ms.length === 1 && r.value === 'set'; });
  $('[name=dateMode][value=shift]').checked = true;
  $('#dateReset').hidden = !ms.some(m => m.fixed);
  $('#dateDlg').hidden = false;
  const send = async body => {
    try { await api('/api/taken', { ids: ms.map(m => m.id), ...body }); } catch (e) { toast(e.message, true); return; }
    $('#dateDlg').hidden = true;
    toast(body.mode === 'reset' ? '元の日付に戻しました' : '撮った日を直しました');
    await loadMedia();
    if (!$('#viewer').hidden) { const cur = S.list[V.i]; if (cur) { const n = S.byId.get(cur.id); if (n) S.list[V.i] = n; drawViewerBar(); } }
  };
  $('#dateYes').onclick = () => {
    const t = new Date($('#dateIn').value).getTime() / 1000;
    if (!t) { toast('日時を入れてください', true); return; }
    send({ mode: ms.length === 1 ? 'shift' : $('[name=dateMode]:checked').value, ts: t });
  };
  $('#dateReset').onclick = () => send({ mode: 'reset' });
  $('#dateNo').onclick = () => { $('#dateDlg').hidden = true; };
}

// ---------- アルバム ----------
function albumMenu(ids, x, y) {
  showMenu(x, y, [
    { label: '＋ 新しいアルバム…', fn: async () => {
      const name = await ask(`${ids.length}件で新しいアルバムを作ります。名前は？`, '作る', { placeholder: '2025 京都旅行 など' });
      if (name === null) return;
      try { const r = await api('/api/albums', { action: 'create', name, ids }); S.albums = r.albums; toast('アルバムを作りました'); renderNav(); } catch (e) { toast(e.message, true); }
    } },
    ...(S.albums.length ? [{ sep: true }] : []),
    ...S.albums.slice(0, 20).map(a => ({ label: `${a.name}（${a.items.length}）`, fn: async () => {
      try { const r = await api('/api/albums', { action: 'add', id: a.id, ids }); S.albums = r.albums; toast(r.added ? `「${a.name}」に ${r.added}件 足しました` : 'もう入っていました'); renderNav(); } catch (e) { toast(e.message, true); }
    } })),
  ]);
}
async function albumAct(body, msg) {
  try { const r = await api('/api/albums', { id: S.arg, ...body }); S.albums = r.albums; } catch (e) { toast(e.message, true); return false; }
  if (msg) toast(msg);
  return true;
}
async function albumRemove(ids) {
  if (await albumAct({ action: 'remove', ids }, `アルバムから ${ids.length}件 外しました（写真・動画はそのまま）`)) { S.sel.clear(); render(true); }
}
async function albumCover(id) { if (await albumAct({ action: 'cover', ids: [id] }, '表紙にしました')) renderNav(); }
function albumCoverItem(a) { const v = shownIds([a.cover, ...a.items]); return S.byId.get(v[0]); }
function renderAlbums(c) {
  const q = normStr(S.search);
  const as = S.albums.filter(a => !q || normStr(a.name).includes(q));
  $('#viewSub').textContent = [S.albums.length ? `${S.albums.length}冊` : '', S.smart.length ? `自動 ${S.smart.length}` : ''].filter(Boolean).join(' · ');
  c.innerHTML = `<div class="cards">${as.map(a => { const cv = albumCoverItem(a); const ts = shownIds(a.items).map(id => S.byId.get(id).taken);
    return `<div class="card" data-open-album="${a.id}"><div class="cv">${cv ? `<img src="${tu(cv)}" alt="">` : ''}</div><b>${esc(a.name)}</b><small>${ts.length}件${ts.length ? ' · ' + fmtDate(Math.min(...ts), false).replace(/（.）/, '') : ''}</small></div>`; }).join('')}
    ${S.smart.filter(a => !q || normStr(a.name).includes(q)).map(a => { const xs = S.all.filter(makeFilter(a.q)); const cv = [...xs].sort((x, y) => (y.fav - x.fav) || (y.rating - x.rating) || (y.taken - x.taken))[0];
      return `<div class="card smart" data-open-smart="${a.id}"><div class="cv">${cv ? `<img src="${tu(cv)}" alt="">` : ''}<span class="bolt">⚡</span></div><b>${esc(a.name)}</b><small>${xs.length}件 · 条件：${esc(a.q)}</small></div>`; }).join('')}
    <div class="card new" id="albumNew"><div class="cv">＋</div><b>新しいアルバム</b><small>写真を選んで「アルバムへ」からも作れます</small></div>
    <div class="card new" id="smartNew"><div class="cv">⚡</div><b>条件で自動のアルバム</b><small>「★4」「2024 京都」「スクショ」など、探す条件に合うものが自動で入る</small></div></div>`;
  $('#smartNew').onclick = () => smartCreate('');
  $('#albumNew').onclick = async () => {
    const name = await ask('新しいアルバムの名前', '作る', { placeholder: '2025 京都旅行 など' });
    if (name === null) return;
    const r = await api('/api/albums', { action: 'create', name }); S.albums = r.albums; navigate('album', r.id);
  };
}
$('#content').addEventListener('click', e => { const a = e.target.closest('[data-open-album]'); if (a) navigate('album', +a.dataset.openAlbum); const sm = e.target.closest('[data-open-smart]'); if (sm) navigate('smart', +sm.dataset.openSmart); });

// ---------- 条件で自動のアルバム ----------
async function smartAct(body, msg) {
  let r;
  try { r = await api('/api/smart', body); } catch (e) { toast(e.message, true); return null; }
  S.smart = r.smart; if (msg) toast(msg);
  return r;
}
async function smartCreate(q) {
  q = await ask('条件（探すときと同じ書き方。例：「★4」「2024 place:京都」「スクショ game:原神」「label:家族 -動画」）', '次へ', { value: q, placeholder: '★4 2024' });
  if (!q) return;
  const n = S.all.filter(makeFilter(q)).length;
  const name = await ask(`自動のアルバムの名前（いま ${n}件 当たります）`, '作る', { value: q });
  if (name === null) return;
  const r = await smartAct({ action: 'create', name: name || q, q }, '自動のアルバムを作りました（条件に合うものが自動で入ります）');
  if (r) { $('#search').value = ''; S.search = ''; navigate('smart', r.id); }
}
$('#viewActions').addEventListener('click', async e => {
  const a = e.target.closest('[data-ma]')?.dataset.ma;
  if (!a) return;
  if (a === 'fromsearch') return smartCreate(S.search);
  const sm = smartOf(S.arg); if (!sm) return;
  if (a === 'cond') { const q = await ask('条件', '変える', { value: sm.q }); if (q && await smartAct({ action: 'update', id: sm.id, q }, '条件を変えました')) render(true); }
  else if (a === 'rename') { const name = await ask('名前', '変える', { value: sm.name }); if (name && await smartAct({ action: 'update', id: sm.id, name })) render(true); }
  else if (a === 'delete') { if (await ask(`自動のアルバム「${sm.name}」を消しますか？（中の写真・動画はそのまま）`, '消す') && await smartAct({ action: 'delete', id: sm.id }, '消しました')) navigate('albums'); }
  else if (a === 'export') openExport(S.list.map(m => m.id));
});

// ---------- スクショ・録画（ゲームごと） ----------
function renderCaptures(c) {
  const by = new Map();
  for (const x of S.all) {
    if (!x.cap) continue;
    const g = gameName(x.game);
    const e = by.get(g) || { shot: 0, clip: 0, last: null };
    e[x.cap === 1 ? 'shot' : 'clip']++;
    if (!e.last || x.taken > e.last.taken) e.last = x;
    by.set(g, e);
  }
  const q = normStr(S.search);
  const names = [...by.keys()].filter(g => !q || normStr(g).includes(q)).sort((a, b) => (a.startsWith('その他') - b.startsWith('その他')) || by.get(b).last.taken - by.get(a).last.taken);
  const ns = [...by.values()].reduce((a, e) => a + e.shot, 0), nc = [...by.values()].reduce((a, e) => a + e.clip, 0);
  $('#viewSub').textContent = by.size ? `スクショ ${ns.toLocaleString()} · 録画 ${nc.toLocaleString()}` : '';
  if (!by.size) { c.innerHTML = '<div class="empty"><h2>スクショ・録画は見つかりませんでした</h2><p>Xbox Game Bar（Captures）・NVIDIA・Steam・OBS の録画や、「スクリーンショット」の名前のファイルを、ゲームごとにまとめます。カメラで撮った写真・動画とは分けて数えます。</p></div>'; return; }
  c.innerHTML = `<div class="flist">${names.map(g => { const e = by.get(g);
    return `<div class="frow" data-game="${esc(g)}"><img src="${tu(e.last)}" alt=""><div class="fm"><b>${esc(g)}</b><small>${[e.shot ? `スクショ ${e.shot}` : '', e.clip ? `録画 ${e.clip}` : ''].filter(Boolean).join(' · ')} · ${fmtDate(e.last.taken, false)}まで</small></div></div>`; }).join('')}</div>`;
}
$('#content').addEventListener('click', e => { const g = e.target.closest('[data-game]'); if (g) navigate('game', g.dataset.game); });
function drawViewActions() {
  const box = $('#viewActions');
  if (S.view === 'album') {
    box.innerHTML = '<button class="ghost" data-aa="export">書き出す</button><button class="ghost" data-aa="sort">撮った順に並べる</button><button class="ghost" data-aa="rename">名前を変える</button><button class="ghost" data-aa="delete">消す</button>'
      + '<span class="muted small">ドラッグで並べ替え</span>';
  } else if (S.view === 'similar') {
    box.innerHTML = `<select id="simLevel" title="どのくらい似ていたら組にするか"><option value="1">きびしめ</option><option value="2">ふつう</option><option value="3">ゆるめ</option></select>`;
    $('#simLevel').value = S.simLevel || '2';
    $('#simLevel').onchange = e => { S.simLevel = e.target.value; render(true); };
  } else if (S.view === 'folder') {
    box.innerHTML = `<label class="chk small" title="下のフォルダの写真・動画もまとめて並べる"><input type="checkbox" id="fDeep"${S.deep ? ' checked' : ''}> 中のフォルダも</label><button class="ghost" data-fa="private" title="フォルダごと、ふだんは出さないようにする">このフォルダを隠す</button>`;
    $('#fDeep').onchange = e => { S.deep = e.target.checked; localStorage.setItem('ks.deep', S.deep ? '1' : '0'); render(true); };
  } else if (S.view === 'smart') {
    box.innerHTML = `<span class="muted small" title="${esc(smartOf(S.arg)?.q || '')}">条件：${esc(smartOf(S.arg)?.q || '')}</span><button class="ghost" data-ma="cond">条件を変える</button><button class="ghost" data-ma="rename">名前を変える</button><button class="ghost" data-ma="export">書き出す</button><button class="ghost" data-ma="delete">消す</button>`;
  } else if (S.view === 'captures' || S.view === 'game') {
    box.innerHTML = `${S.view === 'game' ? `<select id="capKind"><option value="0">スクショと録画</option><option value="1">スクショだけ</option><option value="2">録画だけ</option></select>` : ''}
      <label class="chk small" title="タイムライン・写真・動画・今日の思い出に、スクショ・録画を出さない（ここと探す・アルバムには出ます）"><input type="checkbox" id="capHide"${S.hideCaps ? ' checked' : ''}> タイムラインに出さない</label>`;
    if ($('#capKind')) { $('#capKind').value = String(S.capKind || 0); $('#capKind').onchange = e => { S.capKind = +e.target.value; render(true); }; }
    $('#capHide').onchange = e => { S.hideCaps = e.target.checked; localStorage.setItem('ks.hideCaps', S.hideCaps ? '1' : '0'); renderNav(); };
  } else if (S.search && !LIST_VIEWS.includes(S.view) && S.view !== 'album') {
    box.innerHTML = '<button class="ghost" data-ma="fromsearch" title="いまの探す条件に合うものが、自動で入るアルバムを作る">⚡ この条件で自動のアルバム</button>';
  } else box.innerHTML = '';
}
$('#viewActions').addEventListener('click', e => { if (e.target.closest('[data-fa="private"]')) privAddFolder(S.arg); });

// ---------- 隠すフォルダ（フォルダごと。いまだけ見せる／また隠す） ----------
async function privAct(body) {
  try { S.priv = await api('/api/private', body); } catch (e) { toast(e.message, true); return false; }
  await loadMedia();
  if (!$('#settings').hidden) drawSettings();   // 読み込むフォルダの一覧も（隠しているあいだは隠すフォルダを出さない）
  return true;
}
async function privAddFolder(p) {
  const name = p ? p.split('\\').pop() : '';
  if (p && !await ask(`フォルダ「${name}」を隠しますか？\n中の写真・動画（下のフォルダも）を、タイムライン・探す・思い出・アルバム・スマホで見る画面などに出さなくなります。ファイルはそのままです。\n見るときは 設定 →「隠すフォルダ」→「いまだけ見せる」（または Ctrl+Shift+H）。`, '隠す')) return;
  if (await privAct({ action: 'add', path: p || '' })) {
    if (S.view === 'folder' && p && (S.arg === p || S.arg.toLowerCase().startsWith(p.toLowerCase() + '\\')) && !S.priv.shown) navigate('folders');
    toast(S.priv.shown ? 'フォルダを隠す設定にしました（いまは見せています。Ctrl+Shift+H で隠す）' : 'フォルダを隠しました');
  }
}
async function privShow() {
  if (!S.priv.count) { toast('隠すフォルダはまだありません（フォルダの一覧で右クリック →「このフォルダを隠す」）'); return; }
  let pin = '', why = '';
  if (S.priv.hello) {   // Windows Hello で確かめる。だめなとき・やめたときは暗証番号で
    toast('Windows Hello で確かめます…');
    try { S.priv = await api('/api/private', { action: 'show', hello: true }); }
    catch (e) { why = e.message; }
    if (S.priv.shown) { await loadMedia(); if (!$('#settings').hidden) drawSettings(); toast('隠したフォルダを見せています（Ctrl+Shift+H でまた隠す）'); return; }
  }
  if (S.priv.pin) { pin = await ask(why ? `${why}。暗証番号で開きます` : '暗証番号', '見せる', { password: true }); if (pin === null) return; }
  if (await privAct({ action: 'show', pin })) toast('隠したフォルダを見せています（Ctrl+Shift+H でまた隠す）');
}
async function privHide() {
  if (await privAct({ action: 'hide' })) { pipDrop(); if (S.view === 'folder' && !S.all.some(x => x.folder.toLowerCase().startsWith(S.arg.toLowerCase()))) navigate('folders'); toast('隠したフォルダをまた隠しました'); }
}
let helloAvail = null;
// 鍵がかかっているとき：暗証番号を入れる欄だけ（Windows Hello があればそのボタンも）。開けたら、いつもの設定が出る
function drawPrivLock(p) {
  const el = $('#privLock');
  el.innerHTML = `<div class="priv-lock"><p>🔒 暗証番号を入れると、隠すフォルダの設定を開きます（隠したフォルダも見せる状態になります。また隠すまで）。</p>
    <form class="row" id="privLockForm"><input type="password" id="privLockPin" placeholder="暗証番号" autocomplete="off"><button class="primary">開く</button>
    ${p.hello ? '<button type="button" id="privLockHello">🔑 Windows Hello で開く</button>' : ''}</form></div>`;
  const done = () => toast('開きました（隠したフォルダを見せています。Ctrl+Shift+H でまた隠す）');
  $('#privLockForm').onsubmit = async e => {
    e.preventDefault();
    const pin = $('#privLockPin').value;
    if (!pin) { $('#privLockPin').focus(); return; }
    if (await privAct({ action: 'show', pin })) done();
    else { const i = $('#privLockPin'); if (i) { i.value = ''; i.focus(); } }
  };
  if (p.hello) $('#privLockHello').onclick = async () => {
    toast('Windows Hello で確かめます…');
    if (await privAct({ action: 'show', hello: true })) done();
  };
  setTimeout(() => { const i = $('#privLockPin'); if (i && !$('#settings').hidden && !el.hidden) i.focus(); }, 0);
}
function drawPriv() {
  const p = S.priv, box = $('#privBox');
  const locked = p.pin && !p.shown;   // 暗証番号（Windows Hello）があって、まだ確かめていない：暗証番号を聞くだけ（数・中身・設定は出さない）
  $('#privLock').hidden = !locked; $('#privMain').hidden = !!locked;
  $('#lanPriv').disabled = !!locked;   // スマホで開けるかどうかも、確かめてから
  if (locked) { drawPrivLock(p); return; }
  $('#privLock').innerHTML = '';
  const list = p.folders.map(f => `<div><span>${esc(f)}</span><button class="ghost" data-prm="${esc(f)}">外す</button></div>`).join('');
  box.innerHTML = `<p>${p.count ? `${p.count}個のフォルダを隠す設定です。いまは<b>${p.shown ? '見せています' : '隠しています'}</b>。` : 'まだありません。フォルダの一覧で右クリック →「このフォルダを隠す」か、下のボタンから足せます。'}</p>
    ${p.count && (p.shown || !p.pin) ? `<div class="folder-list">${list}</div>` : ''}
    <div class="row">${p.count ? (p.shown ? '<button data-pa="hide" class="primary">また隠す</button>' : `<button data-pa="show">${p.hello ? '🔑 いまだけ見せる（Windows Hello）' : 'いまだけ見せる'}</button>`) + `<button data-pa="only">${S.privOnly ? '全部を出す' : '隠したフォルダだけ見る'}</button>` : ''}
      <button data-pa="add" class="ghost">＋ 隠すフォルダを足す</button><span class="sp"></span>
      ${!locked ? `<button data-pa="pin" class="ghost">${p.pin ? '暗証番号を変える・消す' : '暗証番号を付ける'}</button>` : `<span class="muted">${p.hello ? 'Windows Hello・暗証番号あり' : '暗証番号あり'}</span>`}</div>
    ${locked ? '<p class="muted">🔒 ここの設定を変えるには、先に「いまだけ見せる」で確かめてください（また隠すまで変えられます）。</p>' : ''}
    <h4>Windows Hello</h4>
    <label class="chk"><input type="checkbox" id="privHello"${p.hello ? ' checked' : ''}${locked ? ' disabled' : ''}> 見せるときに Windows Hello（顔・指紋・PC の PIN）で確かめる</label>
    <p class="muted" id="privHelloNote">${!p.pin ? 'オンにすると、先に暗証番号を決めます（Windows Hello がうまくいかないときと、スマホで隠したものを開くときに使います）。' : 'うまくいかないとき・やめたときは暗証番号で開きます。スマホは暗証番号のままです。'}</p>
    <h4>自動で隠す</h4>
    <div class="row"><span>さわらないまま</span><select id="privIdle">${[0, 1, 3, 5, 10, 15, 30, 60].map(n => `<option value="${n}">${n ? n + '分' : 'しない'}</option>`).join('')}</select><span>たったら隠す</span></div>
    <label class="chk"><input type="checkbox" id="privMin"${p.auto?.minimize ? ' checked' : ''}> 最小化したら隠す</label>
    <label class="chk"><input type="checkbox" id="privBlur"${p.auto?.blur ? ' checked' : ''}> ほかのアプリに切り替えたら隠す</label>
    <p class="muted">あわてて隠す：<b>Esc をすばやく 2 回</b>（または Pause キー）で、開いている写真を閉じて、隠したフォルダを隠し、Kasane を最小化します。</p>`;
  $('#privIdle').value = String(p.auto?.idle ?? 10);
  if (locked) ['#privIdle', '#privMin', '#privBlur'].forEach(s => { $(s).disabled = true; });
  $('#lanPriv').disabled = locked;   // スマホで開けるかどうかも、確かめてから
  drawDlnaBadge();
  api('/api/lan').then(s => {
    const box = $('#dlnaOpenBox'), left = dlnaLeft();
    if (!s.dlna) { box.innerHTML = '<p class="muted">「スマホで見る」で「テレビ・ゲーム機などからも見られるようにする（DLNA）」をオンにすると使えます。</p>'; return; }
    box.innerHTML = left
      ? `<div class="row"><b>テレビに隠したもの・非表示を見せています（あと ${Math.ceil(left / 60)} 分）</b><button class="primary" data-dlna="close">やめる</button></div>`
      : `<div class="row"><select id="dlnaMins"><option value="30">30 分</option><option value="60">1 時間</option><option value="120">2 時間</option></select>
          <button data-dlna="open">テレビでもいまだけ見せる</button></div>`;
    box.insertAdjacentHTML('beforeend', '<p class="muted">DLNA には暗証番号を聞くしくみがないので、ふだんは隠したもの・非表示にしたものを出しません。ここで決めた時間だけ、テレビなどにも出します（先に PC で確かめます）。見せているあいだは家のネットの機器ならどれでも見られます。時間が来たとき・「やめる」・あわてて隠す（Esc 2 回・Pause）・Kasane を閉じたときに、すぐ出さなくなります。</p>');
  }).catch(() => { });
  api('/api/lan').then(s => { $('#lanPriv').checked = s.priv; }).catch(() => { });
  const showAvail = a => { if (!a.available && !locked && !p.hello) { $('#privHello').disabled = true; $('#privHelloNote').textContent = a.why; } };
  if (helloAvail) showAvail(helloAvail);
  else api('/api/hello').then(a => { helloAvail = a; if (!$('#settings').hidden) showAvail(a); }).catch(() => { });
  $('#privHello').onchange = async e => {
    const on = e.target.checked;
    e.target.checked = !on;
    if (on && !S.priv.pin) {   // 暗証番号がまだ：ここで決めてから（決めると隠れるので、確かめてから元に戻す）
      const v = await ask('先に暗証番号を決めます（4 文字以上）。Windows Hello がうまくいかないときと、スマホで隠したものを開くときに使います。', '次へ', { password: true });
      if (!v) return;
      const v2 = await ask('もう一度', '決める', { password: true }); if (v2 === null) return;
      if (v2 !== v) { toast('暗証番号が合いません', true); return; }
      const was = S.priv.shown;
      if (!await privAct({ action: 'pin', pin: v })) return;
      if (!was && !await privAct({ action: 'show', pin: v })) return;
      toast('Windows Hello で確かめます…');
      const okH = await privAct({ action: 'hello', on: true });
      if (!was) await privAct({ action: 'hide' });
      if (okH) toast('暗証番号を決めて、見せるときに Windows Hello で確かめるようにしました');
      return;
    }
    if (on) toast('Windows Hello で確かめます…');
    if (await privAct({ action: 'hello', on })) toast(on ? '見せるときに Windows Hello で確かめます' : 'Windows Hello を使うのをやめました');
  };
  const save = () => privAct({ action: 'auto', auto: { idle: +$('#privIdle').value, minimize: $('#privMin').checked, blur: $('#privBlur').checked } });
  $('#privIdle').onchange = $('#privMin').onchange = $('#privBlur').onchange = save;
}

// 自動で隠す：さわらないまま決めた分だけたったら・ほかのアプリに切り替えたら（最小化はアプリの側で）
let lastTouch = Date.now();
['pointermove', 'pointerdown', 'keydown', 'wheel'].forEach(ev => document.addEventListener(ev, () => { lastTouch = Date.now(); }, { passive: true, capture: true }));
setInterval(() => {
  const idle = S.priv?.auto?.idle || 0;
  if (S.priv?.shown && idle && Date.now() - lastTouch > idle * 60000) { panic(false); toast('しばらくさわらなかったので、隠したフォルダを隠しました'); }
}, 5000);
window.addEventListener('blur', () => { if (S.priv?.shown && S.priv.auto?.blur) panic(false); });
// あわてて隠す（Esc をすばやく 2 回・Pause）：どの画面でも効く
async function panic(minimize = true) {
  $$('video').forEach(v => { try { v.pause(); } catch { } });
  pipDrop();
  PRE.clear();   // 先に読んだ写真も持たない（隠したものが残らないように）
  if (V.full) viewerFull(false);
  if (!$('#viewer').hidden) { stopSlide(); $('#viewer').hidden = true; $('#vStage').innerHTML = ''; V.temp = false; }
  ['#ask', '#menu', '#dateDlg', '#exportDlg', '#importDlg', '#propDlg'].forEach(d => { const el = $(d); if (el) el.hidden = true; });
  if (!$('#settings').hidden) closeSettings();
  S.sel.clear(); S.privOnly = false;
  hoverStop();
  const was = S.priv?.shown;
  try { S.priv = await api('/api/private', { action: 'panic', minimize }); } catch { }
  if (was || minimize) { if (SUB_VIEWS.includes(S.view) && S.view !== 'album') navigate('timeline'); await loadMedia(); }
}
let escAt = 0;
document.addEventListener('keydown', e => {
  if (e.key === 'Pause') { e.preventDefault(); e.stopPropagation(); panic(); return; }
  if (e.key === 'Escape' && !e.repeat) {
    const now = Date.now();
    if (now - escAt < 350) { e.preventDefault(); e.stopPropagation(); escAt = 0; panic(); return; }
    escAt = now;
  }
}, true);
$('#privBox').addEventListener('click', async e => {
  const r = e.target.closest('[data-prm]');
  if (r) { if (await ask(`「${r.dataset.prm}」を隠すのをやめますか？（ふつうに出るようになります）`, 'やめる')) privAct({ action: 'remove', path: r.dataset.prm }); return; }
  const a = e.target.closest('[data-pa]')?.dataset.pa;
  if (a === 'show') privShow();
  else if (a === 'only') { if (!S.priv.shown) { await privShow(); if (!S.priv.shown) return; } closeSettings(); setPrivOnly(!S.privOnly); }
  else if (a === 'hide') privHide();
  else if (a === 'add') {
    if (S.canPick) privAct({ action: 'add', path: '' });
    else { const v = await ask('隠すフォルダの場所', '足す', { placeholder: 'C:\\Users\\…' }); if (v) privAct({ action: 'add', path: v }); }
  } else if (a === 'pin') {
    let old = '';
    if (S.priv.pin) { old = await ask('いまの暗証番号', '次へ', { password: true }); if (old === null) return; }
    const v = await ask(S.priv.pin ? `新しい暗証番号（空にすると暗証番号なし。${S.priv.hello ? 'Windows Hello と、' : ''}スマホで隠したものを開くのもできなくなります）` : '暗証番号（4 文字以上。忘れると、隠したフォルダを見るには設定を消すしかありません）', '決める', { password: true });
    if (v === null) return;
    if (v) { const v2 = await ask('もう一度', '決める', { password: true }); if (v2 === null) return; if (v2 !== v) { toast('暗証番号が合いません', true); return; } }
    if (await privAct({ action: 'pin', pin: v, old })) toast(v ? '暗証番号を決めました' : '暗証番号を消しました');
  }
});
$('#dlnaOpenBox').addEventListener('click', async e => {
  const a = e.target.closest('[data-dlna]')?.dataset.dlna;
  if (a === 'close') { if (await privAct({ action: 'dlna_close' })) toast('テレビに見せるのをやめました'); return; }
  if (a !== 'open') return;
  const mins = +$('#dlnaMins').value;
  let pin = '';
  if (!S.priv.shown && S.priv.pin) {   // 先に確かめる（隠すフォルダがあれば「いまだけ見せる」で。Windows Hello も使える）
    if (S.priv.count) { await privShow(); if (!S.priv.shown) return; }
    else { pin = await ask('暗証番号', '見せる', { password: true }); if (pin === null) return; }
  }
  if (await privAct({ action: 'dlna_open', minutes: mins, pin })) toast(`${mins >= 60 ? mins / 60 + ' 時間' : mins + ' 分'}、テレビにも隠したもの・非表示を見せます`);
});
$('#privOnly').onclick = () => setPrivOnly(!S.privOnly);
$('#privX').onclick = () => privHide();
$('#viewActions').addEventListener('click', async e => {
  const a = e.target.closest('[data-aa]')?.dataset.aa;
  const al = albumOf(S.arg);
  if (!a || !al) return;
  if (a === 'export') openExport(shownIds(al.items));
  else if (a === 'sort') {
    const ids = al.items.map(id => S.byId.get(id)).filter(Boolean).sort((x, y) => x.taken - y.taken).map(m => m.id);   // 非表示のものも順は保つ
    if (await albumAct({ action: 'order', ids }, '撮った順に並べました')) render(true);
  } else if (a === 'rename') {
    const name = await ask('アルバムの新しい名前', '変える', { value: al.name });
    if (name && await albumAct({ action: 'rename', name })) render(true);
  } else if (a === 'delete') {
    if (await ask(`アルバム「${al.name}」を消しますか？（中の写真・動画はそのまま）`, '消す') && await albumAct({ action: 'delete' }, 'アルバムを消しました')) navigate('albums');
  }
});
// ---------- 外へドラッグ（アプリの窓のとき）：デスクトップ・エクスプローラー・LINE などへコピー ----------
// 選んでいるものをつかめば、選んでいるもの全部。アルバムの中は並べ替えなので、窓の外まで引っぱったときだけ外へ
let outDrag = null;
const outIds = i => { const m = S.list[i]; return (m && S.sel.has(m.id) ? S.list.filter(x => S.sel.has(x.id)).map(x => x.id) : m ? [m.id] : []).filter(id => id >= 0); };
function dragOut(i) {
  const ids = outIds(i);
  if (!ids.length) return;
  S.dragOut = true; S.dragEnd = Date.now();
  api('/api/drag-out', { ids }).then(r => { if (!r.ok) S.dragOut = false; }).catch(() => { S.dragOut = false; });
}
$('#content').addEventListener('pointerdown', e => {
  if (!S.app || e.button !== 0 || e.target.closest('[data-ck], [data-gsel]')) return;
  if (S.view === 'album' && !S.search) return;
  const cell = e.target.closest('.spacer > .cell');
  if (cell) outDrag = { i: +cell.dataset.i, x: e.clientX, y: e.clientY };
});
document.addEventListener('pointermove', e => {
  if (S.dragOut && !e.buttons) { S.dragOut = false; S.dragEnd = Date.now(); }
  if (!outDrag) return;
  if (!e.buttons) { outDrag = null; return; }
  if (Math.hypot(e.clientX - outDrag.x, e.clientY - outDrag.y) < 8) return;
  const i = outDrag.i; outDrag = null;
  dragOut(i);
});
document.addEventListener('pointerup', () => { outDrag = null; });
// エクスプローラーから落とす：アプリの窓なら取り込む（場所はアプリが受け取って、取り込みの画面を開く）
let dropHintT;
function dropHint(on) { $('#dropHint').hidden = !on; clearTimeout(dropHintT); if (on) dropHintT = setTimeout(() => { $('#dropHint').hidden = true; }, 400); }
document.addEventListener('dragover', e => {
  if (S.dragOut) { e.preventDefault(); e.dataTransfer.dropEffect = 'none'; return; }   // 自分の写真を窓の中に落としても何もしない
  if (!e.dataTransfer?.types?.includes('Files')) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = S.app ? 'copy' : 'none';
  if (S.app) dropHint(true);
});
document.addEventListener('drop', e => {
  if (!e.dataTransfer?.types?.includes('Files') && !S.dragOut) return;
  e.preventDefault(); dropHint(false);
  if (!S.app && !S.dragOut) toast('落として取り込むのは、Kasane のアプリの窓だけです', true);
});
// 選んでいる写真・動画を Ctrl+C でコピー（エクスプローラーで Ctrl+V。文字を選んでいるとき・打つ欄では、ふつうのコピー）
document.addEventListener('keydown', e => {
  if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.code !== 'KeyC' || !S.app) return;
  if (e.target.closest?.('input, textarea, select, [contenteditable]') || String(getSelection())) return;
  const ids = !$('#viewer').hidden ? [S.list[V.i]?.id].filter(id => id >= 0) : $('#settings').hidden ? S.list.filter(x => S.sel.has(x.id)).map(x => x.id).filter(id => id >= 0) : [];
  if (!ids.length) return;
  e.preventDefault();
  api('/api/clipboard-files', { ids }).then(r => { if (r.ok) toast(`${r.n}件をコピーしました（エクスプローラーなどで Ctrl+V）`); }).catch(er => toast(er.message, true));
});

// アルバムの中はドラッグで並べ替え（選んでいるものはまとめて動かす）
let drag = null;
$('#content').addEventListener('pointerdown', e => {
  if (S.view !== 'album' || S.search || e.button !== 0 || e.target.closest('[data-ck]')) return;
  const cell = e.target.closest('.spacer > .cell');
  if (cell) drag = { i: +cell.dataset.i, x: e.clientX, y: e.clientY, on: false, el: cell };
});
document.addEventListener('pointermove', e => {
  if (!drag) return;
  if (drag.on && S.app && (e.clientX < 0 || e.clientY < 0 || e.clientX >= innerWidth || e.clientY >= innerHeight)) {   // 窓の外へ：外へのドラッグに切り替える
    const d = drag; drag = null;
    d.mark.remove(); d.el.classList.remove('dragging'); S.dragging = false;
    dragOut(d.i);
    return;
  }
  if (!drag.on) {
    if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 8) return;
    drag.on = true; S.dragging = true;
    drag.el.classList.add('dragging');
    drag.mark = document.createElement('div'); drag.mark.className = 'dropmark' + (G.list ? ' h' : ''); drag.mark.style[G.list ? 'width' : 'height'] = (G.list ? G.w : G.cell) + 'px';
    G.spacer.append(drag.mark);
  }
  const c = $('#content'), r = G.spacer.getBoundingClientRect();
  if (G.list) {
    drag.to = Math.max(0, Math.min(S.list.length, Math.round((e.clientY - r.top - 6) / ROW)));
    drag.mark.style.transform = `translate(18px, ${6 + drag.to * ROW - 3}px)`;
  } else {
  const col = Math.max(0, Math.min(G.cols, Math.round((e.clientX - r.left - 18) / G.step)));
  const row = Math.max(0, Math.floor((e.clientY - r.top - (G.top || 0) - 8) / G.step));
  drag.to = Math.min(S.list.length, row * G.cols + col);
  const rr = Math.floor(Math.min(drag.to, S.list.length) / G.cols) === row ? row : Math.floor(drag.to / G.cols);
  const cc = drag.to - rr * G.cols;
  drag.mark.style.transform = `translate(${18 + cc * G.step - 4}px, ${(G.top || 0) + 8 + rr * G.step}px)`;
  }
  const cr = c.getBoundingClientRect();
  if (e.clientY < cr.top + 40) c.scrollTop -= 20; else if (e.clientY > cr.bottom - 40) c.scrollTop += 20;
});
document.addEventListener('pointerup', async () => {
  if (!drag) return;
  const d = drag; drag = null;
  if (!d.on) return;
  S.dragEnd = Date.now(); S.dragging = false;
  d.mark.remove(); d.el.classList.remove('dragging');
  const ids = S.list.map(m => m.id);
  const moving = S.sel.has(ids[d.i]) ? ids.filter(id => S.sel.has(id)) : [ids[d.i]];
  const before = ids.slice(0, d.to).filter(id => moving.includes(id)).length;
  const rest = ids.filter(id => !moving.includes(id));
  rest.splice(d.to - before, 0, ...moving);
  if (rest.join() === ids.join()) return;
  const st = $('#content').scrollTop;
  if (await albumAct({ action: 'order', ids: rest })) { render(true); $('#content').scrollTop = st; draw(); }
});

// ---------- ○年前の今日 ----------
function memories() {
  const t = today(), y0 = t.getFullYear(), t0 = new Date(y0, t.getMonth(), t.getDate());
  const pick = days => {
    const out = new Map();
    for (const x of capsOut(S.all)) {
      const d = new Date(x.taken * 1000), yr = d.getFullYear();
      if (yr >= y0) continue;
      if (Math.abs((new Date(y0, d.getMonth(), d.getDate()) - t0) / 864e5) > days) continue;
      if (!out.has(yr)) out.set(yr, []);
      out.get(yr).push(x);
    }
    return out;
  };
  let m = pick(0), wide = false;
  if (!m.size) { m = pick(3); wide = true; }
  return [...m.entries()].sort((a, b) => b[0] - a[0]).map(([yr, xs]) => ({ yr, ago: y0 - yr, wide, items: xs.sort((a, b) => a.taken - b.taken) }));
}
function memCover(g) {
  return [...g.items].sort((a, b) => (b.fav - a.fav) || (b.rating - a.rating) || (a.video - b.video))[0];
}
function memHtml(mem) {
  const t = today();
  return `<div class="mem"><div class="mem-h"><b>${mem[0].wide ? 'この週の思い出' : '今日の思い出'}</b><small>${t.getMonth() + 1}月${t.getDate()}日${mem[0].wide ? 'ごろ' : ''}、前の年に撮ったもの</small></div>
    <div class="mem-row">${mem.map((g, k) => { const cv = memCover(g); const more = g.items.filter(x => x !== cv).slice(0, 2);
      return `<div class="mem-card" data-mem="${k}"><img src="${tu(cv)}" alt="">${more.map((x, n) => `<img class="mini m${n}" src="${tu(x)}" alt="">`).join('')}
      <div class="mem-t"><b>${g.ago}年前</b><small>${g.yr}年 · ${g.items.length}件</small></div></div>`; }).join('')}</div></div>`;
}
$('#content').addEventListener('click', e => { const c = e.target.closest('[data-mem]'); if (c && G.mem?.[+c.dataset.mem]) openViewerList(G.mem[+c.dataset.mem].items.slice(), 0); });

// ---------- 場所 ----------
function renderPlaces(c) {
  const by = new Map();
  for (const x of S.all) { if (!x.place) continue; const e = by.get(x.place) || { n: 0, last: null }; e.n++; if (!e.last || x.taken > e.last.taken) e.last = x; by.set(x.place, e); }
  const q = normStr(S.search);
  const region = p => (/（(.+)）$/.exec(p) || [, 'そのほか'])[1];
  const groups = new Map();
  for (const p of [...by.keys()].filter(p => !q || normStr(p).includes(q)).sort((a, b) => by.get(b).n - by.get(a).n)) {
    const r = region(p); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(p);
  }
  const nGps = S.all.filter(x => x.gps).length;
  $('#viewSub').textContent = by.size ? `${by.size}か所 · 位置のある写真 ${nGps.toLocaleString()}件` : '';
  if (!by.size) { c.innerHTML = '<div class="empty"><h2>位置の情報のある写真がありません</h2><p>スマホで位置の情報（GPS）を付けて撮った写真は、ここに地名ごとにまとまります。地名はネットを使わずに出します。</p></div>'; return; }
  const order = [...groups.keys()].sort((a, b) => groups.get(b).reduce((s, p) => s + by.get(p).n, 0) - groups.get(a).reduce((s, p) => s + by.get(p).n, 0));
  c.innerHTML = `<div class="flist">${order.map(r => `<div class="froot">${esc(r)}</div>` + groups.get(r).map(p => { const e = by.get(p);
    return `<div class="frow" data-place="${esc(p)}"><img src="${tu(e.last)}" alt=""><div class="fm"><b>${esc(p.replace(/（.+）$/, ''))}</b><small>${e.n}件 · ${fmtDate(e.last.taken, false)}まで</small></div></div>`; }).join('')).join('')}</div>`;
}
$('#content').addEventListener('click', e => { const p = e.target.closest('[data-place]'); if (p) navigate('place', p.dataset.place); });

// ---------- 似た写真 ----------
let simTimer;
function renderSimilar(c) {
  api('/api/similar?level=' + (S.simLevel || '2')).then(st => {
    if (S.view !== 'similar') return;
    if (st.running) {
      $('#viewSub').textContent = '';
      c.innerHTML = `<div class="empty"><h2>似た写真を調べています…</h2><p>${st.done.toLocaleString()} / ${st.total.toLocaleString()}（はじめは時間がかかります。次からは増えた分だけ）</p></div>`;
      clearTimeout(simTimer); simTimer = setTimeout(() => { if (S.view === 'similar') renderSimilar(c); }, 900);
      return;
    }
    if (!st.ran) {
      $('#viewSub').textContent = '';
      c.innerHTML = `<div class="empty"><h2>似た写真をまとめる</h2><p>連写や、ほぼ同じ構図の写真を組にします。組ごとに、お気に入り・★・ぶれの少なさ・大きさから「残す」1 枚を選んでおくので、ほかをまとめてごみ箱へ移せます。</p><div class="row"><button class="primary" id="simStart">調べる</button></div></div>`;
      $('#simStart').onclick = () => api('/api/similar/start', {}).then(() => renderSimilar(c));
      return;
    }
    const groups = st.groups.map(g => g.map(x => ({ m: S.byId.get(x.id), sharp: x.sharp })).filter(x => x.m && S.vis.has(x.m.id))).filter(g => g.length > 1);
    const n = groups.reduce((a, g) => a + g.length - 1, 0), bytes = groups.reduce((a, g) => a + g.slice(1).reduce((s, x) => s + x.m.size, 0), 0);
    $('#viewSub').textContent = groups.length ? `${groups.length}組 · 残す 1 枚のほかは ${n}件（${fmtSize(bytes)}）` : '';
    if (!groups.length) {
      c.innerHTML = `<div class="empty"><h2>似た写真は見つかりませんでした</h2><p>右上で「ゆるめ」にすると、もう少し広く探します。</p><div class="row"><button id="simAgain">調べ直す</button></div></div>`;
      $('#simAgain').onclick = () => api('/api/similar/start', {}).then(() => renderSimilar(c));
      return;
    }
    const shown = groups.slice(0, 300);
    c.innerHTML = `<div class="dups"><p class="muted">チェックしたものをごみ箱へ移します。緑の枠が残すもの（押すと入れ替えられます）。「くっきり」はぶれ・ピンぼけの少なさです。${groups.length > shown.length ? `（多いので先の ${shown.length}組を出しています）` : ''}</p>`
      + shown.map(g => { const mx = Math.max(...g.map(x => x.sharp)) || 1;
        return `<div class="dgroup"><div class="dh">${g.length}枚 · ${fmtDate(g[0].m.taken)}</div><div class="ditems sim">${g.map((x, k) => `<div class="ditem${k ? '' : ' keep'}"><img src="${tu(x.m)}" data-sview="${x.m.id}" alt="">
          <label><input type="checkbox" data-dck="${x.m.id}"${k ? ' checked' : ''}><span>${k ? '' : '<b>残す</b> '}${x.m.fav ? '♥ ' : ''}${x.m.rating ? '★' + x.m.rating + ' ' : ''}<span class="sharp"><i style="width:${Math.round(x.sharp / mx * 100)}%"></i></span> くっきり<br><span class="p">${esc(x.m.name)} · ${x.m.w}×${x.m.h}</span></span></label></div>`).join('')}</div></div>`; }).join('')
      + `<div class="dfoot"><button class="danger" id="simTrash"></button><button class="ghost" id="simAgain">調べ直す</button></div></div>`;
    const upd = () => {
      const k = $$('[data-dck]:checked', c).length;
      $('#simTrash').textContent = `チェックしたものをごみ箱へ（${k}件）`; $('#simTrash').disabled = !k;
      $$('.ditem', c).forEach(d => d.classList.toggle('keep', !$('[data-dck]', d).checked));
    };
    c.onchange = e => {
      if (!e.target.matches('[data-dck]')) return;
      if ($$('[data-dck]', e.target.closest('.ditems')).every(x => x.checked)) { e.target.checked = false; toast('1 枚は残してください'); }
      upd();
    };
    upd();
    $('#simTrash').onclick = async () => {
      const ids = $$('[data-dck]:checked', c).map(x => +x.dataset.dck);
      if (await trashIds(ids) !== false) render(true);
    };
    $('#simAgain').onclick = () => api('/api/similar/start', {}).then(() => renderSimilar(c));
    c.onclick = e => { const v = e.target.closest('[data-sview]'); if (v) { const g = groups.find(g => g.some(x => x.m.id === +v.dataset.sview)).map(x => x.m); openViewerList(g, g.findIndex(m => m.id === +v.dataset.sview)); } };
  }).catch(e => toast(e.message, true));
}

// ---------- 書き出す ----------
function openExport(ids) {
  const ms = ids.map(id => S.byId.get(id)).filter(Boolean);
  if (!ms.length) return;
  const nv = ms.filter(m => m.video).length;
  $('#expInfo').textContent = `${ms.length}件${nv ? `（動画 ${nv}）` : ''} · 元の大きさで ${fmtSize(ms.reduce((a, m) => a + m.size, 0))}`;
  $('#expVideo').hidden = !nv;
  $('#expProg').hidden = true; $('#expYes').disabled = false;
  $('#exportDlg').hidden = false;
  $('#expNo').onclick = () => { $('#exportDlg').hidden = true; };
  $('#expYes').onclick = async () => {
    let r;
    try {
      r = await api('/api/export/start', { ids: ms.map(m => m.id), size: +$('#expSize').value, strip_gps: $('#expGps').checked, zip: $('[name=expAs]:checked').value === 'zip' });
    } catch (e) { toast(e.message, true); return; }
    if (!r.ok) return;
    $('#expYes').disabled = true; $('#expProg').hidden = false;
    S.exportWatch = true; poll();
  };
}

// ---------- スマホから取り込む ----------
async function openImport(pre = null) {
  if (pre && S.importWatch) { toast('取り込みの途中です。終わってからもう一度落としてください', true); return; }
  const drop = pre === 'DROP';
  $('#impTitle').textContent = drop ? '落としたものを取り込む' : 'スマホから取り込む';
  $('#impLead').textContent = drop ? '落とした写真・動画（フォルダなら中を全部）を、撮った日のフォルダへコピーします。元のファイルはそのまま残ります。ライブラリにもうあるもの（名前が違っても中身が同じもの）は飛ばします。'
    : 'USB でつないだスマホ・SD カードの写真・動画を、撮った日のフォルダへコピーします。スマホの中は変えません。一度取り込んだものと、名前が違っても中身が同じものがもうあれば飛ばします。';
  $('#impPhoneNote').hidden = drop;
  $('#importDlg').hidden = false;
  $('#impPlan').hidden = true; $('#impYes').hidden = true; $('#impProg').hidden = true;
  await drawSources(pre);
  if (drop && $('[name=impSrc]:checked')?.value === 'DROP') $('#impScan').click();
}
async function drawSources(pre = null) {
  $('#impSources').innerHTML = '<p class="muted">探しています…</p>';
  let r;
  try { r = await api('/api/import/sources'); } catch (e) { toast(e.message, true); return; }
  S.impSrcs = r.list;
  S.impDest = r.dest; $('#impPattern').value = r.pattern; $('#impDest').textContent = r.dest;
  const on = r.list.some(s => s.id === pre) ? pre : r.list[0]?.id;
  $('#impSources').innerHTML = (r.list.map(s => `<label class="src"><input type="radio" name="impSrc" value="${esc(s.id)}"${s.id === on ? ' checked' : ''}> ${esc(s.label)}</label>`).join('')
    || '<p class="muted">スマホ・SD カードが見つかりません。USB でつないで「探し直す」を押してください。</p>')
    + r.waiting.map(n => `<p class="muted">「${esc(n)}」は中が見えません。スマホのロックを外して、USB の使い方を「ファイル転送」（iPhone は「信頼」）にしてください。</p>`).join('');
  $('#impScan').disabled = !r.list.length;
  impUseConf();
}
// 取り込み元（スマホ・SD カード）ごとに覚えた入れ方を出す
function impUseConf() {
  const s = (S.impSrcs || []).find(x => x.id === $('[name=impSrc]:checked')?.value);
  $('#impDirsRow').hidden = !(s?.dirs?.length);
  if (s?.dirs?.length) $('#impAddDirs').textContent = `コピーせずに、${s.dirs.length > 1 ? `この ${s.dirs.length} つのフォルダ` : 'このフォルダ'}をそのまま読み込むフォルダに足す`;
  if (!s) return;
  const c = s.conf;
  S.impDest = c.dest; S.impVidDest = c.video_dest || '';
  $('#impDest').textContent = c.dest; $('#impPattern').value = c.pattern;
  $('#impVidOn').checked = !!c.video_dest; $('#impVidRow').hidden = !c.video_dest; $('#impVidDest').textContent = c.video_dest || '';
  const nm = s.id === 'DROP' ? '落としたもの' : s.label;
  $('#impConfNote').textContent = c.saved ? `「${nm}」で前に使った入れ方です。変えると、次からはその入れ方になります。` : `ここで決めた入れ方を「${nm}」用に覚えます。`;
}
$('#impSources').onchange = impUseConf;
async function impPickDir(cur) {
  const r = await api('/api/import/pick', {});
  if (r.dest) return r.dest;
  if (!S.canPick) return await ask('入れる場所（フォルダ）', '決める', { value: cur });
  return '';
}
$('#impVidOn').onchange = async e => {
  if (e.target.checked && !S.impVidDest) {
    const v = await impPickDir(S.impDest.replace(/[^\\]+$/, '動画'));
    if (!v) { e.target.checked = false; return; }
    S.impVidDest = v; $('#impVidDest').textContent = v;
  }
  $('#impVidRow').hidden = !e.target.checked;
};
$('#impVidPick').onclick = async () => { const v = await impPickDir(S.impVidDest); if (v) { S.impVidDest = v; $('#impVidDest').textContent = v; } };
$('#btnImport').onclick = () => openImport();
$('#impAddDirs').onclick = async () => {
  try { await api('/api/import/add-folders', {}); } catch (e) { toast(e.message, true); return; }
  $('#importDlg').hidden = true;
  toast('読み込むフォルダに足しました（コピーはしていません）');
};
$('#impRefresh').onclick = drawSources;
$('#impNo').onclick = () => { $('#importDlg').hidden = true; };
$('#impScan').onclick = async () => {
  const src = $('[name=impSrc]:checked')?.value;
  if (!src) return;
  try { await api('/api/import/scan', { source: src }); } catch (e) { toast(e.message, true); return; }
  $('#impProg').hidden = false; $('#impPlan').hidden = true; $('#impYes').hidden = true;
  S.importWatch = 'scan'; poll();
};
$('#impPick').onclick = async () => { const v = await impPickDir(S.impDest); if (v) { S.impDest = v; $('#impDest').textContent = v; } };
$('#impYes').onclick = async () => {
  try { await api('/api/import/start', { dest: S.impDest, video_dest: $('#impVidOn').checked ? S.impVidDest : '', pattern: $('#impPattern').value }); } catch (e) { toast(e.message, true); return; }
  $('#impYes').hidden = true; $('#impProg').hidden = false;
  S.importWatch = 'copy'; poll();
};

// 裏の仕事（書き出し・取り込み）の様子を、ダイアログと知らせに出す
function watchJobs(st) {
  const ex = st.export;
  if (S.exportWatch && ex) {
    $('#expProg i').style.width = (ex.total ? Math.round(ex.done / ex.total * 100) : 0) + '%';
    $('#expProgText').textContent = ex.running ? `${ex.done} / ${ex.total}` : '';
    if (!ex.running) {
      S.exportWatch = false;
      $('#exportDlg').hidden = true;
      if (ex.error) toast('書き出せませんでした：' + ex.error, true);
      else { toast(`書き出しました：${ex.dest}${ex.errors.length ? `（できなかったもの ${ex.errors.length}件）` : ''}`); api('/api/reveal', { export: true }).catch(() => {}); }
    }
  }
  const im = st.import;
  if (S.importWatch && im) {
    $('#impProg i').style.width = (im.total ? Math.round(im.done / im.total * 100) : 0) + '%';
    $('#impProgText').textContent = im.running ? `${im.phase}… ${im.total ? `${im.done} / ${im.total}` : ''}` : '';
    if (!im.running) {
      const mode = S.importWatch; S.importWatch = false;
      $('#impProg').hidden = true;
      if (im.error) { toast(im.error, true); return; }
      if (mode === 'scan' && im.plan) {
        const p = im.plan;
        $('#impPlan').hidden = false;
        $('#impPlanText').innerHTML = p.new ? `<b>新しい写真・動画 ${p.new.toLocaleString()}件</b>（動画 ${p.videos}・${fmtSize(p.bytes)}）　取り込み済み・もうあるもの ${p.old.toLocaleString()}件`
          : `新しい写真・動画はありません（${p.all.toLocaleString()}件とも取り込み済み・もうあるもの）`;
        $('#impYes').hidden = !p.new;
      } else if (mode === 'copy') {
        $('#importDlg').hidden = true;
        toast(`${im.copied}件 取り込みました${im.skipped || im.same ? `（もうあった ${im.skipped + im.same}件は飛ばしました${im.same ? `。うち名前が違って中身が同じもの ${im.same}件` : ''}）` : ''}${im.errors.length ? `・できなかったもの ${im.errors.length}件` : ''}`, !!im.errors.length);
      }
    }
  }
}

// ---------- 設定：スマホで見る ----------
function drawLan(st) {
  $('#lanOn').checked = st.on;
  $('#lanBox').hidden = !st.on;
  $('#lanHost').innerHTML = st.addresses.map(a => `<option value="${esc(a.host)}">${esc(a.label)}</option>`).join('') || '<option value="">（家のネットが見つかりません）</option>';
  $('#lanHost').value = st.host;
  $$('[name=lanScope]').forEach(r => { r.checked = r.value === st.scope; });
  $('#lanAlbums').hidden = st.scope !== 'albums';
  $('#lanAlbums').innerHTML = S.albums.map(a => `<label class="chk"><input type="checkbox" data-lan-album="${a.id}"${st.albums.includes(a.id) ? ' checked' : ''}> ${esc(a.name)}</label>`).join('') || '<p class="muted">アルバムがまだありません。</p>';
  $('#lanDl').checked = st.download;
  $('#lanUp').checked = st.upload;
  $('#lanPlace').checked = !!st.places;
  $('#lanDlna').checked = !!st.dlna;
  $('#lanDlnaNote').className = 'muted small' + (st.dlna && st.dlna_error ? ' err-text' : '');
  $('#lanDlnaNote').textContent = !st.dlna
    ? 'テレビやゲーム機、VLC などのメディアプレーヤーから、撮った日・アルバム・フォルダごとに選んで見られます。'
    : st.dlna_error || `テレビなどのメディアプレーヤーで「${st.dlna_name}」を選んでください。見せる範囲は上と同じで、隠したもの・非表示にしたものは出しません（暗証番号を聞くしくみがないため）。写真は位置の情報を外して渡します。合言葉もないので、オンのあいだは家のネットの機器ならどれでも見られます。`;
  $('#lanEdit').checked = !!st.edit;
  $('#lanPriv').checked = st.priv;
  $('#lanUrl').textContent = st.running ? st.url : '';
  $('#lanUrlActs').hidden = $('#lanUrlNote').hidden = !(st.running && st.url);
  $('#lanErr').textContent = st.error || '';
  const cv = $('#lanQr'), g = cv.getContext('2d');
  g.clearRect(0, 0, cv.width, cv.height);
  cv.hidden = !(st.running && st.url);
  if (st.running && st.url) { try { QrCore.draw(g, QrCore.encode(st.url, 'M'), { margin: 2, fg: '#000000', bg: '#ffffff' }, cv.width); } catch (e) { console.error(e); } }
  drawGuest(st);
}
// ゲスト用の QR コード：自分用とは別の合言葉。見るだけ・隠したもの・ラベル・場所の名前・フォルダとファイルの名前は出さない
function drawGuest(st) {
  const gs = st.guest || {};
  $('#lgOn').checked = !!gs.on; $('#lgBox').hidden = !gs.on;
  $$('[name=lgScope]').forEach(r => { r.checked = r.value === gs.scope; });
  $('#lgAlbums').hidden = gs.scope !== 'albums';
  $('#lgAlbums').innerHTML = S.albums.map(a => `<label class="chk"><input type="checkbox" data-lg-album="${a.id}"${(gs.albums || []).includes(a.id) ? ' checked' : ''}> ${esc(a.name)}</label>`).join('') || '<p class="muted">アルバムがまだありません。</p>';
  $('#lgDl').checked = !!gs.download;
  if (document.activeElement !== $('#lgPeriod')) $('#lgPeriod').value = !gs.until ? 'forever' : (gs.until - Date.now() / 1000 > 86400 ? 'week' : 'day');
  $('#lgUntil').textContent = gs.expired ? '期限が切れています（期間を選び直すか、作り直してください）' : gs.until ? `${new Date(gs.until * 1000).toLocaleString([], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })} まで` : '';
  $('#lgUntil').className = gs.expired ? 'err-text small' : 'muted small';
  const live = !!(st.running && gs.on && gs.url && !gs.expired);
  $('#lgUrl').textContent = live ? gs.url : '';
  $('#lgActs').hidden = !live;
  $('#lgErr').textContent = gs.on && !st.running ? (st.error || 'スマホで見られるようにすると使えます') : '';
  const cv = $('#lgQr'), g = cv.getContext('2d');
  g.clearRect(0, 0, cv.width, cv.height);
  cv.hidden = !live;
  if (live) { try { QrCore.draw(g, QrCore.encode(gs.url, 'M'), { margin: 2, fg: '#000000', bg: '#ffffff' }, cv.width); } catch (e) { console.error(e); } }
}
const setGuest = g => setLan({ guest: g });
$('#lgOn').onchange = e => setGuest(e.target.checked ? { on: true, period: $('#lgPeriod').value } : { on: false });
$$('[name=lgScope]').forEach(r => { r.onchange = () => setGuest({ scope: r.value }); });
$('#lgAlbums').onchange = () => setGuest({ albums: $$('[data-lg-album]:checked').map(x => +x.dataset.lgAlbum) });
$('#lgDl').onchange = e => setGuest({ download: e.target.checked });
$('#lgPeriod').onchange = e => setGuest({ period: e.target.value });
$('#lgNew').onclick = async () => {
  if (await ask('ゲスト用の QR コードを作り直します。前に渡したゲスト用の QR コードは使えなくなります。', '作り直す')) setGuest({ new_token: true, period: $('#lgPeriod').value });
};
$('#lgCopy').onclick = async () => {
  const t = $('#lgUrl').textContent;
  if (t && await copyText(t)) toast('ゲスト用の URL をコピーしました'); else toast('コピーできませんでした', true);
};
async function copyText(t) {   // WebView2 で clipboard が使えないときは、選んでコピー
  try { await navigator.clipboard.writeText(t); return true; } catch { }
  const ta = document.createElement('textarea'); ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  let ok = false; try { ok = document.execCommand('copy'); } catch { }
  ta.remove(); return ok;
}
$('#lanCopy').onclick = async () => {
  const t = $('#lanUrl').textContent;
  if (t && await copyText(t)) { toast('URL をコピーしました'); return; }
  const r = document.createRange(); r.selectNodeContents($('#lanUrl')); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);   // 選んでおくので Ctrl+C で
  toast('コピーできませんでした。URL を選んだので Ctrl+C でコピーしてください', true);
};
$('#lanOpen').onclick = async () => {
  try { await api('/api/lan/open', {}); toast('PC のブラウザで開きました'); } catch (e) { toast(e.message, true); }
};
async function setLan(body) { try { drawLan(await api('/api/lan', body)); } catch (e) { toast(e.message, true); } }
$('#lanOn').onchange = e => setLan({ on: e.target.checked });
$('#lanHost').onchange = e => setLan({ host: e.target.value });
$$('[name=lanScope]').forEach(r => { r.onchange = () => setLan({ scope: r.value }); });
$('#lanAlbums').onchange = () => setLan({ albums: $$('[data-lan-album]:checked').map(x => +x.dataset.lanAlbum) });
$('#lanDl').onchange = e => setLan({ download: e.target.checked });
$('#lanUp').onchange = e => setLan({ upload: e.target.checked });
$('#lanPlace').onchange = e => setLan({ places: e.target.checked });
$('#lanDlna').onchange = e => setLan({ dlna: e.target.checked });
$('#lanEdit').onchange = e => setLan({ edit: e.target.checked });
$('#lanPriv').onchange = async e => {
  const on = e.target.checked;
  e.target.checked = !on;   // うまくいったら drawLan が付け直す
  if (on && !S.priv.pin) {   // 暗証番号がまだ：ここで決めてから（スマホで開くときに聞く）
    const v = await ask('先に暗証番号を決めます（4 文字以上）。スマホで隠したものを開くときと、PC で「いまだけ見せる」ときに使います。', '次へ', { password: true });
    if (!v) return;
    const v2 = await ask('もう一度', '決める', { password: true }); if (v2 === null) return;
    if (v2 !== v) { toast('暗証番号が合いません', true); return; }
    const was = S.priv.shown;
    if (!await privAct({ action: 'pin', pin: v })) return;
    if (!was && !await privAct({ action: 'show', pin: v })) return;   // 決めると隠れるので、確かめてから元に戻す
    await setLan({ priv: true });
    if (!was) await privAct({ action: 'hide' });
    toast('暗証番号を決めて、スマホでも開けるようにしました');
    return;
  }
  setLan({ priv: on });
};
$('#lanNew').onclick = async () => { if (await ask('QR コードを作り直しますか？（前の QR コードで開いていたスマホは見られなくなります）', '作り直す')) setLan({ new_token: true }); };

// ---------- 読み込みの様子（裏で読み込んでいるあいだは、ときどき一覧を読み直す） ----------
let lastLoad = 0;
async function poll() {
  let st;
  try { st = await api('/api/status'); } catch { return; }
  S.canPick = st.pick; S.version = st.version; S.app = !!st.app;
  if (S.dropSeen === undefined) S.dropSeen = st.drop;
  else if (st.drop > S.dropSeen) { S.dropSeen = st.drop; openImport('DROP'); }
  const sc = st.scan, th = st.thumbs;
  let html = '';
  if (sc.running) {
    const pct = sc.total ? Math.round(sc.done / sc.total * 100) : 0;
    html = `${sc.phase}… ${sc.total ? `${sc.done.toLocaleString()} / ${sc.total.toLocaleString()}` : `${sc.found.toLocaleString()}件`}<div class="bar"><i style="width:${pct}%"></i></div>`;
  } else if (th.running) {
    html = `サムネイルを作っています ${th.done.toLocaleString()} / ${th.total.toLocaleString()}<div class="bar"><i style="width:${Math.round(th.done / th.total * 100)}%"></i></div>`;
  } else if (st.import?.running) {
    const im = st.import;
    html = `${im.phase}… ${im.total ? `${im.done} / ${im.total}` : ''}<div class="bar"><i style="width:${im.total ? Math.round(im.done / im.total * 100) : 0}%"></i></div>`;
  } else if (st.export?.running) {
    html = `書き出しています ${st.export.done} / ${st.export.total}<div class="bar"><i style="width:${Math.round(st.export.done / st.export.total * 100)}%"></i></div>`;
  } else if (st.similar?.running) {
    html = `似た写真を調べています ${st.similar.done} / ${st.similar.total}<div class="bar"><i style="width:${Math.round(st.similar.done / st.similar.total * 100)}%"></i></div>`;
  } else if (sc.error) html = `読み込めませんでした：${esc(sc.error)}`;
  $('#scanStatus').innerHTML = html;
  watchJobs(st);
  watchCut(st.cut);
  if (st.open && S.ver) takeOpen();
  $('#propBtn').hidden = !st.proposals; $('#propBtn').textContent = `✦ Claude の変更案（${st.proposals}）`;
  if (S.priv?.shown && st.priv === false) { await panic(false); return; }   // 最小化などで、アプリの側で隠した
  if (st.ver !== S.ver && (!sc.running || Date.now() - lastLoad > 4000) && $('#viewer').hidden && !S.dragging) {
    lastLoad = Date.now();
    const keep = $('#content').scrollTop;
    await loadMedia();
    $('#content').scrollTop = keep; draw();
  }
}
setInterval(poll, 1500);
loadMedia().then(poll);
