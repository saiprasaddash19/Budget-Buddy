// Budget Buddy frontend. Plain JS, no build step.
// Accounts, receipts and budgets live in the backend's database; see the api()
// calls. Photos are read by POST /api/extract, which asks Google Gemini.

const $ = s => document.querySelector(s);
const API_BASE = ''; // same origin as the FastAPI server; change if you host the frontend elsewhere
const CATS = ['Food','Travel','Electricity','Internet & phone','Shopping','Health','Rent','Other'];
const PAYS = ['','Cash','Card','UPI','Wallet','Other'];
let user = null, items = [], bills = [], goals = [], acct = { members: [] }, plan = null, year = null, coins = null, view = 'home', mode = 'in';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path, method = 'GET', body){
  const end = method === 'GET' ? () => {} : working(); // the pressed button shows how it goes; see dynamic.js
  try { const d = await ask(path, method, body); end(true); return d } catch(e){ end(false); throw e }
}
async function ask(path, method, body){
  let r;
  try { r = await fetch(API_BASE + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body && JSON.stringify(body) }) }
  catch(e){ throw Object.assign(new Error('Could not reach the server. Is the backend running?'), { unreachable: true }) }
  if (r.status === 401 && user) signedOut('Your session ended. Please sign in again.');
  if (!r.ok) throw Object.assign(new Error(await problem(r)), { status: r.status });
  return r.status === 204 ? null : r.json();
}
async function problem(r){
  const d = await r.json().catch(() => ({}));
  return typeof d.detail === 'string' ? d.detail : r.status === 422 ? 'Some details are not valid. Check them and try again.' : 'Something went wrong on the server.';
}
let tt;
// act is an optional button: { label, run }
function toast(m, ms, act){
  const t = $('#toast'); t.textContent = m; t.hidden = false;
  if (act) { const b = document.createElement('button'); b.textContent = act.label; b.onclick = () => { t.hidden = true; act.run() }; t.append(b) }
  clearTimeout(tt); tt = setTimeout(() => t.hidden = true, ms || (act ? 8000 : 4200));
}

/* ---------- auth ---------- */
const MODES = {
  in: { go: 'Sign in', rows: ['email', 'pass'], alt: 'Forgot your password?', to: 'forgot' },
  up: { go: 'Create account', rows: ['name', 'cur', 'email', 'pass'] },
  forgot: { go: 'Send reset link', rows: ['email'], alt: 'Back to sign in', to: 'in' },
  recover: { go: 'Save new password', rows: ['email', 'code', 'pass'], alt: 'Back to sign in', to: 'in' },
  reset: { go: 'Save new password', rows: ['pass'], alt: 'Back to sign in', to: 'in' }
};
function say(text, good){ $('#aMsg').textContent = text || ''; $('#aMsg').classList.toggle('good', !!good) }
function setMode(m){
  mode = m;
  document.querySelector('.tabs').hidden = ['forgot', 'reset', 'recover'].includes(m);
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x.dataset.tab === m));
  // Hidden fields are disabled too, so the browser doesn't insist on filling them in.
  ['name', 'cur', 'email', 'code', 'pass'].forEach(k => { const row = $('#' + k + 'Row'), off = !MODES[m].rows.includes(k); row.hidden = off; row.querySelector('input,select').disabled = off });
  $('#passText').textContent = m === 'reset' || m === 'recover' ? 'New password (6+ characters)' : 'Password (6+ characters)';
  $('#aPass').autocomplete = m === 'in' ? 'current-password' : 'new-password';
  $('#aGo').textContent = MODES[m].go;
  $('#aCode').hidden = !['in', 'forgot'].includes(m);
  $('#aAlt').hidden = !MODES[m].alt; $('#aAlt').textContent = MODES[m].alt || '';
  say('');
}
document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => setMode(b.dataset.tab));
$('#aCode').onclick = () => { setMode('recover'); $($('#aEmail').value ? '#aRec' : '#aEmail').focus() };
$('#aAlt').onclick = () => { resetToken = ''; setMode(MODES[mode].to) };
// A reset link looks like /#reset=TOKEN. Take the token and clear it from the address bar.
let resetToken = (location.hash.match(/^#reset=(.+)/) || [])[1] || '';
if (resetToken) history.replaceState(null, '', location.pathname);
// So does a link that confirms an email address: /#verify=TOKEN.
let confirmToken = (location.hash.match(/^#verify=(.+)/) || [])[1] || '';
if (confirmToken) history.replaceState(null, '', location.pathname);
async function confirmEmail(){
  if (!confirmToken) return;
  let said, good = false;
  try {
    const d = await api('/api/verify', 'POST', { token: confirmToken });
    confirmToken = ''; good = true; said = d.changed ? 'Your address is now ' + d.email + '.' : 'Thank you. ' + d.email + ' is confirmed.';
    if (user) { acct = await api('/api/account'); if ($('#modal').hidden) draw() }
  } catch(e){ if (e.status !== 403 || user) confirmToken = ''; said = e.message } // 403: finished after signing in
  if (user) toast(said, 7000); else say(said, good);
}
setMode(resetToken ? 'reset' : 'in');
$('#authForm').onsubmit = async e => {
  e.preventDefault();
  const go = $('#aGo'), email = $('#aEmail').value.trim(), password = $('#aPass').value;
  say(''); go.disabled = true;
  try {
    if (mode === 'forgot') {
      const d = await api('/api/forgot', 'POST', { email });
      if (d.mail_ready) say('If that email has an account, a reset link is on its way. It works for 30 minutes.', true);
      else { setMode('recover'); say('This site can’t send email yet. Use the recovery code from your account page, or ask the person who runs the site.') }
    } else if (mode === 'recover') {
      await api('/api/recover', 'POST', { email, code: $('#aRec').value, password });
      $('#aRec').value = $('#aPass').value = ''; setMode('in'); say('Password changed. Sign in with the new one, then make a new recovery code on your account page.', true);
    } else if (mode === 'reset') {
      await api('/api/reset', 'POST', { token: resetToken, password });
      resetToken = ''; $('#aPass').value = ''; setMode('in'); say('Password changed. Sign in with the new one.', true);
    } else await start(await api(mode === 'up' ? '/api/signup' : '/api/login', 'POST', mode === 'up' ? { email, password, name: $('#aName').value.trim(), currency: $('#aCur').value } : { email, password }));
  } catch(err){ say(err.message) }
  go.disabled = false;
};
async function load(){
  await budSave; // so a limit being saved isn't replaced by the old one
  const [list, due, saving, a, limits, month, plan12, purse] = await Promise.all(['receipts', 'bills', 'goals', 'account', 'budget', 'month', 'year', 'coins'].map(x => api('/api/' + x)));
  items = list.map(fromApi); bills = due; goals = saving; acct = a; bud = limits; plan = month; year = plan12; coins = purse; wear();
  // The server's clock can be in another time zone, which would start days and months at the wrong hour.
  const zone = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone } catch(e){ return '' } })();
  if (zone && a.timezone !== zone) api('/api/account', 'PUT', { timezone: zone }).then(d => { acct.timezone = d.timezone }).catch(() => {});
}
async function start(u){
  await load();
  user = u; flt = { ...NO_FILTER }; invite = null; sel.clear();
  initBud(); resetChat(); resetYear();
  $('#login').hidden = true; $('#app').hidden = false; $('#who').textContent = u.name; $('#who').title = 'Account and sharing'; $('#aPass').value = '';
  go('home');
  // A tapped reminder goes straight to the form; the quiz can wait until next time.
  if (!spendFromLink() && !year.answers && !year.skipped) openQuiz();
  confirmEmail();
}
// Pick up changes made on other devices or by household members when this tab is opened again.
const firstName = () => (acct.name || '').trim().split(/\s+/)[0] || 'there';
async function refresh(){
  const typing = () => document.activeElement.matches('#content input, #content select');
  try { await load(); if (user && $('#modal').hidden && !typing()) { $('#content').classList.remove('enter'); draw() } } catch(e){}
}
document.addEventListener('visibilitychange', () => {
  const a = document.activeElement, busy = !$('#modal').hidden || ['acc', 'bud', 'trash', 'year'].includes(view) || sel.size || (a && a.dataset.f);
  if (!document.hidden && user && !busy) refresh(); // never redraw over something being typed
});
function signedOut(message){
  stopRem(); stopCam(); user = null; items = []; bills = []; goals = []; acct = { members: [] }; plan = year = coins = null; wear(); resetChat();
  $('#app').hidden = true; $('#login').hidden = false; $('#aPass').value = ''; setMode('in'); say(message);
}
$('#out').onclick = async () => { try { await forgetDevice(); await api('/api/logout', 'POST'); signedOut() } catch(e){ toast(e.message) } };

/* ---------- receipts in the database ---------- */
const fromApi = d => ({ id: d.id, img: d.image || '', date: d.date || '', vendor: d.vendor, total: d.total, tax: d.tax, cat: d.category, pay: d.payment, cur: d.currency, conf: d.confidence, reviewed: d.reviewed, note: d.note, tags: d.tags, items: d.items, unsure: d.unsure, pdf: d.pdf, by: d.user_id, keep: d.keep_until || '', splits: d.splits || [] });
const toApi = i => ({ date: i.date || null, vendor: i.vendor, total: i.total, tax: i.tax, category: i.cat, payment: i.pay, currency: i.cur, confidence: i.conf, reviewed: i.reviewed, note: i.note || '', tags: i.tags || [], items: i.items || [], unsure: i.unsure || [], keep_until: i.keep || null, splits: i.splits || [] });
// New receipts carry their photo as a data: URL; afterwards img is a link to the stored one.
const create = async i => fromApi(await api('/api/receipts', 'POST', { ...toApi(i), image: i.img || null }));

// Receipts saved by the old browser-only version, offered for import on the list page.
const oldKey = () => 'rs:d:' + user.email;
function oldItems(){ try { return JSON.parse(localStorage.getItem(oldKey())) || [] } catch(e){ return [] } }
async function importOld(){
  const old = oldItems(), n = old.length;
  $('#imp').disabled = true;
  try {
    while (old.length) { // oldest first; each one leaves the browser only once the database has it
      items.unshift(await create(old[old.length - 1]));
      old.pop(); localStorage.setItem(oldKey(), JSON.stringify(old));
    }
    localStorage.removeItem(oldKey());
    toast('Imported ' + n + ' receipt' + (n > 1 ? 's' : '') + '.');
  } catch(e){ toast('Stopped with ' + old.length + ' left to import. ' + e.message) }
  if (user) draw();
}

/* ---------- nav ---------- */
const calm = matchMedia('(prefers-reduced-motion:reduce)');
let entering;
function go(v){
  if (v !== view) scrollTo(0, 0);
  const nav = $('.nav'), from = nav.querySelector('button.on'), to = nav.querySelector('[data-view="' + v + '"]');
  if (from && to && from !== to && !calm.matches) slide(nav, from, to);
  view = v;
  const c = $('#content'); c.classList.remove('enter'); void c.offsetWidth; c.classList.add('enter'); // only a new page moves, not every redraw
  clearTimeout(entering); entering = setTimeout(() => c.classList.remove('enter'), 900);
  document.querySelectorAll('[data-view]').forEach(x => x.classList.toggle('on', x.dataset.view === v));
  draw(); roll($('#content'));
  if (v === 'acc' || v === 'year') refresh(); // shows who has joined, and what was spent since
}
/* ---------- small motions: none of them run when the device asks for less motion ---------- */
// The highlighted tab slides to the new one.
function slide(nav, from, to){
  const n = nav.getBoundingClientRect(), a = from.getBoundingClientRect(), b = to.getBoundingClientRect(), pill = document.createElement('i');
  if (!a.width || !b.width) return;
  pill.className = 'navpill'; Object.assign(pill.style, { left: a.left - n.left + 'px', top: a.top - n.top + 'px', width: a.width + 'px', height: a.height + 'px' });
  nav.append(pill); nav.classList.add('sliding');
  pill.animate([{ transform: 'none' }, { transform: 'translate(' + (b.left - a.left) + 'px,' + (b.top - a.top) + 'px) scaleX(' + b.width / a.width + ')' }], { duration: 340, easing: 'cubic-bezier(.2,.8,.2,1)', fill: 'forwards' })
    .finished.catch(() => {}).finally(() => { pill.remove(); nav.classList.remove('sliding') });
}
// Totals roll like a counter until each digit settles, left to right. Works with any way of writing numbers.
function roll(box){
  if (calm.matches) return;
  box.querySelectorAll('.stat .mono').forEach(el => {
    const end = el.textContent, n = (end.match(/\d/g) || []).length, t0 = performance.now(); if (!n) return;
    const step = now => {
      if (!el.isConnected || el.textContent.length !== end.length) return; // drawn again meanwhile
      const p = Math.min(1, (now - t0) / 700); let k = 0;
      el.textContent = p >= 1 ? end : end.replace(/\d/g, d => k++ < Math.floor(p * n) ? d : String(Math.random() * 10 | 0));
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}
// A ripple from where a button was pressed.
document.addEventListener('pointerdown', e => {
  const b = e.target.closest && e.target.closest('.btn'); if (!b || b.disabled || calm.matches) return;
  const r = b.getBoundingClientRect(), d = Math.max(r.width, r.height) * 2.2, s = document.createElement('span');
  s.className = 'ripple'; s.setAttribute('aria-hidden', 'true');
  Object.assign(s.style, { width: d + 'px', height: d + 'px', left: e.clientX - r.left - d / 2 + 'px', top: e.clientY - r.top - d / 2 + 'px' });
  b.append(s); setTimeout(() => s.remove(), 650);
});
// Confetti in the theme's colours, for a goal reached.
function confetti(x = innerWidth / 2, y = innerHeight / 3){
  if (calm.matches) return;
  const s = getComputedStyle(root), cols = ['--glow', '--stamp', '--ok', '--bad', '--blob2'].map(v => s.getPropertyValue(v).trim());
  for (let n = 0; n < 70; n++) {
    const p = document.createElement('i'), a = Math.random() * Math.PI * 2, v = 120 + Math.random() * 280;
    p.className = 'confetti'; p.style.cssText = 'left:' + x + 'px;top:' + y + 'px;background:' + cols[n % cols.length];
    document.body.append(p);
    p.animate([{ transform: 'translate(0,0) rotate(0)', opacity: 1 }, { transform: 'translate(' + Math.cos(a) * v + 'px,' + (Math.sin(a) * v + 300) + 'px) rotate(' + Math.random() * 900 + 'deg)', opacity: 0 }],
      { duration: 1300 + Math.random() * 700, easing: 'cubic-bezier(.2,.7,.3,1)' }).finished.finally(() => p.remove());
  }
}
document.querySelectorAll('[data-view]').forEach(b => b.onclick = () => go(b.dataset.view));

/* ---------- theme: follows the device until the user picks one ---------- */
const root = document.documentElement, sysDark = matchMedia('(prefers-color-scheme:dark)');
function setTheme(t){
  root.dataset.theme = t;
  document.querySelector('meta[name=theme-color]').content = t === 'dark' ? '#041519' : '#e4f0ee'; // --desk, for the browser's own bar
  document.querySelectorAll('[data-theme-switch]').forEach(b => { b.textContent = t === 'dark' ? '☀' : '☾'; b.title = t === 'dark' ? 'Light mode' : 'Dark mode'; b.setAttribute('aria-label', b.title) });
}
setTheme(root.dataset.theme);
document.querySelectorAll('[data-theme-switch]').forEach(b => b.onclick = () => {
  const next = root.dataset.theme === 'dark' ? 'light' : 'dark', at = b.getBoundingClientRect();
  try { localStorage.setItem('rs:theme', next) } catch(e){}
  if (!document.startViewTransition || calm.matches) { setTheme(next); return }
  // The new colours spread over the whole page from the button.
  root.style.setProperty('--tx', at.x + at.width / 2 + 'px'); root.style.setProperty('--ty', at.y + at.height / 2 + 'px'); root.classList.add('turning');
  document.startViewTransition(() => setTheme(next)).finished.finally(() => root.classList.remove('turning'));
});
sysDark.onchange = e => { let own; try { own = localStorage.getItem('rs:theme') } catch(x){} if (!own) setTheme(e.matches ? 'dark' : 'light') };

/* ---------- helpers ---------- */
const BC = () => acct.currency || '₹'; // the user's own currency, which every total is in
// Currencies known by name (KNOWN in rates.py has the same). loc: how digits are grouped, lakhs for rupees.
// dec: decimals. k: roughly what a price of one US dollar is in shops there, for ideas and examples.
const CURS = {
  '₹': { code: 'INR', name: 'Indian rupee', loc: 'en-IN' },
  '$': { code: 'USD', name: 'US dollar', k: 1 },
  '€': { code: 'EUR', name: 'Euro', k: .95 },
  '£': { code: 'GBP', name: 'British pound', k: .8 },
  '¥': { code: 'JPY', name: 'Japanese yen', k: 150, dec: 0 },
  'A$': { code: 'AUD', name: 'Australian dollar', k: 1.5 },
  'C$': { code: 'CAD', name: 'Canadian dollar', k: 1.4 },
  'S$': { code: 'SGD', name: 'Singapore dollar', k: 1.35 }
};
// An amount as people write it in that currency: ₹1,23,456.00, $1,234.50, ¥1,500. money() in money.py does the same.
// Safe to put in the page as it is: a currency can be typed by people, so markup is taken out.
function fmt(cur, v, dec){ const c = CURS[cur] || {}, d = dec ?? c.dec ?? 2; return String(cur).replace(/[<>&"']/g, '') + Number(v).toLocaleString(c.loc, { minimumFractionDigits: d, maximumFractionDigits: d }) }
const money = (i, v) => v == null || v === '' ? '—' : fmt(i.cur || BC(), v);
// Estimates are shown without decimals, so they don't look more exact than they are.
const about = v => fmt(BC(), Math.round(v), 0);
// A rough price in the user's currency, from what it costs in shops in India and in the US (prices, not exchange rates).
// Other currencies go through the user's exchange rates. Null when there is no way to tell.
function local(inr, usd, cur = BC()){
  const c = CURS[cur], r = (acct && acct.rates) || {};
  const v = cur === '₹' ? inr : c && c.k ? usd * c.k : r['$'] ? usd * r['$'] : r['₹'] ? inr * r['₹'] : null;
  if (!v) return null;
  const step = 10 ** Math.max(0, Math.floor(Math.log10(v)) - 1); return Math.round(v / step) * step; // two digits: 1,234 is 1,200
}
// The currency a visitor most likely uses, from the browser's language. Rupees when it can't tell.
function guessCur(){
  const [lang, region = ''] = ((navigator.languages && navigator.languages[0]) || navigator.language || '').toLowerCase().split('-');
  const by = { in: '₹', us: '$', gb: '£', uk: '£', jp: '¥', au: 'A$', ca: 'C$', sg: 'S$', ie: '€', de: '€', fr: '€', es: '€', it: '€', nl: '€', be: '€', at: '€', pt: '€', fi: '€', gr: '€', lu: '€', sk: '€', si: '€', ee: '€', lv: '€', lt: '€', hr: '€', mt: '€', cy: '€' };
  if (region) return by[region] || '₹';
  return { ja: '¥', de: '€', fr: '€', it: '€', nl: '€', fi: '€', el: '€' }[lang] || '₹';
}
// What one unit of a currency is worth in the user's own, or 0 when no rate is set.
const rateOf = cur => !cur || cur === BC() ? 1 : (acct.rates || {})[cur] || 0;
// The user's own share: the total without what others owe for it, paid back or not.
const share = i => (+i.total || 0) - (i.splits || []).reduce((a,s) => a + s.amount, 0);
const sumOf = (list, f = 'total') => list.reduce((a,i) => a + (f === 'total' ? share(i) : +i[f] || 0) * rateOf(i.cur), 0);
// Amounts that sumOf leaves out, as text: "plus $12.00".
function leftOut(list){
  const g = {}; list.forEach(i => { if (share(i) && !rateOf(i.cur)) g[i.cur] = (g[i.cur] || 0) + share(i) });
  const l = Object.entries(g).map(([cur, v]) => money({ cur }, v)); return l.length ? 'plus ' + l.join(' and ') : '';
}
const key = i => (i.vendor || '').trim().toLowerCase() + '|' + i.date + '|' + i.total;
function isDup(i){ return i.vendor && i.date && i.total != null && items.some(o => o.id !== i.id && key(o) === key(i)) }
// unsure lists the fields that were hard to read. The server empties it once the receipt is checked.
const FIELDS = { date: 'date', vendor: 'vendor', total: 'total', tax: 'tax', payment: 'payment method' };
const doubts = i => i.reviewed ? [] : (i.unsure || []).filter(k => FIELDS[k]);
function needsReview(i){ return !i.reviewed && (i.conf < 0.7 || doubts(i).length > 0 || !i.date || !i.vendor || i.total == null) }
function tags(i){
  let t = '';
  if (needsReview(i)) t += '<span class="tag rev"' + (doubts(i).length ? ' title="Check the ' + doubts(i).map(k => FIELDS[k]).join(', ') + '"' : '') + '>Needs review</span> ';
  if (isDup(i)) t += '<span class="tag dup">Possible duplicate</span> ';
  return t || '<span class="tag ok">Looks good</span>';
}

/* ---------- capture + extraction ---------- */
function shrink(file){
  return new Promise((res, rej) => {
    const url = URL.createObjectURL(file), im = new Image();
    im.onload = () => {
      const m = 1568, s = Math.min(1, m / Math.max(im.width, im.height)), c = document.createElement('canvas');
      c.width = im.width * s; c.height = im.height * s;
      c.getContext('2d').drawImage(im, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      c.toBlob(b => { const r = new FileReader(); r.onload = () => res({ blob: b, url: r.result }); r.readAsDataURL(b) }, 'image/jpeg', .8);
    };
    im.onerror = () => { URL.revokeObjectURL(url); rej() };
    im.src = url;
  });
}
const MAX_PDF = 3 * 1024 * 1024; // same as MAX_BYTES in receipts.py
function readPdf(file){
  const blob = new Blob([file], { type: 'application/pdf' });
  return new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res({ blob, url: r.result }); r.onerror = rej; r.readAsDataURL(blob) });
}
// Sends the photo or PDF to the backend; returns {date, vendor, total, tax, currency, category, payment, confidence}
async function extract(blob, tries = 2){
  const fd = new FormData();
  fd.append('file', blob, blob.type === 'application/pdf' ? 'bill.pdf' : 'receipt.jpg');
  const r = await fetch(API_BASE + '/api/extract', { method: 'POST', body: fd });
  const wait = +r.headers.get('Retry-After'); // sent by the rate limit (middleware.py) when many bills come at once
  if (r.status === 429 && tries > 0 && wait > 0 && wait <= 90) {
    toast('Many bills at once, so going on in ' + wait + ' seconds…', wait * 1000);
    await new Promise(res => setTimeout(res, wait * 1000));
    return extract(blob, tries - 1);
  }
  if (!r.ok) throw new Error(await problem(r));
  return r.json();
}
async function addFiles(files){
  files = [...files]; if (!files.length) return;
  const csv = files.find(f => /\.csv$/i.test(f.name)); if (csv) return openImport(csv);
  let n = 0, failed = 0, why = '', added = 0; const skipped = [];
  for (const f of files) {
    const it = { img:'', date:'', vendor:'', total:null, tax:null, cat:'Other', pay:'', cur:BC(), conf:0, reviewed:false };
    toast('Reading ' + (++n) + ' of ' + files.length + '…');
    const pdf = f.type === 'application/pdf' || /\.pdf$/i.test(f.name);
    if (!pdf && !f.type.startsWith('image/')) { skipped.push(f.name + ' is not a photo or PDF.'); continue }
    if (pdf && f.size > MAX_PDF) { skipped.push(f.name + ' is larger than 3 MB.'); continue }
    let p;
    try { p = await (pdf ? readPdf(f) : shrink(f)) } catch(e){ skipped.push('Could not open ' + f.name + '.'); continue }
    it.img = p.url;
    try {
      const d = await extract(p.blob);
      it.date = /^\d{4}-\d{2}-\d{2}$/.test(d.date) ? d.date : '';
      it.vendor = d.vendor || '';
      it.total = typeof d.total === 'number' ? d.total : null;
      it.tax = typeof d.tax === 'number' ? d.tax : null;
      it.cat = CATS.includes(d.category) ? d.category : 'Other';
      it.pay = PAYS.includes(d.payment) ? d.payment : '';
      it.cur = d.currency || BC();
      it.items = Array.isArray(d.items) ? d.items : [];
      it.unsure = Array.isArray(d.unsure) ? d.unsure : [];
      it.conf = Math.max(0, Math.min(1, +d.confidence || 0.5));
    } catch(e){ failed++; why = e.message; it.conf = 0; if (pdf) it.vendor = f.name.replace(/\.[^.]+$/, '').slice(0, 200) }
    try { items.unshift(await create(it)); added++ }
    catch(e){ if (user) { draw(); toast(f.name + ' was not saved. ' + e.message) } return }
  }
  draw(); setTimeout(checkBudgets, 2500);
  const said = !added ? [] : [failed ? 'Saved, but ' + failed + ' could not be read automatically, so fill in the details.\n' + why : 'Done. Check anything marked Needs review.'];
  toast([...said, ...skipped].join('\n'), 7000);
}
$('#bUp').onclick = () => $('#fIn').click();
$('#fIn').onchange = e => { addFiles(e.target.files); e.target.value = '' };
$('#bCsv').onclick = () => $('#fCsv').click();
$('#fCsv').onchange = e => { if (e.target.files[0]) openImport(e.target.files[0]); e.target.value = '' };
$('#fCam').onchange = e => { camTo([...e.target.files]); e.target.value = '' };
const dz = $('#drop');
['dragover','dragenter'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('over') }));
['dragleave','drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('over') }));
dz.addEventListener('drop', e => addFiles(e.dataTransfer.files));

let stream, camTo = addFiles;
$('#bCam').onclick = () => openCam(addFiles);
async function openCam(to){ // to gets a list with the new photo
  camTo = to;
  try { stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false }) }
  catch(e){ toast('Live camera is blocked here, so your device’s camera picker will open.'); $('#fCam').click(); return }
  const m = $('#modal'); m.hidden = false;
  m.innerHTML = '<div class="sheet cam"><video id="vid" autoplay playsinline muted></video><div class="row" style="margin:0"><button class="btn" id="snap">Capture</button><button class="btn ghost" id="cx">Cancel</button></div></div>';
  $('#vid').srcObject = stream; $('#cx').onclick = stopCam;
  $('#snap').onclick = () => {
    const v = $('#vid'), c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight; c.getContext('2d').drawImage(v, 0, 0);
    c.toBlob(b => { stopCam(); to([new File([b], 'scan.jpg', { type: 'image/jpeg' })]) }, 'image/jpeg', .9);
  };
}
function stopCam(){ if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; $('#modal').hidden = true; $('#modal').innerHTML = '' }
$('#bMan').onclick = () => {
  const it = { img:'', date: today(), vendor:'', total:null, tax:null, cat:'Other', pay:'', cur:BC(), conf:1, reviewed:true };
  openItem(it);
};

/* ---------- views ---------- */
function draw(){ billBadge(); drawQuick(); ({ home: drawHome, list: drawList, bills: drawBills, sum: drawSum, bud: drawBud, goals: drawGoals, year: drawYear, acc: drawAcc, trash: drawTrash })[view]() }
const NO_FILTER = { q:'', tag:'', by:'', month:'', day:'', cat:'', pay:'', st:'', sort:'added' };
let flt = { ...NO_FILTER };
const SORTS = {
  added: null, // the server already sends the newest first
  date: (a,b) => (b.date || '').localeCompare(a.date || ''),
  high: (a,b) => (b.total ?? -Infinity) - (a.total ?? -Infinity),
  low: (a,b) => (a.total ?? Infinity) - (b.total ?? Infinity),
  vendor: (a,b) => (a.vendor || '').localeCompare(b.vendor || '')
};
function shown(){
  const q = flt.q.trim().toLowerCase();
  const l = items.filter(i =>
    (!q || [i.vendor, i.cat, i.pay, i.date, i.total, i.note, ...i.tags, ...i.items.map(x => x.name)].join(' ').toLowerCase().includes(q)) &&
    (!flt.month || (i.date || '').slice(0,7) === flt.month) &&
    (!flt.day || i.date === flt.day) &&
    (!flt.cat || i.cat === flt.cat) &&
    (!flt.tag || i.tags.some(t => t.toLowerCase() === flt.tag)) &&
    (!flt.by || i.by === +flt.by) &&
    (!flt.pay || (flt.pay === 'none' ? !i.pay : i.pay === flt.pay)) &&
    (!flt.st || (flt.st === 'rev' ? needsReview(i) : flt.st === 'dup' ? isDup(i) : flt.st === 'owed' ? i.splits.some(s => !s.paid) : flt.st === 'keep' ? i.keep >= today() : !needsReview(i) && !isDup(i))));
  return SORTS[flt.sort] ? l.sort(SORTS[flt.sort]) : l;
}
// Names used in earlier splits, to pick from.
const people = () => [...new Map(items.flatMap(i => i.splits).map(s => [s.name.toLowerCase(), s.name])).values()].sort();
const dayName = d => new Date(d + 'T00:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
const opts = (list, sel) => list.map(([v, t]) => '<option value="' + esc(v) + '"' + (v === sel ? ' selected' : '') + '>' + esc(t) + '</option>').join('');
// Tags as [lower case, as first typed], so Office and office are one filter.
const tagsOf = () => [...new Map(items.flatMap(i => i.tags).map(t => [t.toLowerCase(), t]))].sort((a,b) => a[0].localeCompare(b[0]));
const nameOf = id => (acct.members.find(m => m.id === id) || {}).name || '';
const sharing = () => acct.members.length > 1;
const monthsOf = () => [...new Set(items.filter(i => i.date).map(i => i.date.slice(0,7)))].sort().reverse();
function drawList(){
  const c = $('#content'), rev = items.filter(needsReview).length, dup = items.filter(isDup).length, tot = sumOf(items), also = leftOut(items), old = oldItems().length, months = monthsOf();
  const allTags = tagsOf();
  if (!months.includes(flt.month)) flt.month = '';
  if (!allTags.some(t => t[0] === flt.tag)) flt.tag = '';
  if (!sharing()) flt.by = '';
  const pick = (k, label, list) => '<select data-f="' + k + '" aria-label="' + label + '">' + opts(list, flt[k]) + '</select>';
  let h = billStrip() + budgetStrip() + '<div class="stats"><div class="stat"><small>Receipts</small><div>' + items.length + '</div></div><div class="stat"><small>Total spent</small><div class="mono">' + money({}, tot) + '</div>' + (also ? '<small>' + also + '</small>' : '') + '</div><div class="stat"><small>Need review</small><div>' + rev + '</div></div><div class="stat"><small>Duplicates</small><div>' + dup + '</div></div></div>';
  if (old) h += '<div class="row"><button class="btn sm" id="imp">Import ' + old + ' saved in this browser</button></div>';
  if (!items.length) h += '<div class="empty"><b>No receipts yet</b><br>Scan one with the camera or drop a photo on the left.</div>';
  else h += '<div class="filters"><input type="search" data-f="q" placeholder="Search vendor, item, tag, note, amount" aria-label="Search receipts" value="' + esc(flt.q) + '">' +
    pick('month', 'Month', [['', 'Month'], ...months.map(m => [m, m])]) +
    pick('cat', 'Category', [['', 'Category'], ...CATS.map(x => [x, x])]) +
    pick('pay', 'Payment method', [['', 'Payment'], ...PAYS.filter(Boolean).map(x => [x, x]), ['none', 'Not shown']]) +
    pick('st', 'Status', [['', 'Status'], ['rev', 'Needs review'], ['dup', 'Possible duplicate'], ['ok', 'Looks good'], ['owed', 'Others owe me'], ['keep', 'Warranty or return open']]) +
    (allTags.length ? pick('tag', 'Tag', [['', 'Tag'], ...allTags]) : '') +
    (sharing() ? pick('by', 'Added by', [['', 'Everyone'], ...acct.members.map(m => [String(m.id), m.name])]) : '') +
    pick('sort', 'Sort by', [['added', 'Newest'], ['date', 'Latest date'], ['high', 'Highest total'], ['low', 'Lowest total'], ['vendor', 'Vendor A to Z']]) +
    '</div><div id="rows"></div>';
  c.innerHTML = h;
  // Only the rows are redrawn while filtering, so the search box keeps its focus.
  c.querySelectorAll('[data-f]').forEach(el => el.oninput = () => { flt[el.dataset.f] = el.value; if (el.dataset.f === 'month') flt.day = ''; drawRows() });
  if (items.length) drawRows();
  if (old) $('#imp').onclick = importOld;
  const s = $('#billGo'); if (s) s.onclick = () => go('bills');
}
// Ids of the ticked receipts. Only rows on screen can stay ticked, so nothing hidden is ever changed.
const sel = new Set();
function pickBar(){
  if (!sel.size) return '';
  return '<div class="row picked"><b role="status">' + sel.size + ' selected</b><select id="pCat" aria-label="Set category">' + opts([['', 'Set category'], ...CATS.map(x => [x, x])], '') + '</select><select id="pPay" aria-label="Set payment method">' + opts([['', 'Set payment'], ...PAYS.filter(Boolean).map(x => [x, x])], '') + '</select><form id="pTag"><input maxlength="30" placeholder="Add a tag" aria-label="Add a tag, then press Enter"></form><button class="btn danger sm" id="pDel">Delete</button><button class="btn ghost sm" id="pNone">Cancel</button></div>';
}
async function bulk(ids, action, value){
  const n = t => ids.length + ' receipt' + (ids.length > 1 ? 's' : '') + ' ' + t;
  try {
    const rows = (await api('/api/receipts/bulk', 'POST', { ids, action, value: value || '' })).map(fromApi);
    sel.clear();
    if (action === 'delete' || action === 'restore') await load(); // bills can change too
    else items = items.map(i => rows.find(x => x.id === i.id) || i);
    if (!user) return;
    draw();
    if (action === 'delete') toast(n('moved to the trash.'), 0, { label: 'Undo', run: () => bulk(ids, 'restore') });
    else toast(n(action === 'restore' ? 'restored.' : 'updated.'));
    setTimeout(checkBudgets, 2500);
  } catch(e){ if (user) toast('Nothing was changed. ' + e.message) }
}
function drawRows(){
  const l = shown(), seen = new Set(l.map(i => i.id));
  sel.forEach(id => seen.has(id) || sel.delete(id));
  const box = $('#rows'), on = Object.keys(NO_FILTER).some(k => k !== 'sort' && flt[k]);
  box.innerHTML = '<div class="row found"><span class="fine" role="status">' + (on ? 'Showing ' + l.length + ' of ' + items.length + (flt.day ? ', only ' + dayName(flt.day) : '') + ', total ' + [money({}, sumOf(l)), leftOut(l)].filter(Boolean).join(', ') : '') + '</span><span class="acts-r">' +
    (on ? '<button class="btn ghost sm" id="clr">Clear filters</button> ' : '') + '<button class="btn ghost sm" id="exp"' + (l.length ? '' : ' disabled') + '>Export ' + (on ? 'these' : 'CSV') + '</button> <button class="btn ghost sm" id="bTrash">Trash</button></span></div>' + pickBar() +
    (l.length ? '<div class="scroll"><table><thead><tr><th class="tick"><input type="checkbox" id="pAll" aria-label="Select all shown"' + (sel.size === l.length ? ' checked' : '') + '></th><th></th><th>Date</th><th>Vendor</th><th class="num">Total</th><th class="num">Tax</th><th>Category</th><th>Paid by</th><th>Status</th></tr></thead><tbody>' + l.map(i => '<tr data-id="' + i.id + '"' + (sel.has(i.id) ? ' class="sel"' : '') + '><td class="tick"><input type="checkbox"' + (sel.has(i.id) ? ' checked' : '') + ' aria-label="Select ' + esc(i.vendor || 'receipt') + '"></td><td>' + (i.pdf ? '<div class="thumb pdf">PDF</div>' : i.img ? '<img class="thumb" alt="" loading="lazy" src="' + i.img + '">' : '<div class="thumb"></div>') + '</td><td class="when">' + esc(i.date || '—') + '</td><td>' + esc(i.vendor || 'Unnamed') + (sharing() ? '<span class="fine vnote">Added by ' + esc(nameOf(i.by)) + '</span>' : '') + (i.note ? '<span class="fine vnote" title="' + esc(i.note) + '">' + esc(i.note) + '</span>' : '') + (i.keep >= today() ? '<span class="fine vnote">Warranty or return until ' + dayName(i.keep) + '</span>' : '') + (i.tags.length ? '<div>' + i.tags.map(t => '<span class="chip">' + esc(t) + '</span>').join('') + '</div>' : '') + '</td><td class="num">' + money(i, i.total) + (i.cur !== BC() && i.total != null && rateOf(i.cur) ? '<span class="fine vnote">' + money({}, i.total * rateOf(i.cur)) + '</span>' : '') + (i.splits.length ? '<span class="fine vnote">Your share ' + money(i, share(i)) + '</span>' : '') + '</td><td class="num">' + money(i, i.tax) + '</td><td>' + esc(i.cat) + '</td><td>' + esc(i.pay || '—') + '</td><td>' + tags(i) + '</td></tr>').join('') + '</tbody></table></div>'
      : '<div class="empty"><b>No receipts match</b><br>Try a different search or clear the filters.</div>');
  box.querySelectorAll('tbody tr').forEach(r => {
    const id = +r.dataset.id, tick = r.querySelector('.tick input');
    r.onclick = () => openItem(items.find(i => i.id === id));
    r.querySelector('.tick').onclick = e => e.stopPropagation(); // ticking must not open the receipt
    tick.onchange = () => { tick.checked ? sel.add(id) : sel.delete(id); drawRows(); const again = $('tr[data-id="' + id + '"] .tick input'); if (again) again.focus() };
  });
  if (l.length) $('#pAll').onchange = e => { l.forEach(i => e.target.checked ? sel.add(i.id) : sel.delete(i.id)); drawRows(); $('#pAll').focus() };
  if (sel.size) {
    $('#pCat').onchange = e => bulk([...sel], 'category', e.target.value);
    $('#pPay').onchange = e => bulk([...sel], 'payment', e.target.value);
    $('#pTag').onsubmit = e => { e.preventDefault(); const t = e.target.firstChild.value.trim(); if (t.includes(',')) toast('Add one tag at a time, without commas.'); else if (t) bulk([...sel], 'tag', t) };
    $('#pDel').onclick = () => bulk([...sel], 'delete');
    $('#pNone').onclick = () => { sel.clear(); drawRows() };
  }
  $('#bTrash').onclick = () => go('trash');
  $('#exp').onclick = () => exportCSV(l);
  if (on) $('#clr').onclick = () => { flt = { ...NO_FILTER, sort: flt.sort }; drawList() };
}
async function drawTrash(){
  const c = $('#content');
  c.innerHTML = '<div class="row" style="justify-content:space-between"><h2 style="margin:0">Trash</h2><button class="btn ghost sm" id="tBack">Back to receipts</button></div><div id="tList"></div>';
  $('#tBack').onclick = () => go('list');
  let l;
  try { l = await api('/api/receipts/trash') } catch(e){ if (user) toast(e.message); return }
  const box = $('#tList'); if (!box) return; // moved to another page meanwhile
  if (!l.length) { box.innerHTML = '<div class="empty"><b>The trash is empty</b><br>Deleted receipts stay here for 30 days.</div>'; return }
  box.innerHTML = '<p class="fine" style="margin-bottom:14px">Receipts are removed for good 30 days after they were deleted.</p><div class="stack">' + l.map(i => '<div class="bill"><div><b>' + esc(i.vendor || 'Unnamed') + '</b><span class="fine">' + money({ cur: i.currency }, i.total) + ', ' + esc(i.date || 'no date') + '</span></div><span class="tag rev">' + (i.days_left ? i.days_left + ' day' + (i.days_left > 1 ? 's' : '') + ' left' : 'Last day') + '</span><div class="acts"><button class="btn sm" data-back="' + i.id + '">Restore</button></div></div>').join('') + '</div><div class="row" style="margin-top:16px"><button class="btn danger sm" id="tEmpty">Empty the trash</button></div>';
  box.querySelectorAll('[data-back]').forEach(b => b.onclick = () => bulk([+b.dataset.back], 'restore'));
  $('#tEmpty').onclick = async () => {
    if (!confirm('Remove ' + (l.length > 1 ? 'these ' + l.length + ' receipts' : 'this receipt') + ' for good? This cannot be undone.')) return;
    try { await api('/api/receipts/trash', 'DELETE'); if (user) drawTrash() } catch(e){ if (user) toast(e.message) }
  };
}
let sumMonth = '';
function drawSum(){
  const c = $('#content'), months = monthsOf();
  if (!months.length) { c.innerHTML = '<div class="empty"><b>Nothing to summarise yet</b><br>Add a receipt with a date and your monthly totals appear here.</div>'; return }
  if (!months.includes(sumMonth)) sumMonth = months[0];
  const inM = items.filter(i => i.date && i.date.slice(0,7) === sumMonth);
  const group = f => { const g = {}; inM.forEach(i => g[f(i)] = (g[f(i)] || 0) + sumOf([i])); return Object.entries(g).sort((a,b) => b[1] - a[1]) };
  const bars = rows => { const mx = Math.max(...rows.map(r => r[1]), 1); return '<div class="bars">' + rows.map(r => '<div class="brow"><span>' + esc(r[0]) + '</span><div class="btrack"><i style="width:' + Math.max(0, r[1] / mx * 100) + '%"></i></div><span class="num">' + money({}, r[1]) + '</span></div>').join('') + '</div>' };
  const tot = sumOf(inM), tax = sumOf(inM, 'tax'), also = leftOut(inM), things = {};
  inM.forEach(i => i.items.forEach(x => { const k = x.name.trim().toLowerCase(), t = things[k] = things[k] || [x.name.trim(), 0]; t[1] += (+x.amount || 0) * rateOf(i.cur) }));
  const topItems = Object.values(things).filter(t => t[1] > 0).sort((a,b) => b[1] - a[1]).slice(0,8);
  const mt = {}; items.filter(i => i.date).forEach(i => { const k = i.date.slice(0,7); mt[k] = (mt[k] || 0) + sumOf([i]) });
  const [y, m] = sumMonth.split('-').map(Number), prev = m === 1 ? (y - 1) + '-12' : y + '-' + String(m - 1).padStart(2,'0'), diff = tot - (mt[prev] || 0);
  c.innerHTML = '<div class="row"><h2 style="margin:0">Month</h2><select id="mSel">' + months.map(m => '<option ' + (m === sumMonth ? 'selected' : '') + '>' + m + '</option>').join('') + '</select><span class="acts-r" style="margin-left:auto">' + pdfLink('month', sumMonth, 'Month PDF', 'sm', 'bPdf') + pdfLink('year', sumMonth.slice(0,4), sumMonth.slice(0,4) + ' PDF', 'ghost sm') + '<button class="btn ghost sm" id="bPrint">Print</button></span></div>' +
    '<div class="stats"><div class="stat"><small>Spent</small><div class="mono">' + money({}, tot) + '</div>' + (also ? '<small>' + also + '</small>' : '') + '</div><div class="stat"><small>Compared with ' + prev + '</small><div class="mono">' + (prev in mt ? (diff < 0 ? '−' : '+') + money({}, Math.abs(diff)) : '—') + '</div></div><div class="stat"><small>Tax</small><div class="mono">' + money({}, tax) + '</div></div><div class="stat"><small>Receipts</small><div>' + inM.length + '</div></div></div>' +
    calendar(y, m, inM) +
    '<div class="cols"><div><h2>By category</h2>' + bars(group(i => i.cat)) + '</div><div><h2>By payment method</h2>' + bars(group(i => i.pay || 'Not shown')) + '</div>' +
    '<div><h2>Top vendors</h2>' + bars(group(i => i.vendor || 'Unnamed').slice(0,5)) + '</div><div><h2>Last months</h2>' + bars(Object.keys(mt).sort().slice(-6).map(k => [k, mt[k]])) + '</div>' + (topItems.length ? '<div><h2>Top items</h2>' + bars(topItems) + '</div>' : '') + '</div>' +
    (also ? '<p class="fine" style="margin-top:16px">' + also.replace('plus ', '') + ' could not be added, because no exchange rate is set. You can set one in your account.</p>' : '');
  $('#bPrint').onclick = () => {
    const table = (head, rows, cls) => '<table class="' + (cls || '') + '"><thead><tr>' + head.map(h => '<th' + (h[1] ? ' class="num"' : '') + '>' + h[0] + '</th>').join('') + '</tr></thead><tbody>' + rows.map(r => '<tr>' + r.map((v, n) => '<td' + (head[n][1] ? ' class="num"' : '') + '>' + esc(v) + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
    const split = (title, f) => '<h2>' + title + '</h2>' + table([[title.replace('By ', '').replace(/^./, x => x.toUpperCase())], ['Total', 1]], group(f).map(r => [r[0], money({}, r[1])]), 'narrow');
    const name = new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
    $('#report').innerHTML = '<h1>Expenses for ' + name + '</h1><p>' + esc(acct.members.map(x => x.name).join(', ')) + '. ' + inM.length + ' receipt' + (inM.length > 1 ? 's' : '') + ', total ' + money({}, tot) + (also ? ' ' + also : '') + ', including tax of ' + money({}, tax) + '.</p>' +
      split('By category', i => i.cat) + split('By payment method', i => i.pay || 'Not shown') + '<h2>Receipts</h2>' +
      table([['Date'], ['Vendor'], ['Category'], ['Paid by'], ['Tax', 1], ['Total', 1]], [...inM].sort((a,b) => a.date.localeCompare(b.date)).map(i => [i.date, i.vendor || 'Unnamed', i.cat, i.pay || '—', money(i, i.tax), money(i, i.total)]));
    // The title becomes the suggested file name when saving as PDF.
    const title = document.title; document.title = 'Expenses ' + sumMonth; print(); document.title = title;
  };
  c.querySelectorAll('[data-day]').forEach(b => b.onclick = () => { flt = { ...NO_FILTER, month: sumMonth, day: b.dataset.day }; go('list') });
  $('#mSel').onchange = e => { sumMonth = e.target.value; drawSum() };
}

// One square per day, darker the more was spent. A day with receipts opens them.
function calendar(y, m, list){
  const by = {}; list.forEach(i => (by[i.date] = by[i.date] || []).push(i));
  const sums = Object.fromEntries(Object.entries(by).map(([d, l]) => [d, sumOf(l)])), top = Math.max(...Object.values(sums), 1);
  const short = v => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: v < 1e4 ? 1 : 0 }).format(Math.round(v)), days = new Date(y, m, 0).getDate();
  const week = [...Array(7)].map((_, n) => '<span class="fine" aria-hidden="true">' + new Date(2024, 0, n + 1).toLocaleDateString(undefined, { weekday: 'short' }) + '</span>').join(''); // 1 January 2024 was a Monday
  const cells = [...Array(days)].map((_, n) => {
    const d = y + '-' + String(m).padStart(2,'0') + '-' + String(n + 1).padStart(2,'0'), l = by[d], now = d === today() ? ' now' : '', at = n ? '' : ' style="grid-column:' + ((new Date(y, m - 1, 1).getDay() + 6) % 7 + 1) + '"';
    if (!l) return '<div class="day' + now + '"' + at + '><small>' + (n + 1) + '</small></div>';
    return '<button class="day has' + now + '" data-day="' + d + '"' + at + ' aria-label="' + dayName(d) + ': ' + money({}, sums[d]) + ', ' + l.length + ' receipt' + (l.length > 1 ? 's' : '') + '"><i style="opacity:' + (0.08 + 0.27 * Math.max(0, sums[d]) / top).toFixed(2) + '"></i><small>' + (n + 1) + '</small><b>' + (l.some(i => i.total != null) ? short(sums[d]) : '—') + '</b></button>';
  }).join('');
  return '<div class="sect" style="margin:0 0 26px"><h2>Day by day</h2><p class="fine">What you spent each day, in ' + esc(BC()) + '. Choose a day to see its receipts.</p><div class="cal">' + week + cells + '</div></div>';
}

/* ---------- home: this month at a glance ---------- */
// The figures come from backend/app/month.py, so this page and Buddy always agree.
async function drawHome(){
  showHome();
  let d; try { d = await api('/api/month') } catch(e){ return }
  if (!user) return;
  const same = JSON.stringify(d) === JSON.stringify(plan); plan = d;
  if (!same && view === 'home' && $('#modal').hidden) showHome();
}
// Shops the user said are not monthly bills, kept in this browser only.
const noBillKey = () => 'rs:nobill:' + user.email;
function notBills(){ try { return JSON.parse(localStorage.getItem(noBillKey())) || [] } catch(e){ return [] } }
// First steps for a new account. They disappear once done, or when the user hides them.
const startKey = () => 'rs:started:' + user.email;
function firstSteps(d){
  try { if (localStorage.getItem(startKey())) return '' } catch(e){}
  const steps = [
    [d.incomes.length, 'Add your income', 'So you can see what is left to spend.', 'income'],
    [items.length, 'Add your first receipt', 'Take a photo, choose a file, or give a pile of them to Buddy.', 'receipt'],
    [Object.keys({ ...bud.limits, ...bud.cat_limits }).length, 'Set a budget', 'You get a warning at 80% and when it is used up.', 'budget'],
    [bills.length, 'Add a monthly bill', 'Rent, electricity or phone, so a due date never surprises you.', 'bill'],
    [year.answers, 'Plan your year', 'A short quiz that sets a budget for every month, with more for vacations.', 'year']
  ], done = steps.filter(s => s[0]).length;
  if (done === steps.length) return '';
  return '<div class="sect" style="margin:0 0 22px"><div class="row" style="justify-content:space-between;margin-bottom:10px"><h2 style="margin:0">Getting started</h2><span class="fine">' + done + ' of ' + steps.length + ' done <button class="link" id="sHide">Hide</button></span></div><div class="stack">' +
    steps.map(s => '<div class="bill"><div><b>' + s[1] + '</b><span class="fine">' + s[2] + '</span></div>' + (s[0] ? '<span class="tag ok">Done</span>' : '<span></span><div class="acts"><button class="btn sm" data-step="' + s[3] + '" aria-label="' + s[1] + '">Start</button></div>') + '</div>').join('') +
    '</div><p class="fine" style="margin-top:8px">Not sure where to begin? <button class="link" id="sAsk">Ask Buddy to set it up with you</button></p></div>';
}
function showHome(){
  const c = $('#content'), d = plan, name = new Date().toLocaleDateString(undefined, { month: 'long', year: 'numeric' }), rev = items.filter(needsReview).length;
  const also = Object.entries(d.not_included_no_exchange_rate).map(([cur, v]) => money({ cur }, v)).join(' and ');
  const stat = (label, v, cls, more) => '<div class="stat' + (cls || '') + '"><small>' + label + '</small><div class="mono">' + money({}, v) + '</div>' + (more ? '<small>' + more + '</small>' : '') + '</div>';
  const used = d.income ? Math.min(100, (d.spent + d.bills_to_pay + d.put_into_goals + d.investing.set_aside) / d.income * 100) : 0, over = d.left < 0;
  const seem = d.looks_like_bills.filter(x => !notBills().includes(x.name.toLowerCase()));
  const heading = d.income ? d.forecast - d.income + d.put_into_goals + d.investing.set_aside : 0;
  const steps = firstSteps(d);
  const hour = new Date().getHours(), hi = hour < 5 || hour >= 22 ? 'Hello' : hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
  let h = '<p class="greet">' + hi + ', ' + esc(firstName()) + '</p><div class="row" style="justify-content:space-between"><h2 style="margin:0">' + name + '</h2><span class="fine">' + (d.days_left > 1 ? d.days_left + ' days to go' : 'Last day of the month') + '</span></div>' + reportStrip() + coinStrip() + confirmStrip() + steps + billStrip() +
    (rev ? '<div class="row"><span class="tag rev">' + rev + ' receipt' + (rev > 1 ? 's need' : ' needs') + ' review</span><button class="btn ghost sm" id="oRev">Check now</button></div>' : '') +
    '<div class="stats">' + (d.income ? stat('Income', d.income) : '') + stat('Spent', d.spent, '', also && 'plus ' + also) + stat('Bills to pay', d.bills_to_pay, '', d.bills_without_amount && 'plus ' + d.bills_without_amount + ' that var' + (d.bills_without_amount > 1 ? 'y' : 'ies')) + (d.put_into_goals ? stat('Put into goals', d.put_into_goals) : '') + (d.investing.set_aside ? stat('For investing', d.investing.set_aside) : '') +
    (d.income ? stat(over ? 'Short by' : 'Money left', Math.abs(d.left), over ? ' bad' : ' good') : '') + '</div>' +
    (d.income ? '<div class="btrack" role="progressbar" aria-label="Income used" aria-valuenow="' + Math.round(used) + '"><i style="width:' + used + '%' + (over ? ';background:var(--bad)' : used >= 80 ? ';background:var(--warn)' : '') + '"></i></div><p class="lead">' + (over ? 'Your spending and bills are ' + money({}, -d.left) + ' more than your income this month.' : 'You can spend about <b>' + about(d.left_per_day) + ' a day</b> and still pay every bill.') + '</p>'
      : steps ? '' : '<div class="bill"><div><b>How much money comes in each month?</b><span class="fine">Add your income to see what you have left after spending and bills.</span></div><span></span><div class="acts"><button class="btn sm" data-new>Add income</button></div></div>');
  h += investStrip(d);
  h += yearStrip(d) + quietStrip(d.no_spend_days);
  if (d.spent || d.bills_to_pay) h += '<div class="sect"><h2>Where this month is heading</h2><p style="margin:0">If you go on like this, you will have spent about <b>' + about(d.forecast) + '</b> by the end of the month' +
    (!d.income ? '.' : heading > 0 ? (d.put_into_goals || d.investing.set_aside ? '. Together with your savings and investing, that is ' : '. That is ') + about(heading) + ' more than your income.' : ', which fits your income.') + '</p><p class="fine" style="margin-top:4px">' + (d.based_on_months.length ? 'An estimate from this month’s spending, earlier months and the bills still to come.' : 'A rough guess for now. It gets better once there are earlier months to compare with.') + '</p>' +
    (d.budgets_at_risk.length ? '<div class="stack" style="margin-top:12px">' + d.budgets_at_risk.map(x => { const now = x.spent > x.limit; return '<div class="bill"><div><b>' + esc(KINDS.cat.label(x.category)) + '</b><span class="fine">' + money({}, x.spent) + ' spent of ' + money({}, x.limit) + (now ? '' : ', heading for ' + about(x.forecast)) + '</span></div><span class="tag ' + (now ? 'dup' : 'rev') + '">' + (now ? 'Over budget' : 'May go over') + '</span></div>' }).join('') + '</div><button class="btn ghost sm" id="oBud" style="margin-top:10px">See budgets</button>' : '') + '</div>';
  if (d.stands_out.length) h += '<div class="sect"><h2>What stands out</h2><ul class="out">' + d.stands_out.map(x => '<li class="' + (x.kind === 'less' ? 'good' : '') + '">' + esc(x.text) + '</li>').join('') + '</ul></div>';
  if (d.owed_to_you.length) h += '<div class="sect"><h2>Owed to you</h2><p class="fine">From bills you split. It isn’t counted in your spending.</p><div class="stack" style="margin-top:10px">' + d.owed_to_you.map((p, n) => '<div class="bill"><div><b>' + esc(p.name) + '</b><span class="fine">For ' + esc([...new Set(p.for.map(x => x.vendor || 'a receipt'))].slice(0,3).join(', ')) + (p.for.length > 3 ? ' and more' : '') + '</span></div><span class="num">' + money({ cur: p.currency }, p.amount) + '</span><div class="acts"><button class="btn sm" data-back="' + n + '" aria-label="' + esc(p.name) + ' paid you back">Paid back</button></div></div>').join('') + '</div></div>';
  if (d.warranties_ending.length) h += '<div class="sect"><h2>Warranty or return ends soon</h2><div class="stack" style="margin-top:10px">' + d.warranties_ending.map(x => '<div class="bill"><div><b>' + esc(x.vendor || 'Unnamed') + '</b><span class="fine">Until ' + dayName(x.until) + '</span></div><span class="tag rev">' + (x.days_left > 1 ? x.days_left + ' days left' : x.days_left ? 'Ends tomorrow' : 'Ends today') + '</span><div class="acts"><button class="btn ghost sm" data-open="' + x.receipt_id + '" aria-label="Open the receipt from ' + esc(x.vendor || 'Unnamed') + '">Open</button></div></div>').join('') + '</div></div>';
  if (seem.length) h += '<div class="sect"><h2>These look like monthly bills</h2><p class="fine">Add them to see them coming and have them counted before you pay.</p><div class="stack" style="margin-top:10px">' + seem.map((x, n) => '<div class="bill"><div><b>' + esc(x.name) + '</b><span class="fine">About ' + about(x.about) + ', ' + x.months + ' months in a row, around day ' + x.due_day + '</span></div><span></span><div class="acts"><button class="btn sm" data-yes="' + n + '">Add as a bill</button><button class="btn ghost sm" data-no="' + n + '">Not a bill</button></div></div>').join('') + '</div></div>';
  if (d.incomes.length) h += '<div class="sect"><div class="row" style="justify-content:space-between;margin-bottom:10px"><h2 style="margin:0">Income</h2><button class="btn ghost sm" data-new>Add income</button></div><div class="stack">' + d.incomes.map(i => '<div class="bill"><div><b>' + esc(i.name) + '</b><span class="fine">' + (i.month ? 'Only ' + i.month : 'Every month') + '</span></div><span class="num">' + money({}, i.amount) + '</span><div class="acts"><button class="btn ghost sm" data-in="' + i.id + '" aria-label="Edit ' + esc(i.name) + '">Edit</button></div></div>').join('') + '</div>' + (sharing() ? '<p class="fine" style="margin-top:8px">Only you see your income. Spending and bills are the whole household’s.</p>' : '') + '</div>';
  if (!items.length && !steps) h += '<div class="empty"><b>No receipts yet</b><br>Scan one with the camera, drop a photo, or hand a pile of bills to Buddy.</div>';
  c.innerHTML = h;
  bindReport(); bindCoins(); bindQuiet(d.no_spend_days); bindConfirm();
  $('#vAdd').onclick = openInvest; $('#vShare').onclick = openShare; $('#vAll').onclick = investHistory;
  c.querySelectorAll('[data-new]').forEach(b => b.onclick = () => openIncome({ name: '', amount: null, month: null }));
  c.querySelectorAll('[data-in]').forEach(b => b.onclick = () => openIncome(d.incomes.find(i => i.id === +b.dataset.in)));
  c.querySelectorAll('[data-yes]').forEach(b => b.onclick = () => openBill(seem[b.dataset.yes]));
  c.querySelectorAll('[data-no]').forEach(b => b.onclick = () => { try { localStorage.setItem(noBillKey(), JSON.stringify([...notBills(), seem[b.dataset.no].name.toLowerCase()])) } catch(e){} showHome() });
  const on = (id, f) => { if ($(id)) $(id).onclick = f };
  c.querySelectorAll('[data-open]').forEach(b => b.onclick = () => { const i = items.find(x => x.id === +b.dataset.open); if (i) openItem(i) });
  c.querySelectorAll('[data-back]').forEach(b => b.onclick = async () => {
    const p = d.owed_to_you[b.dataset.back];
    if (!confirm('Did ' + p.name + ' pay you back all of ' + money({ cur: p.currency }, p.amount) + '? To record only some of it, open the receipt.')) return;
    b.disabled = true;
    try { await api('/api/receipts/settle', 'POST', { name: p.name, currency: p.currency }); await load(); if (user) { draw(); toast(p.name + ' has paid you back.') } }
    catch(e){ if (user) { b.disabled = false; toast('Not saved. ' + e.message) } }
  });
  const start = { income: () => openIncome({ name: '', amount: null, month: null }), receipt: () => $('#bUp').click(), budget: () => go('bud'), bill: () => openBill({ name: '', amount: null, category: 'Other', payment: '', due_day: 1 }), year: () => openQuiz() };
  c.querySelectorAll('[data-step]').forEach(b => b.onclick = start[b.dataset.step]);
  on('#sHide', () => { try { localStorage.setItem(startKey(), '1') } catch(e){} showHome() });
  on('#sAsk', () => { openChat(true); sendChat('Help me set up my budget step by step.') });
  on('#billGo', () => go('bills')); on('#oBud', () => go('bud')); on('#oYear', () => go('year')); on('#oRev', () => { flt = { ...NO_FILTER, st: 'rev' }; go('list') });
}
function openIncome(i){
  const close = openForm(i.id ? 'Edit income' : 'Add income',
    '<label class="f"><span>What is it?</span><input id="iN" required maxlength="100" placeholder="' + esc(life().pay.replace(/^./, x => x.toUpperCase())) + '" value="' + esc(i.name) + '"></label><div class="two"><label class="f"><span>Amount (' + esc(BC()) + ')</span><input id="iA" type="number" min="0.01" step="0.01" required value="' + (i.amount ?? '') + '"></label><label class="f"><span>How often?</span><select id="iM"><option value="">Every month</option><option value="' + (i.month || ym()) + '"' + (i.month ? ' selected' : '') + '>Only ' + (i.month || 'this month') + '</option></select></label></div><div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button>' + (i.id ? '<button type="button" class="btn danger" id="iDel" style="margin-left:auto">Delete</button>' : '') + '</div>',
    async () => { await api('/api/month/income' + (i.id ? '/' + i.id : ''), i.id ? 'PUT' : 'POST', { name: $('#iN').value, amount: +$('#iA').value, month: $('#iM').value || null }); return 'Income saved.' });
  if (i.id) $('#iDel').onclick = async () => {
    if (!confirm('Delete this income?')) return;
    try { await api('/api/month/income/' + i.id, 'DELETE'); if (user) close() } catch(e){ if (user) toast('Not deleted. ' + e.message) }
  };
}

/* ---------- monthly bills ---------- */
const today = () => { const d = new Date(); return ym() + '-' + String(d.getDate()).padStart(2,'0') };
// Where a bill stands this month. Day 31 means the last day in shorter months.
function billState(b){
  const d = new Date(), last = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate(), days = Math.min(b.due_day, last) - d.getDate();
  if (b.paid_month === ym()) return { paid: true, days, cls: 'ok', text: 'Paid' };
  return { paid: false, days, cls: days < 0 ? 'dup' : days <= 3 ? 'rev' : 'ok', text: days < 0 ? 'Overdue by ' + -days + (days === -1 ? ' day' : ' days') : days === 0 ? 'Due today' : days === 1 ? 'Due tomorrow' : 'Due in ' + days + ' days' };
}
const urgent = () => bills.filter(b => { const s = billState(b); return !s.paid && s.days <= 3 });
function billBadge(){ const n = urgent().length, el = $('#billN'); el.hidden = !n; el.textContent = n; el.title = n + ' overdue or due within 3 days' }
function billStrip(){
  const u = urgent(); if (!u.length) return '';
  return '<div class="row">' + u.map(b => { const s = billState(b); return '<span class="tag ' + s.cls + '">' + esc(b.name) + ': ' + s.text.toLowerCase() + '</span>' }).join('') + '<button class="btn ghost sm" id="billGo">See bills</button></div>';
}
function drawBills(){
  const c = $('#content'), cu = { cur: BC() }, l = bills.map(b => [b, billState(b)]).sort((a,b) => a[1].paid - b[1].paid || a[1].days - b[1].days);
  const sum = paid => l.filter(x => x[1].paid === paid).reduce((a,x) => a + (paid ? sumOf(items.filter(i => i.id === x[0].receipt_id)) : x[0].amount || 0), 0);
  const open = l.filter(x => !x[1].paid), vary = open.filter(x => x[0].amount == null).length;
  c.innerHTML = '<div class="row" style="justify-content:space-between"><h2 style="margin:0">Monthly bills</h2><span class="acts-r">' + (l.length ? '<a class="btn ghost sm" href="' + API_BASE + '/api/bills/calendar.ics" download title="Due dates for the calendar on your phone or computer, with an alert the day before">Add to my calendar</a>' : '') + '<button class="btn sm" id="bNew">Add a bill</button></span></div>' +
    (l.length ? '<div class="stats"><div class="stat"><small>Still to pay' + (vary ? ', plus ' + vary + ' that var' + (vary > 1 ? 'y' : 'ies') : '') + '</small><div class="mono">' + money(cu, sum(false)) + '</div></div><div class="stat"><small>Paid this month</small><div class="mono">' + money(cu, sum(true)) + '</div></div><div class="stat"><small>Overdue</small><div>' + open.filter(x => x[1].days < 0).length + '</div></div></div><div class="stack">' +
      l.map(([b, s]) => '<div class="bill" data-id="' + b.id + '"><div><b>' + esc(b.name) + '</b><span class="fine">' + (b.amount == null ? 'Amount varies' : money(cu, b.amount)) + ', due on day ' + b.due_day + ', ' + esc(b.category) + '</span></div><span class="tag ' + s.cls + '">' + s.text + '</span><div class="acts">' + (s.paid ? (items.some(i => i.id === b.receipt_id) ? '<button class="btn ghost sm" data-do="view">See receipt</button>' : '') : '<button class="btn sm" data-do="pay">Record payment</button>') + '<button class="btn ghost sm" data-do="edit" aria-label="Edit ' + esc(b.name) + '">Edit</button></div></div>').join('') + '</div>'
      : '<div class="empty"><b>No monthly bills yet</b><br>Add rent, electricity or subscriptions to see what is due and when.</div>');
  $('#bNew').onclick = () => openBill({ name:'', amount:null, category:'Other', payment:'', due_day:1 });
  c.querySelectorAll('.bill').forEach(el => {
    const b = bills.find(x => x.id === +el.dataset.id);
    el.querySelectorAll('[data-do]').forEach(x => x.onclick = () => ({
      edit: () => openBill(b),
      view: () => openItem(items.find(i => i.id === b.receipt_id)),
      pay: () => payForm(b)
    })[x.dataset.do]());
  });
}
const payForm = b => openItem({ img:'', date: today(), vendor: b.name, total: b.amount, tax:null, cat: b.category, pay: b.payment, cur: BC(), conf:1, reviewed:true, bill: b.id });
function openBill(b){
  const m = $('#modal'); m.hidden = false;
  m.innerHTML = '<form class="sheet cam" role="dialog" aria-label="Monthly bill"><h2>' + (b.id ? 'Edit bill' : 'Add a monthly bill') + '</h2>' +
    '<label class="f"><span>Name</span><input id="lN" required maxlength="200" value="' + esc(b.name) + '"></label>' +
    '<div class="two"><label class="f"><span>Amount (empty if it varies)</span><input id="lA" type="number" min="0.01" step="0.01" value="' + (b.amount ?? '') + '"></label><label class="f"><span>Due day of the month</span><input id="lD" type="number" min="1" max="31" required value="' + b.due_day + '"></label></div>' +
    '<div class="two"><label class="f"><span>Category</span><select id="lC">' + opts(CATS.map(x => [x, x]), b.category) + '</select></label><label class="f"><span>Usually paid by</span><select id="lP">' + opts(PAYS.map(x => [x, x || 'Not set']), b.payment) + '</select></label></div>' +
    '<div class="row" style="margin:14px 0 0"><button class="btn" id="lS">Save</button><button type="button" class="btn ghost" id="lX">Close</button>' + (b.id ? '<button type="button" class="btn danger" id="lDel" style="margin-left:auto">Delete</button>' : '') + '</div></form>';
  const close = () => { m.hidden = true; m.innerHTML = ''; draw() };
  $('#lX').onclick = close; m.onclick = e => { if (e.target === m) close() };
  m.firstChild.onsubmit = async e => {
    e.preventDefault(); $('#lS').disabled = true;
    const body = { name: $('#lN').value, amount: $('#lA').value === '' ? null : +$('#lA').value, due_day: +$('#lD').value, category: $('#lC').value, payment: $('#lP').value, ...(b.id ? {} : { receipt_id: b.receipt_id || null }) };
    try {
      const saved = await api('/api/bills' + (b.id ? '/' + b.id : ''), b.id ? 'PUT' : 'POST', body);
      bills = b.id ? bills.map(x => x.id === b.id ? saved : x) : [...bills, saved];
      close(); toast('Bill saved.');
    } catch(err){ if (user) { $('#lS').disabled = false; toast('Not saved. ' + err.message) } }
  };
  if (b.id) $('#lDel').onclick = async () => {
    if (!confirm('Delete this bill? Receipts already recorded for it are kept.')) return;
    try { await api('/api/bills/' + b.id, 'DELETE'); bills = bills.filter(x => x.id !== b.id); close() }
    catch(err){ if (user) toast('Not deleted. ' + err.message) }
  };
}
async function payBill(id, i){
  const d = await api('/api/bills/' + id + '/pay', 'POST', { month: ym(), receipt: toApi(i) });
  bills = bills.map(b => b.id === id ? d.bill : b);
  return fromApi(d.receipt);
}

/* ---------- review sheet: image beside data ---------- */
// An item without an id is new and is only stored once the user saves it.
function openItem(i){
  const m = $('#modal'); m.hidden = false;
  const note = needsReview(i) ? '<div class="note">' + (i.conf === 0 && !i.img ? 'Add the details from your bill.' : doubts(i).length ? 'Please check the ' + doubts(i).map(k => FIELDS[k]).join(', ').replace(/, ([^,]*)$/, ' and $1') + ' against the image. It was hard to read.' : 'The reading looked uncertain. Compare with the image and fix anything wrong.') + '</div>' : '';
  const f = k => '<label class="f' + (doubts(i).includes(k) ? ' unsure' : '') + '">';
  m.innerHTML = '<div class="sheet" role="dialog" aria-label="Review receipt"><div>' + (i.pdf ? '<iframe class="big" title="PDF bill" src="' + i.img + '"></iframe><p class="fine" style="margin-top:8px"><a href="' + i.img + '" target="_blank" rel="noopener" style="color:var(--stamp)">Open the PDF in a new tab</a></p>' : i.img ? '<img class="big" alt="Receipt" src="' + i.img + '">' : '<div class="noimg">No preview. This entry has no image.</div>') + '</div><div>' + note +
    f('date') + '<span>Date</span><input id="eD" type="date" value="' + esc(i.date) + '"></label>' + f('vendor') + '<span>Vendor</span><input id="eV" maxlength="200" list="eVs" autocomplete="off" value="' + esc(i.vendor) + '"><datalist id="eVs">' + [...new Set(items.map(x => x.vendor).filter(Boolean))].sort().map(v => '<option value="' + esc(v) + '">').join('') + '</datalist></label>' +
    '<div class="two">' + f('total') + '<span>Total</span><input id="eT" type="number" step="0.01" value="' + (i.total ?? '') + '"></label>' + f('tax') + '<span>Tax</span><input id="eX" type="number" step="0.01" value="' + (i.tax ?? '') + '"></label></div>' +
    '<div class="two"><label class="f"><span>Category</span><select id="eC">' + CATS.map(c => '<option ' + (c === i.cat ? 'selected' : '') + '>' + c + '</option>').join('') + '</select></label>' + f('payment') + '<span>Paid by</span><select id="eP">' + PAYS.map(p => '<option value="' + p + '" ' + (p === i.pay ? 'selected' : '') + '>' + (p || 'Not shown') + '</option>').join('') + '</select></label></div>' +
    '<div class="two"><label class="f"><span>Tags, with commas between</span><input id="eG" maxlength="320" placeholder="office, warranty" value="' + esc((i.tags || []).join(', ')) + '"></label><label class="f"><span>Currency symbol</span><input id="eU" maxlength="4" value="' + esc(i.cur) + '"></label></div>' +
    '<div class="f"><span class="fine">Items</span><div id="eI"></div><div class="row" style="margin:6px 0 0"><button type="button" class="btn ghost sm" id="eA">Add an item</button><span class="fine" id="eM" role="status"></span></div></div>' +
    '<div class="f" style="margin-top:14px"><span class="fine">Split with others</span><div id="eS"></div><datalist id="eSs">' + people().map(n => '<option value="' + esc(n) + '">').join('') + '</datalist><div class="row" style="margin:6px 0 0"><button type="button" class="btn ghost sm" id="eSa">Split with someone</button><button type="button" class="link" id="eSe">Split equally</button></div><p class="fine" id="eSm" role="status" style="margin-top:6px"></p></div>' +
    '<label class="f"><span>Warranty or return until</span><input id="eK" type="date" value="' + esc(i.keep || '') + '"></label><div class="row" style="margin:-6px 0 0;gap:2px"><span class="fine">From the bill’s date:</span>' + [['30 days', 30], ['1 year', 0, 1], ['2 years', 0, 2]].map(x => '<button type="button" class="link" data-keep="' + x.slice(1).join() + '">' + x[0] + '</button>').join('') + '</div>' +
    '<label class="f"><span>Note</span><textarea id="eN" maxlength="1000">' + esc(i.note) + '</textarea></label>' +
    '<div class="row" style="margin-top:14px"><button class="btn" id="sv">Save</button><button class="btn ghost" id="cl">Close</button><button class="btn danger" id="dl" style="margin-left:auto">Delete</button></div></div></div>';
  const close = () => { m.hidden = true; m.innerHTML = ''; draw() };
  const line = (x = { name: '', qty: 1, amount: null }) => {
    $('#eI').insertAdjacentHTML('beforeend', '<div class="item"><input data-i="name" maxlength="200" placeholder="Item" aria-label="Item" value="' + esc(x.name) + '"><input data-i="qty" type="number" min="0" step="any" aria-label="Quantity" value="' + x.qty + '"><input data-i="amount" type="number" step="0.01" placeholder="Amount" aria-label="Amount for this line" value="' + (x.amount ?? '') + '"><button type="button" class="link" aria-label="Remove item">✕</button></div>');
    $('#eI').lastChild.querySelector('button').onclick = e => { e.target.parentNode.remove(); check() };
  };
  const lines = () => [...document.querySelectorAll('#eI .item')].map(r => { const v = k => r.querySelector('[data-i=' + k + ']').value.trim(); return { name: v('name'), qty: +v('qty') > 0 ? +v('qty') : 1, amount: v('amount') === '' ? null : +v('amount') } }).filter(x => x.name);
  // Bills print items with or without the tax, so either sum counts as a match.
  const check = () => {
    const l = lines().filter(x => x.amount != null), sum = l.reduce((a,x) => a + x.amount, 0), tot = $('#eT').value, off = (+tot || 0) - sum, cu = { cur: $('#eU').value.trim() };
    $('#eM').textContent = !l.length || tot === '' ? '' : Math.min(Math.abs(off), Math.abs(off - $('#eX').value)) < 1 ? 'Items match the total.' : 'Items add up to ' + money(cu, sum) + ', the total is ' + money(cu, tot) + '.';
  };
  (i.items || []).forEach(x => line(x));
  const person = (s = { name: '', amount: null, paid: false }) => {
    $('#eS').insertAdjacentHTML('beforeend', '<div class="item who"><input data-s="name" maxlength="60" list="eSs" autocomplete="off" placeholder="Name" aria-label="Name" value="' + esc(s.name) + '"><input data-s="amount" type="number" min="0.01" step="0.01" placeholder="Owes you" aria-label="What they owe you" value="' + (s.amount ?? '') + '"><label class="check"><input data-s="paid" type="checkbox"' + (s.paid ? ' checked' : '') + '>Paid back</label><button type="button" class="link" aria-label="Remove person">✕</button></div>');
    $('#eS').lastChild.querySelector('button').onclick = e => { e.target.parentNode.remove(); shares() };
  };
  const rowsS = () => [...document.querySelectorAll('#eS .who')].map(r => { const v = k => r.querySelector('[data-s=' + k + ']'); return { name: v('name').value.trim(), amount: +v('amount').value || 0, paid: v('paid').checked } });
  const shares = () => {
    const l = rowsS(), left = share({ total: $('#eT').value, splits: l });
    $('#eSe').hidden = !l.length;
    $('#eSm').textContent = !l.length ? '' : left < -0.004 ? 'Together they owe more than the total.' : 'Your share is ' + money({ cur: $('#eU').value.trim() }, left) + '. Only this counts in your budgets.';
  };
  const changed = () => { check(); shares() };
  (i.splits || []).forEach(s => person(s)); changed();
  $('#eSa').onclick = () => { person(); shares(); $('#eS').lastChild.firstChild.focus() };
  $('#eSe').onclick = () => { // rounded down, so any odd cent stays with the user
    const l = document.querySelectorAll('#eS [data-s=amount]'), each = Math.floor(Math.round(+$('#eT').value * 100) / (l.length + 1)) / 100;
    if (!(each > 0)) { toast('Fill in the total first.'); return }
    l.forEach(x => x.value = each); shares();
  };
  $('#eS').oninput = shares;
  m.querySelectorAll('[data-keep]').forEach(b => b.onclick = () => {
    const [days, years = 0] = b.dataset.keep.split(',').map(Number), [y, mo, d] = ($('#eD').value || today()).split('-').map(Number);
    $('#eK').value = new Date(Date.UTC(y + years, mo - 1, d + days)).toISOString().slice(0,10);
  });
  $('#eA').onclick = () => { line(); $('#eI').lastChild.firstChild.focus() };
  $('#eI').oninput = $('#eT').oninput = $('#eX').oninput = $('#eU').oninput = changed;
  $('#cl').onclick = close; m.onclick = e => { if (e.target === m) close() };
  $('#sv').onclick = async () => {
    const num = s => $(s).value === '' ? null : +$(s).value;
    const next = { ...i, date: $('#eD').value, vendor: $('#eV').value.trim(), total: num('#eT'), tax: num('#eX'), cat: $('#eC').value, pay: $('#eP').value, cur: $('#eU').value.trim() || BC(), note: $('#eN').value.trim(), items: lines(), keep: $('#eK').value, splits: rowsS().filter(s => s.name || s.amount), tags: $('#eG').value.split(',').map(t => t.trim()).filter(Boolean), reviewed: true };
    if (next.tags.length > 10 || next.tags.some(t => t.length > 30)) { toast('Use up to 10 tags of up to 30 characters each.'); return }
    if (next.splits.some(s => !s.name || !(s.amount > 0))) { toast('Give everyone you split with a name and an amount.'); return }
    if (share(next) < -0.004) { toast('The others owe more than the total. Change their amounts.'); return }
    $('#sv').disabled = true;
    try {
      const saved = i.id ? fromApi(await api('/api/receipts/' + i.id, 'PUT', toApi(next))) : i.bill ? await payBill(i.bill, next) : await create(next);
      items = i.id ? items.map(x => x.id === i.id ? saved : x) : [saved, ...items];
      close(); setTimeout(checkBudgets, 2500);
      toast(isDup(saved) ? 'Saved. This looks like a duplicate of another receipt.' : 'Saved.');
    } catch(e){ if (user) { $('#sv').disabled = false; toast('Not saved. ' + e.message) } }
  };
  if (!i.id) $('#dl').hidden = true;
  $('#dl').onclick = () => { close(); bulk([i.id], 'delete') };
  // Same shop as before: fill in what is still unset from the latest receipt there.
  $('#eV').onchange = () => {
    const v = $('#eV').value.trim().toLowerCase(), last = v && items.find(x => x.id !== i.id && x.vendor.toLowerCase() === v);
    if (!last) return;
    if ($('#eC').value === 'Other') $('#eC').value = last.cat;
    if (!$('#eP').value) $('#eP').value = last.pay;
  };
}
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#modal').hidden) { stopCam(); $('#modal').hidden = true; $('#modal').innerHTML = ''; draw() } });

/* ---------- budgets: monthly limits per payment method and per category ---------- */
// Both kinds work the same way; only the receipt field and the saved lists differ.
const KINDS = {
  pay: { names: PAYS.filter(Boolean), limits: () => bud.limits, alerted: () => bud.alerted, off: () => (bud.carried || {}).payment || {}, label: p => p },
  cat: { names: CATS, limits: () => bud.cat_limits, alerted: () => bud.cat_alerted, off: () => (bud.carried || {}).category || {}, label: p => p === 'Other' ? 'Other category' : p }
};
let bud = { limits:{}, alerted:{}, cat_limits:{}, cat_alerted:{}, when:'new', last:'', carried: { payment:{}, category:{} } }, remTimer;
// This month's limit: what was set, less what going over last month took off (worked out by the server).
const limitOf = (k, p) => Math.max(0, (+KINDS[k].limits()[p] || 0) - (+KINDS[k].off()[p] || 0));
const ym = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2,'0') };
const daysLeft = () => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate() - d.getDate() + 1 };
// Saves run one after another, so an earlier one can never overwrite a later one.
let budSave = Promise.resolve();
function saveBud(){
  const body = JSON.parse(JSON.stringify(bud));
  budSave = budSave.then(() => api('/api/budget', 'PUT', body)).catch(e => { if (user) toast('Budget not saved. ' + e.message) });
}
function spentBy(k, p){ return sumOf(items.filter(i => i[k] === p && i.date && i.date.slice(0,7) === ym())) }
function bstat(){
  return Object.entries(KINDS).flatMap(([k, K]) => K.names.filter(p => K.limits()[p] > 0).map(p => { const lim = limitOf(k, p), sp = spentBy(k, p); return { k, key: p, p: K.label(p), lim, sp, left: lim - sp, pct: sp / lim * 100 } }));
}
function bmsg(s){ const cu = { cur: BC() }; if (!s.lim) return s.p + ': nothing left this month, because last month went over'; return s.left >= 0 ? s.p + ': ' + money(cu, s.left) + ' left of ' + money(cu, s.lim) + ' (' + Math.round(s.pct) + '% used, ' + daysLeft() + ' days to go)' : s.p + ': over budget by ' + money(cu, -s.left) }
function notify(title, body, ms){ toast(title + '\n' + body, ms || 9000); try { if ('Notification' in window && Notification.permission === 'granted') new Notification(title, { body }) } catch(e){} }
function digest(manual){
  const l = urgent().map(b => b.name + ': ' + billState(b).text.toLowerCase()).concat(bstat().map(bmsg));
  if (l.length) notify('Bills and budgets', l.join('\n')); else if (manual) toast('Set a monthly budget or add a bill first, then I can remind you.');
}
function checkBudgets(){
  if (!user) return; const out = []; let ch = false;
  bstat().forEach(s => {
    const lv = s.pct >= 100 ? 100 : s.pct >= 80 ? 80 : 0, al = KINDS[s.k].alerted(), a = al[s.key];
    if (lv && !(a && a.m === ym() && a.l >= lv)) { al[s.key] = { m: ym(), l: lv }; out.push(bmsg(s)); ch = true }
  });
  if (ch) { saveBud(); notify(out.length > 1 ? 'Budgets running low' : 'Budget alert', out.join('\n')) }
}
function stopRem(){ clearInterval(remTimer) }
function startRem(){ stopRem(); const m = +bud.when; if (m > 0) remTimer = setInterval(() => digest(), m * 60000) }
function initBud(){
  startRem();
  const t = new Date().toDateString();
  if (bud.when === 'daily' && bud.last !== t) { bud.last = t; saveBud(); setTimeout(digest, 1500) }
}
function budgetStrip(){
  const s = bstat(), cu = { cur: BC() };
  if (!s.length) return '<div class="fine" style="margin-bottom:12px">Set monthly limits in Budgets to get alerts.</div>';
  return '<div class="row">' + s.map(x => '<span class="tag ' + (x.pct >= 100 ? 'dup' : x.pct >= 80 ? 'rev' : 'ok') + '">' + x.p + ': ' + (x.left >= 0 ? money(cu, x.left) + ' left' : 'over by ' + money(cu, -x.left)) + '</span>').join('') + '</div>';
}
function drawBud(){
  const c = $('#content'), cu = { cur: BC() }, none = items.filter(i => !i.pay && i.date && i.date.slice(0,7) === ym()).length;
  const rows = k => KINDS[k].names.map(p => {
    const set = +KINDS[k].limits()[p] || 0, off = set ? +KINDS[k].off()[p] || 0 : 0, lim = limitOf(k, p), sp = spentBy(k, p), pct = lim ? Math.min(100, sp / lim * 100) : sp ? 100 : 0, left = lim - sp;
    return '<div><div class="row lim"><b>' + esc(p) + '</b><input class="bin" data-k="' + k + '" data-p="' + esc(p) + '" type="number" min="0" step="any" placeholder="No limit" value="' + (set || '') + '" aria-label="' + esc(KINDS[k].label(p)) + ' monthly budget"><span class="fine">Spent ' + money(cu, sp) + '</span></div>' +
      (off ? '<div class="carry"><span aria-hidden="true">↘</span> ' + money(cu, off) + ' less this month, because last month went over. ' + money(cu, lim) + ' to spend.</div>' : '') +
      (set ? '<div class="btrack"><i style="width:' + pct + '%;' + (sp > lim ? 'background:var(--bad)' : pct >= 80 ? 'background:var(--warn)' : '') + '"></i></div><div class="fine" style="margin-top:4px">' + (left >= 0 ? money(cu, left) + ' left, about ' + money(cu, left / daysLeft()) + ' a day for ' + daysLeft() + ' days' : 'Over by ' + money(cu, -left) + (acct.carry_over ? ', which lowers next month’s budget' : '')) + '</div>' : '') + '</div>';
  }).join('');
  let h = '<div class="row" style="justify-content:space-between;margin-bottom:6px"><h2 style="margin:0">Monthly budgets</h2><button class="btn sm" id="bSug">Suggest budgets</button></div><p class="fine" style="margin-bottom:18px">Limits reset every month and count receipts dated ' + ym() + '. Use either list or both.</p><div class="cols"><div><h2>By payment method</h2>' +
    (none ? '<p class="fine">' + none + ' receipt' + (none > 1 ? 's' : '') + ' without a payment method not counted here.</p>' : '') + '<div class="bars" style="gap:16px">' + rows('pay') + '</div></div><div><h2>By category</h2><div class="bars" style="gap:16px">' + rows('cat') + '</div></div></div>';
  h += '<div class="dots"></div><h2>When you go over</h2><label class="check"><input type="checkbox" id="bCarry"' + (acct.carry_over ? ' checked' : '') + '>Take what I overspend off next month’s budget</label><p class="fine">Next month’s limit is lowered by what you went over, at most 30% of it. More than that is left out. Your year plan does the same over the following months.</p>';
  const W = [['new','Only the 80% and 100% alerts'],['daily','Once a day when I open the app'],['30','Every 30 minutes while open'],['120','Every 2 hours while open']];
  h += '<div class="dots"></div><h2>Reminders</h2><label class="f"><span>How often should I tell you about bills and budgets?</span><select id="bWhen">' + W.map(w => '<option value="' + w[0] + '" ' + (w[0] === bud.when ? 'selected' : '') + '>' + w[1] + '</option>').join('') + '</select></label><div class="row"><button class="btn sm" id="bPerm">Allow device notifications</button><button class="btn ghost sm" id="bTest">Remind me now</button></div><p class="fine">Reminders show while this page is open in a browser tab. A web page can’t notify you once it’s closed. Alerts at 80% and 100% of a budget always appear when you add a receipt.</p>';
  c.innerHTML = h;
  c.querySelectorAll('.bin').forEach(el => el.onchange = () => { const v = Math.round(el.value * 100) / 100, lim = KINDS[el.dataset.k].limits(); if (v > 0) lim[el.dataset.p] = v; else delete lim[el.dataset.p]; saveBud(); drawBud(); checkBudgets() });
  $('#bWhen').onchange = e => { bud.when = e.target.value; saveBud(); startRem(); toast('Reminder schedule saved.') };
  $('#bTest').onclick = () => digest(true);
  $('#bSug').onclick = suggestBudgets;
  $('#bCarry').onchange = async e => {
    try { acct = await api('/api/account', 'PUT', { carry_over: e.target.checked }); await load(); if (user) { draw(); toast(acct.carry_over ? 'Going over a budget now lowers next month’s.' : 'Each month now starts with the full budget.') } }
    catch(err){ if (user) { e.target.checked = !e.target.checked; toast(err.message) } }
  };
  $('#bPerm').onclick = () => {
    try {
      if (!('Notification' in window)) { toast('This browser can’t show device notifications. You’ll still see alerts inside the app.'); return }
      Notification.requestPermission().then(r => toast(r === 'granted' ? 'Device notifications are on.' : 'Not allowed, so alerts will show inside the app.'));
    } catch(e){ toast('Device notifications are blocked here. You’ll still see alerts inside the app.') }
  };
}

async function suggestBudgets(){
  let d; try { d = plan = await api('/api/month') } catch(e){ if (user) toast(e.message); return }
  if (!d.suggested_budgets.length) { toast('Budget Buddy needs receipts from at least one complete month before it can suggest budgets.', 7000); return }
  const n = d.based_on_months.length, total = () => {
    const t = [...document.querySelectorAll('[data-s]')].reduce((a, x) => a + (+x.value || 0), 0);
    $('#sT').textContent = 'Together ' + money({}, t) + ' a month' + (d.income ? ', your income is ' + money({}, d.income) + '.' : '.');
  };
  openForm('Suggested budgets', '<p class="fine">Based on what you spent in the last ' + (n > 1 ? n + ' complete months' : 'complete month') + '. Change any amount, or empty it to leave that category as it is.</p>' +
    d.suggested_budgets.map(s => '<label class="row sug"><span><b>' + esc(s.category) + '</b><span class="fine">About ' + about(s.monthly_average) + ' a month' + (s.current ? ', limit now ' + money({}, s.current) : '') + '</span></span><input data-s="' + esc(s.category) + '" type="number" min="0.01" step="any" value="' + s.suggested + '"></label>').join('') +
    '<p class="fine" id="sT" role="status"></p><div class="row" style="margin:14px 0 0"><button class="btn">Use these budgets</button><button type="button" class="btn ghost" data-x>Cancel</button></div>',
    async () => { document.querySelectorAll('[data-s]').forEach(x => { if (+x.value > 0) bud.cat_limits[x.dataset.s] = Math.round(x.value * 100) / 100 }); saveBud(); await budSave; setTimeout(checkBudgets, 2500); return 'Budgets saved.' });
  document.querySelectorAll('[data-s]').forEach(x => x.oninput = total); total();
}

/* ---------- forms in the modal (goals.js has the goals page) ---------- */
// Opens a form in the modal. save runs on submit and resolves to a message for the user.
function openForm(label, html, save){
  const m = $('#modal'); m.hidden = false;
  m.innerHTML = '<form class="sheet cam" role="dialog" aria-label="' + esc(label) + '"><h2>' + esc(label) + '</h2>' + html + '</form>';
  const close = () => { m.hidden = true; m.innerHTML = ''; draw() };
  m.querySelector('[data-x]').onclick = close; m.onclick = e => { if (e.target === m) close() };
  m.firstChild.onsubmit = async e => {
    e.preventDefault(); const b = m.querySelector('button:not([type])'); b.disabled = true;
    try { const said = await save(); if (user) { close(); toast(said) } } catch(err){ if (user) { b.disabled = false; toast(err.message) } }
  };
  return close;
}
// The month so far in a few lines, as the monthly email has it.
async function showSummary(){
  let d; try { d = await api('/api/summary') } catch(e){ if (user) toast(e.message); return }
  openForm(d.subject, '<ul class="out sum">' + d.lines.map(l => '<li class="good">' + esc(l) + '</li>').join('') + '</ul><div class="row" style="margin:16px 0 0">' + (acct.mail_ready ? '<button class="btn">Email it to me</button>' : '') + '<button type="button" class="btn ghost" data-x>Close</button></div>',
    async () => 'Sent to ' + (await api('/api/summary/email', 'POST')).sent_to + '.');
}
async function sendSummary(b){
  b.disabled = true;
  try { toast('Sent to ' + (await api('/api/summary/email', 'POST')).sent_to + '.') } catch(e){ if (user) toast(e.message) }
  b.disabled = false;
}

/* ---------- account: settings, reminders, the shared household and installing ---------- */
let invite = null, installer = null;
addEventListener('beforeinstallprompt', e => { e.preventDefault(); installer = e; if (user && view === 'acc') draw() });
addEventListener('appinstalled', () => { installer = null });
function drawAcc(){
  const c = $('#content'), me = acct.members.find(m => m.id === acct.id) || {}, shared = sharing();
  const rates = acct.rates || {}, foreign = [...new Set([...Object.keys(CURS), ...items.map(i => i.cur), ...Object.keys(rates)])].filter(x => x && x !== BC()), withRate = foreign.filter(x => rates[x] > 0);
  c.innerHTML = '<h2>' + esc(acct.name) + '</h2><p class="fine">Signed in as ' + esc(acct.email) + (acct.email_verified ? ' <span class="tag ok">Confirmed</span>' : ' <span class="tag rev">Not confirmed</span>') + '</p>' + (acct.mail_ready ? '<div class="row" style="margin:10px 0 0">' + (acct.email_verified ? '' : '<button type="button" class="btn sm" id="mConf">Send the confirmation link</button>') + '<button type="button" class="btn ghost sm" id="mNew">Change email address</button></div>' : '') +
    '<form class="row" id="nForm" style="margin-top:14px"><input id="nIn" class="short" required maxlength="100" autocomplete="name" aria-label="Your name" value="' + esc(acct.name) + '"><button class="btn ghost sm">Change name</button></form>' +
    '<div class="sect"><h2>Currency</h2><p class="fine">Totals, budgets, bills and goals are in your own currency, and so are the ideas and examples on the site. Bills in another currency are added up at the rates below.</p>' +
    '<div class="ideas curs" role="group" aria-label="Your currency" style="margin-top:12px">' + Object.entries(CURS).map(([x, k]) => '<button type="button" class="btn ghost sm" data-cur="' + esc(x) + '" aria-pressed="' + (x === BC()) + '"><b>' + esc(x) + '</b> ' + k.name + '</button>').join('') +
      '<button type="button" class="btn ghost sm" data-cur="" aria-pressed="' + !CURS[BC()] + '">' + (CURS[BC()] ? 'Another one' : '<b>' + esc(BC()) + '</b> Your own') + '</button></div>' +
    '<form class="row" id="uForm" style="margin-top:10px" hidden><input id="uIn" class="rate" required maxlength="8" aria-label="Symbol of your currency" placeholder="Fr" value="' + (CURS[BC()] ? '' : esc(BC())) + '"><button class="btn ghost sm">Use this symbol</button></form>' +
    '<h3 class="gkind" style="margin-top:22px">Exchange rates</h3>' + foreign.map(x => '<label class="row hist"><span>1 ' + esc(x) + (CURS[x] ? ' <span class="fine">' + CURS[x].code + '</span>' : '') + ' =</span><input class="rate" data-rate="' + esc(x) + '" type="number" min="0" step="any" placeholder="Not set" value="' + (rates[x] || '') + '"><span>' + esc(BC()) + '</span></label>').join('') +
    (CURS[BC()] ? '<div class="row" style="margin-top:12px"><button type="button" class="btn sm" id="rNow">Get today’s rates</button><label class="check"><input type="checkbox" id="rAuto"' + (acct.auto_rates ? ' checked' : '') + '>Update them every day</label></div><p class="fine" style="margin-top:6px">' + (acct.rates_on ? 'Last updated on ' + acct.rates_on + ', from' : 'Rates come from') + ' the European Central Bank. Only currency codes are sent to it.</p>'
      : '<p class="fine" style="margin-top:6px">Type the rates in. Today’s rates can be fetched when your own currency is one of those above.</p>') +
    (withRate.length ? '<div class="conv"><b>Quick convert</b><input id="cvA" type="number" min="0" step="any" value="100" aria-label="Amount to convert"><select id="cvC" aria-label="From">' + withRate.map(x => '<option>' + esc(x) + '</option>').join('') + '</select><span class="mono" id="cvR" role="status"></span></div>' : '') + '</div>' +
    '<div class="sect"><h2>Emails</h2>' +
      '<label class="check"><input type="checkbox" id="mOn"' + (acct.email_reminders ? ' checked' : '') + '>Remind me about monthly bills</label><p class="fine mailtip">3 days before a bill is due, and again if it becomes overdue.</p>' +
      '<label class="check"><input type="checkbox" id="mBud"' + (acct.email_budgets ? ' checked' : '') + '>Tell me when a budget reaches 80% or 100%</label><p class="fine mailtip">Once for each, every month, without the page having to be open.</p>' +
      '<label class="check"><input type="checkbox" id="mSum"' + (acct.email_summary ? ' checked' : '') + '>Send me a summary at the start of each month</label><p class="fine mailtip">What went out and came in, where it went, budgets and goals, in ' + esc(BC()) + '.</p>' +
      '<label class="check"><input type="checkbox" id="mWeek"' + (acct.email_weekly ? ' checked' : '') + '>Send me last week in a few lines every Monday</label><p class="fine mailtip">What you spent, budgets to watch, and the bills of the coming week.</p>' +
      '<p class="fine">They go to ' + esc(acct.email) + ' and are checked for every morning.' + (acct.email_verified ? '' : ' <b>Nothing is sent until you confirm this address.</b>') + '</p>' +
      '<div class="row" style="margin-top:12px"><button type="button" class="btn ghost sm" id="sSee">See this month’s summary</button>' + (acct.mail_ready ? '<button type="button" class="btn sm" id="sSend">Email it to me now</button>' : '') + '</div>' +
      (acct.mail_ready ? '' : '<div class="note" style="margin-top:12px"><b>Email isn’t set up on this ' + (acct.mail_help === 'vercel' ? 'site' : 'server') + ' yet</b>, so nothing is sent. ' + (acct.mail_help === 'vercel'
        ? 'To turn it on, the site’s owner adds SMTP_USER (a Gmail address) and SMTP_PASSWORD (an app password for that address) under Settings, Environment Variables of the Vercel project, and redeploys.'
        : 'To turn it on, run python -m scripts.setup_mail in the backend folder and restart the server.') + '</div>') + '</div>' +
    '<div class="sect"><h2>Shared household</h2>' +
    (shared ? '<p class="fine" style="margin-bottom:12px">Everyone here can see, edit and delete each other’s receipts and bills. Budgets are personal, but count everyone’s spending.</p><div class="stack">' + acct.members.map(m => '<div class="bill"><div><b>' + esc(m.name) + (m.id === acct.id ? ' (you)' : '') + '</b><span class="fine">' + esc(m.email) + '</span></div><span class="tag ok">' + (m.owner ? 'Owner' : 'Member') + '</span><div class="acts">' + (me.owner && !m.owner ? '<button class="btn danger sm" data-rm="' + m.id + '">Remove</button>' : '') + '</div></div>').join('') + '</div>'
      : '<p class="fine">Keep one set of receipts and bills with your family. Everyone who joins can see, edit and delete each other’s, including those added before.</p>') +
    '<div class="row" style="margin-top:14px">' + (!shared || me.owner ? '<button class="btn" id="hInv">Create an invite code</button>' : '') + (shared ? '<button class="btn danger" id="hOut">' + (me.owner ? 'End the household' : 'Leave the household') + '</button>' : '') + '</div>' +
    (invite ? '<label class="f"><span>Send this code to the person you want to add. It works for ' + invite.days + ' days.</span><input id="hCode" class="mono" readonly value="' + esc(invite.code) + '"></label>' : '') +
    (shared ? '' : '<form id="hJoin"><label class="f"><span>Have a code from someone else?</span><input id="hIn" required maxlength="100" autocomplete="off" placeholder="Paste it here"></label><button class="btn ghost">Join their household</button></form>') + '</div>' +
    (matchMedia('(display-mode:standalone)').matches ? '' : '<div class="sect"><h2>Install as an app</h2><p class="fine">Put Budget Buddy on your home screen or desktop, in a window of its own. ' + (installer ? '' : 'In Chrome or Edge, choose Install from the browser’s menu. On an iPhone, tap Share, then Add to Home Screen.') + '</p>' + (installer ? '<button class="btn sm" id="pwa" style="margin-top:10px">Install</button>' : '') + '</div>') +
    '<div class="sect"><h2>Change password</h2><form id="wForm"><input type="email" autocomplete="username" value="' + esc(acct.email) + '" hidden><div class="two"><label class="f"><span>Current password</span><input id="wOld" type="password" required autocomplete="current-password"></label><label class="f"><span>New password (6+ characters)</span><input id="wNew" type="password" required minlength="6" maxlength="200" autocomplete="new-password"></label></div><button class="btn ghost sm">Change password</button><p class="fine" style="margin-top:8px">This signs you out on your other devices.</p></form></div>' +
    '<div class="sect"><h2>Recovery code</h2><p class="fine">Forgot your password? This code lets you choose a new one, even without email. Keep it somewhere safe, away from this device.</p><div class="row" style="margin:10px 0 0"><button class="btn ghost sm" id="rcNew">' + (acct.has_recovery ? 'Make a new code' : 'Get a recovery code') + '</button>' + (acct.has_recovery ? '<span class="tag ok">You have one</span>' : '') + '</div></div>' +
    '<div class="sect"><h2>Download everything</h2><p class="fine">One ZIP file with a spreadsheet of your receipts, all photos, and your budgets, bills, goals and income. Keep it as your own backup.</p><a class="btn ghost sm" id="bZip" href="' + API_BASE + '/api/backup" download style="margin-top:10px">Download backup</a></div>' +
    '<div class="sect" id="nudges"></div>' +
    '<div class="sect"><h2>Delete account</h2><p class="fine">Removes your account with all its receipts, photos, bills, budgets and goals. This cannot be undone.' + (me.owner && shared ? ' It also ends the household for everyone.' : '') + '</p><button class="btn danger sm" id="xAcc" style="margin-top:10px">Delete my account</button></div>';
  drawNudges();
  // Each action answers with the new account state; sharing changes which receipts are visible.
  const act = async (path, method, body, done) => {
    // Sharing changes which receipts are visible; a currency or rates change every total.
    try { const d = await api(path, method, body); if (path.startsWith('/api/household') || path === '/api/account/rates' || (body && ['currency', 'rates', 'auto_rates'].some(k => k in body))) await load(); else acct = d; if (user) { draw(); toast(done) } }
    catch(e){ if (user) { draw(); toast(e.message) } }
  };
  const flag = (id, key, on, off) => $(id).onchange = e => act('/api/account', 'PUT', { [key]: e.target.checked }, e.target.checked ? on : off);
  flag('#mOn', 'email_reminders', 'Bill reminders are on.', 'Bill reminders are off.');
  flag('#mBud', 'email_budgets', 'Budget emails are on.', 'Budget emails are off.');
  flag('#mSum', 'email_summary', 'Monthly summaries are on.', 'Monthly summaries are off.');
  flag('#mWeek', 'email_weekly', 'The weekly email starts next Monday.', 'The weekly email is off.');
  bindConfirm(); if ($('#mNew')) $('#mNew').onclick = openNewEmail;
  $('#sSee').onclick = showSummary;
  if ($('#sSend')) $('#sSend').onclick = e => sendSummary(e.target);
  $('#nForm').onsubmit = async e => { e.preventDefault(); await act('/api/account', 'PUT', { name: $('#nIn').value }, 'Name changed.'); $('#who').textContent = acct.name };
  const setCur = cur => {
    if (!cur || cur === BC()) return;
    if (!confirm('Change your currency to ' + cur + '? Exchange rates are cleared' + (acct.auto_rates ? ' and fetched again' : '') + '. The amounts of your budgets, bills and goals stay the same and are not converted.')) return;
    act('/api/account', 'PUT', { currency: cur, rates: {} }, 'Your currency is now ' + cur + '.');
  };
  c.querySelectorAll('[data-cur]').forEach(b => b.onclick = () => { if (b.dataset.cur) setCur(b.dataset.cur); else { $('#uForm').hidden = false; $('#uIn').focus() } });
  $('#uForm').onsubmit = e => { e.preventDefault(); setCur($('#uIn').value.trim()) };
  c.querySelectorAll('[data-rate]').forEach(el => el.onchange = () => {
    const next = { ...rates }; if (+el.value > 0) next[el.dataset.rate] = +el.value; else delete next[el.dataset.rate];
    act('/api/account', 'PUT', { rates: next }, 'Exchange rate saved.');
  });
  if ($('#rNow')) $('#rNow').onclick = e => { e.target.disabled = true; act('/api/account/rates', 'POST', null, 'Today’s rates are in.') };
  if ($('#rAuto')) $('#rAuto').onchange = e => act('/api/account', 'PUT', { auto_rates: e.target.checked }, e.target.checked ? 'The rates are now updated every day.' : 'The rates now stay as they are.');
  const convert = () => { $('#cvR').textContent = '= ' + fmt(BC(), (+$('#cvA').value || 0) * rates[$('#cvC').value]) };
  if ($('#cvA')) { $('#cvA').oninput = $('#cvC').onchange = convert; convert() }
  if ($('#pwa')) $('#pwa').onclick = async () => { const p = installer; installer = null; await p.prompt(); draw() };
  $('#wForm').onsubmit = async e => {
    e.preventDefault(); const f = e.target;
    try { await api('/api/account/password', 'POST', { password: $('#wOld').value, new: $('#wNew').value }); f.reset(); toast('Password changed.') } catch(err){ if (user) toast(err.message) }
  };
  $('#rcNew').onclick = openRecovery;
  $('#xAcc').onclick = () => openForm('Delete your account', '<p class="fine">Everything in this account is removed for good. You may want to download a backup first.</p><label class="f"><span>Your password</span><input id="xP" type="password" required autocomplete="current-password"></label><div class="row" style="margin:14px 0 0"><button class="btn danger">Delete for good</button><button type="button" class="btn ghost" data-x>Cancel</button></div>',
    async () => { await api('/api/account/delete', 'POST', { password: $('#xP').value }); signedOut('Your account was deleted.') });
  if ($('#hInv')) $('#hInv').onclick = async () => {
    try { invite = await api('/api/household/invite', 'POST'); drawAcc(); $('#hCode').select() } catch(e){ if (user) toast(e.message) }
  };
  if ($('#hCode')) $('#hCode').onfocus = e => e.target.select();
  if ($('#hOut')) $('#hOut').onclick = () => {
    if (confirm(me.owner ? 'End the household? Everyone keeps only the receipts and bills they added.' : 'Leave the household? You keep only the receipts and bills you added.')) { invite = null; act('/api/household/leave', 'POST', null, 'You are no longer sharing.') }
  };
  c.querySelectorAll('[data-rm]').forEach(b => b.onclick = () => {
    if (confirm('Remove ' + nameOf(+b.dataset.rm) + '? They take the receipts and bills they added with them.')) { invite = null; act('/api/household/members/' + b.dataset.rm, 'DELETE', null, 'Removed.') }
  });
  if ($('#hJoin')) $('#hJoin').onsubmit = e => {
    e.preventDefault();
    if (confirm('Join this household? Its members will be able to see, edit and delete all your receipts and bills.')) { invite = null; act('/api/household/join', 'POST', { code: $('#hIn').value }, 'You are now sharing receipts and bills.') }
  };
}

/* ---------- export ---------- */
function exportCSV(list){
  // A leading ' stops spreadsheets from running text such as =HYPERLINK(...) as a formula.
  const q = v => '"' + (typeof v === 'string' ? v.replace(/^(?=[=+\-@])/, "'") : String(v ?? '')).replace(/"/g, '""') + '"';
  const csv = ['Date,Vendor,Total,Tax,Currency,Category,Payment,Status,Tags,Note,Items,My share,Warranty until'].concat(list.map(i => [i.date, i.vendor, i.total, i.tax, i.cur, i.cat, i.pay, needsReview(i) ? 'Needs review' : isDup(i) ? 'Possible duplicate' : 'OK', i.tags.join(', '), i.note, i.items.map(x => x.name + (x.qty === 1 ? '' : ' x' + x.qty) + (x.amount == null ? '' : ' ' + x.amount)).join('; '), i.total == null ? '' : Math.round(share(i) * 100) / 100, i.keep].map(q).join(','))).join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' }));
  a.download = 'receipts.csv'; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ---------- import from CSV ---------- */
function parseCSV(text){
  text = text.replace(/^\uFEFF/, '');
  const first = text.split(/\r?\n/, 1)[0], sep = [',', ';', '\t'].sort((a,b) => first.split(b).length - first.split(a).length)[0];
  const rows = [[]]; let cell = '', quoted = false;
  for (let n = 0; n < text.length; n++) {
    const ch = text[n];
    if (quoted) { if (ch !== '"') cell += ch; else if (text[n + 1] === '"') { cell += '"'; n++ } else quoted = false }
    else if (ch === '"' && !cell) quoted = true;
    else if (ch === sep) { rows.at(-1).push(cell); cell = '' }
    else if (ch === '\n') { rows.at(-1).push(cell.replace(/\r$/, '')); cell = ''; rows.push([]) }
    else cell += ch;
  }
  rows.at(-1).push(cell.replace(/\r$/, ''));
  return rows.map(r => r.map(v => v.trim().replace(/^'(?=[=+\-@])/, ''))).filter(r => r.some(Boolean));
}
const COLS = { // our field: headings it is recognised by
  date: ['date', 'bill date', 'transaction date'], vendor: ['vendor', 'shop', 'merchant', 'store', 'payee', 'description', 'name'],
  total: ['total', 'amount', 'price', 'cost', 'debit'], tax: ['tax', 'gst', 'vat'], cur: ['currency'], cat: ['category', 'type'],
  pay: ['payment', 'paid by', 'payment method', 'method'], tags: ['tags', 'tag'], note: ['note', 'notes', 'comment', 'remarks']
};
function readNumber(v){
  const raw = String(v || ''), neg = /^\s*\(.*\)\s*$/.test(raw) || raw.includes('-'); // (50.00) is accounting for -50.00
  let t = raw.replace(/rs\.?/i, '').replace(/[^\d.,]/g, ''); // drops ₹, Rs. and spaces
  if (/,\d{2}$/.test(t) && !/\.\d{1,2}$/.test(t)) t = t.replace(/\./g, '').replace(',', '.'); // 1.234,50
  const n = parseFloat(t.replace(/,/g, ''));
  return isFinite(n) && n < 1e10 ? Math.round((neg ? -n : n) * 100) / 100 : null;
}
function readDate(v, monthFirst){
  let y, m, d, x;
  if ((x = /^(\d{4})[-\/.](\d{1,2})[-\/.](\d{1,2})/.exec(v))) [, y, m, d] = x;
  else if ((x = /^(\d{1,2})[-\/. ](\d{1,2})[-\/. ](\d{4}|\d{2})\b/.exec(v))) { [, d, m, y] = x; if (monthFirst) [d, m] = [m, d] }
  else if ((x = /^(\d{1,2})[- ]([a-z]{3})[a-z]*[-, ]+(\d{4}|\d{2})\b/i.exec(v))) { d = x[1]; m = 'janfebmaraprmayjunjulaugsepoctnovdec'.indexOf(x[2].toLowerCase()) / 3 + 1; y = x[3] }
  else return '';
  const t = new Date(Date.UTC(+y < 100 ? 2000 + +y : +y, m - 1, +d));
  return t.getUTCDate() === +d && t.getUTCMonth() === m - 1 ? t.toISOString().slice(0,10) : '';
}
function readSheet(text){
  const [head = [], ...rows] = parseCSV(text), names = head.map(h => h.toLowerCase()), at = {};
  Object.entries(COLS).forEach(([k, alias]) => { const a = alias.find(x => names.includes(x)); if (a) at[k] = names.indexOf(a) });
  if (at.total == null || (at.vendor == null && at.date == null)) return null;
  const get = (r, k) => at[k] == null ? '' : r[at[k]] || '', dates = rows.map(r => get(r, 'date'));
  // 12/25/2026 can only be month first. Otherwise read 05/04/2026 as 5 April.
  const monthFirst = dates.some(d => { const x = /^\d{1,2}[-\/.](\d{1,2})[-\/.]/.exec(d); return x && +x[1] > 12 });
  const match = (list, v, other) => list.find(x => x && x.toLowerCase() === v.toLowerCase()) || other;
  const all = rows.map(r => {
    const i = { date: readDate(get(r, 'date'), monthFirst), vendor: get(r, 'vendor').slice(0,200), total: readNumber(get(r, 'total')), tax: readNumber(get(r, 'tax')),
      cat: match(CATS, get(r, 'cat'), 'Other'), pay: match(PAYS, get(r, 'pay'), ''), cur: (get(r, 'cur') || BC()).slice(0,8), conf: 1,
      tags: [...new Set(get(r, 'tags').split(',').map(t => t.trim().slice(0,30)).filter(Boolean))].slice(0,10), note: get(r, 'note').slice(0,1000), items: [] };
    i.reviewed = !!(i.date && i.vendor && i.total != null);
    return i;
  });
  const usable = all.filter(i => i.total != null || (i.vendor && i.date)), known = new Set(items.map(key));
  const fresh = usable.filter(i => !(i.vendor && i.date && known.has(key(i))));
  return { usable, fresh, bad: all.length - usable.length };
}
async function openImport(file){
  let d = null;
  if (file.size < 5e6) d = readSheet(await file.text());
  if (!d || !d.usable.length) { toast(file.size < 5e6 ? 'No receipts found in that file. The first row needs headings such as Date, Vendor and Total.' : 'That file is too large.', 8000); return }
  const m = $('#modal'), dup = d.usable.length - d.fresh.length; m.hidden = false;
  const list = () => $('#iDup') && $('#iDup').checked ? d.usable : d.fresh;
  m.innerHTML = '<div class="sheet cam" style="max-width:720px" role="dialog" aria-label="Import receipts"><h2>Import from ' + esc(file.name) + '</h2><p class="fine">Check that the columns look right. Rows missing a date, vendor or total will be marked Needs review.' + (d.bad ? ' ' + d.bad + ' row' + (d.bad > 1 ? 's' : '') + ' without an amount will be left out.' : '') + '</p>' +
    '<div class="scroll" style="margin:12px 0"><table style="min-width:520px"><thead><tr><th>Date</th><th>Vendor</th><th class="num">Total</th><th>Category</th><th>Paid by</th></tr></thead><tbody>' + d.usable.slice(0,6).map(i => '<tr style="cursor:auto"><td class="when">' + (i.date || '—') + '</td><td>' + esc(i.vendor || 'Unnamed') + '</td><td class="num">' + money(i, i.total) + '</td><td>' + esc(i.cat) + '</td><td>' + esc(i.pay || '—') + '</td></tr>').join('') + '</tbody></table></div>' +
    (d.usable.length > 6 ? '<p class="fine">and ' + (d.usable.length - 6) + ' more</p>' : '') +
    (dup ? '<label class="check" style="margin-top:10px"><input type="checkbox" id="iDup">Also import ' + dup + ' already in your receipts</label>' : '') +
    '<div class="row" style="margin:16px 0 0"><button class="btn" id="iGo"></button><button class="btn ghost" id="iNo">Cancel</button></div></div>';
  const label = () => { const n = list().length; $('#iGo').textContent = 'Import ' + n + ' receipt' + (n === 1 ? '' : 's'); $('#iGo').disabled = !n };
  const close = () => { m.hidden = true; m.innerHTML = '' };
  label(); m.onclick = null; $('#iNo').onclick = close; if (dup) $('#iDup').onchange = label;
  $('#iGo').onclick = async () => {
    const l = list(); $('#iGo').disabled = true;
    if (l.length > 2000) { toast('Import up to 2,000 receipts at a time. Split the file and try again.'); return }
    try {
      // The newest id is listed first, so send the oldest date first.
      const { added } = await api('/api/receipts/import', 'POST', { receipts: [...l].sort((a,b) => a.date.localeCompare(b.date)).map(toApi) });
      await load(); if (!user) return;
      close(); flt = { ...NO_FILTER }; go('list'); toast('Imported ' + added + ' receipt' + (added === 1 ? '' : 's') + '.');
    } catch(e){ if (user && $('#iGo')) { $('#iGo').disabled = false; toast('Nothing was imported. ' + e.message) } }
  };
}

/* ---------- the landing page around the sign-in form ---------- */
document.querySelectorAll('[data-go]').forEach(b => b.onclick = () => {
  resetToken = ''; setMode(b.dataset.go);
  $('.slip').scrollIntoView({ behavior: calm.matches ? 'auto' : 'smooth', block: 'center' });
  setTimeout(() => $(b.dataset.go === 'up' ? '#aName' : '#aEmail').focus({ preventScroll: true }), calm.matches ? 0 : 500);
});
// Sections slide in as they come into view; cards in a grid one after another.
document.querySelectorAll('.fgrid .rv, .steps .rv, .faq .rv').forEach(el => el.style.setProperty('--i', [...el.parentNode.children].indexOf(el) % 4));
if ('IntersectionObserver' in window) {
  const seen = new IntersectionObserver(l => l.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); seen.unobserve(e.target) } }), { rootMargin: '0px 0px -6% 0px' });
  document.querySelectorAll('.rv').forEach(el => seen.observe(el));
} else document.querySelectorAll('.rv').forEach(el => el.classList.add('in'));

/* ---------- the visitor's currency: the landing page's example and the sign-up form ---------- */
const LAND = { '₹': [800000, 60000], '$': [30000, 5000], '€': [25000, 3500], '£': [22000, 3000], '¥': [3000000, 350000], 'A$': [40000, 6500], 'C$': [38000, 5500], 'S$': [150000, 6000] }; // a car and a salary
let landCur = guessCur();
$('#aCur').innerHTML = Object.entries(CURS).map(([x, k]) => '<option value="' + x + '">' + x + ' ' + k.name + '</option>').join('');
function drawLanding(){
  const [car, pay] = LAND[landCur], down = car * .2, each = pay * .25, f = v => fmt(landCur, v, 0);
  $('#lBuyH').textContent = 'A ' + f(car) + ' car on a ' + f(pay) + ' salary';
  $('#lBuyP').textContent = 'Save a 20% down payment of ' + f(down) + ' by putting aside ' + f(each) + ' a month, and you can book it in ' + Math.ceil(down / each) + ' months.';
  $('#lCur').innerHTML = Object.keys(LAND).map(x => '<button type="button" class="btn ghost sm" data-lc="' + x + '" aria-pressed="' + (x === landCur) + '" aria-label="Show in ' + CURS[x].name + 's">' + x + '</button>').join('');
  $('#lCur').querySelectorAll('[data-lc]').forEach(b => b.onclick = () => { landCur = b.dataset.lc; drawLanding(); $('#lCur [aria-pressed=true]').focus() });
  $('#aCur').value = landCur;
}
$('#aCur').onchange = e => { landCur = e.target.value; drawLanding() };
drawLanding();

/* ---------- background: colour that leans towards the pointer, coins and blank receipts floating up ---------- */
(() => {
  const bg = $('#bg'), sky = $('#sky'), g = sky.getContext('2d');
  let W = 0, H = 0, coins = [], ink = {}, px = 0, py = 0, sx = 0, sy = 0, last = 0, frame = 0, queued = false;
  const read = () => { const s = getComputedStyle(root), v = n => s.getPropertyValue(n).trim(); ink = { coin: v('--glow'), mark: v('--onglow'), alpha: root.dataset.theme === 'dark' ? .2 : .34 } };
  // z is the depth: near coins are bigger, faster, clearer and move more with the pointer.
  const coin = anywhere => { const z = .3 + Math.random() * .7; return { x: Math.random() * W, y: anywhere ? Math.random() * H : H + 30, z, r: 6 + z * 13, v: 5 + z * 18, turn: Math.random() * 6.3, tv: .3 + Math.random() * 1.1, sway: Math.random() * 6.3 } };
  function size(){
    const r = Math.min(devicePixelRatio || 1, 2); W = innerWidth; H = innerHeight;
    sky.width = W * r; sky.height = H * r; sky.style.width = W + 'px'; sky.style.height = H + 'px'; g.setTransform(r, 0, 0, r, 0, 0);
    const n = Math.max(8, Math.min(30, Math.round(W * H / 50000)));
    while (coins.length < n) coins.push(coin(true)); coins.length = n;
  }
  function paint(dt){
    g.clearRect(0, 0, W, H); sx += (px - sx) * .04; sy += (py - sy) * .04;
    const mark = BC().length > 2 ? '¤' : BC(), drift = scrollY * .15;
    for (const c of coins) {
      c.y -= c.v * dt; c.turn += c.tv * dt; c.sway += dt * .5;
      const x = c.x + Math.sin(c.sway) * 14 * c.z + sx * 36 * c.z;
      let y = c.y - drift * c.z + sy * 36 * c.z;
      if (y < -30) { Object.assign(c, coin(false)); c.y += drift * c.z; y = H + 30 }
      if (y > H + 60) c.y -= H + 90;
      const face = Math.cos(c.turn); // the coin spins, so it is seen from the side now and then
      g.save(); g.translate(x, y); g.scale(Math.max(.14, Math.abs(face)), 1); g.globalAlpha = ink.alpha * (.45 + c.z * .55);
      g.fillStyle = ink.coin; g.beginPath(); g.arc(0, 0, c.r, 0, 6.3); g.fill();
      g.strokeStyle = ink.mark; g.globalAlpha *= .45; g.lineWidth = Math.max(1, c.r * .12); g.beginPath(); g.arc(0, 0, c.r * .74, 0, 6.3); g.stroke();
      if (Math.abs(face) > .5 && face > 0) { g.fillStyle = ink.mark; g.font = '800 ' + Math.round(c.r * 1.05) + 'px system-ui,sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(mark, 0, c.r * .08) }
      g.restore();
    }
  }
  function tick(t){ const dt = Math.min(.05, last ? (t - last) / 1000 : 0); last = t; paint(dt); frame = requestAnimationFrame(tick) }
  // Runs only while the page can be seen, and stands still for people who turned motion off.
  function run(){ cancelAnimationFrame(frame); last = 0; if (calm.matches) paint(0); else if (!document.hidden) frame = requestAnimationFrame(tick) }
  addEventListener('pointermove', e => {
    px = e.clientX / W * 2 - 1; py = e.clientY / H * 2 - 1;
    if (!queued && !calm.matches) { queued = true; requestAnimationFrame(() => { queued = false; bg.style.setProperty('--mx', px.toFixed(3)); bg.style.setProperty('--my', py.toFixed(3)) }) }
  }, { passive: true });
  addEventListener('resize', () => { size(); if (calm.matches) paint(0) });
  addEventListener('scroll', () => { if (calm.matches) paint(0) }, { passive: true });
  document.addEventListener('visibilitychange', run);
  calm.addEventListener('change', run);
  new MutationObserver(() => { read(); if (calm.matches) paint(0) }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
  read(); size(); run();
})();

for (let n = 0; n < 9; n++) {
  const b = document.createElement('b'), rnd = (a, z) => a + Math.random() * (z - a), t = rnd(28, 60);
  // A negative delay starts each slip part-way up, so the screen is never empty.
  Object.entries({ l: n * 11 + rnd(-2, 2) + '%', w: rnd(44, 120) + 'px', a: rnd(-24, 24) + 'deg', t: t + 's', d: -rnd(0, t) + 's' }).forEach(([k, v]) => b.style.setProperty('--' + k, v));
  $('#bg').append(b);
}

// Not signed in, or following a reset link: the form is already showing.
addEventListener('DOMContentLoaded', () => { // once chat.js is there too
  if (!resetToken) api('/api/me').then(start).catch(e => { if (!user) confirmEmail(); if (e.unreachable) say(navigator.onLine ? e.message : 'You are offline. Connect to see your receipts.') });
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
