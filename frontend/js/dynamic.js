// Buttons that show what is happening, the button that changes with the page, the search box (Ctrl+K),
// no-spend days, and confirming the email address.

/* ---------- icons ---------- */
const ICONS = {
  plus: 'M12 5v14M5 12h14', camera: 'M4 8h3l2-3h6l2 3h3v11H4zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7', upload: 'M12 16V4M7 9l5-5 5 5M4 20h16',
  pen: 'M4 20l1-4L16 5l3 3L8 19zM14 7l3 3', sheet: 'M5 3h14v18H5zM5 9h14M5 15h14M12 9v12', search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13M15.5 15.5L21 21',
  coin: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v10M9 9.5h4.5a1.8 1.8 0 0 1 0 3.6H9.5', lock: 'M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3', down: 'M12 4v11M7 11l5 5 5-5M4 20h16',
  chat: 'M4 5h16v11H10l-5 4v-4H4z', check: 'M5 12l5 5 9-10', bill: 'M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6', star: 'M12 4l2.4 5 5.6.8-4 3.9.9 5.5-4.9-2.6-4.9 2.6.9-5.5-4-3.9 5.6-.8z', print: 'M7 9V4h10v5M5 9h14v8H5zM8 14h8v6H8z'
};
const ic = n => '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="' + ICONS[n] + '"/></svg>';
document.querySelectorAll('[data-ic]').forEach(b => b.insertAdjacentHTML('afterbegin', ic(b.dataset.ic)));

/* ---------- buttons that answer ---------- */
// The button pressed last. api() calls working() for every change it sends, and if that comes straight
// after a press, the button spins until the answer is there, then shows a tick, or shakes when it failed.
let pressed = null;
document.addEventListener('click', e => { const b = e.target.closest && e.target.closest('.btn'); pressed = b && { b, at: performance.now() } }, true);
document.addEventListener('submit', e => { if (e.submitter && e.submitter.matches('.btn')) pressed = { b: e.submitter, at: performance.now() } }, true);
function working(){
  const p = pressed; if (!p || performance.now() - p.at > 400 || p.b.classList.contains('busy')) return () => {};
  const b = p.b; pressed = null; b.classList.remove('done', 'failed'); b.classList.add('busy'); b.setAttribute('aria-busy', 'true');
  return ok => { b.classList.remove('busy'); b.removeAttribute('aria-busy'); b.classList.add(ok ? 'done' : 'failed'); setTimeout(() => b.classList.remove('done', 'failed'), 1100) };
}
// A soft light under the pointer.
document.addEventListener('pointermove', e => {
  const b = e.target.closest && e.target.closest('.btn'); if (!b || calm.matches || e.pointerType === 'touch') return;
  const r = b.getBoundingClientRect(); b.style.setProperty('--bx', e.clientX - r.left + 'px'); b.style.setProperty('--by', e.clientY - r.top + 'px');
}, { passive: true });

/* ---------- the button that changes with the page ---------- */
// What is most useful here and now, as [icon, label, action].
function nextStep(){
  const late = urgent().sort((a,b) => billState(a).days - billState(b).days)[0], rev = items.filter(needsReview).length;
  const pay = late && ['bill', 'Pay ' + late.name, () => payForm(late)], spend = ['plus', 'Add spend', () => openSpend()];
  if (view === 'home' && !pay && coins && !coins.collected) return ['coin', 'Collect ' + coins.today + ' coins', collectCoins];
  return {
    home: () => pay || (rev ? ['check', 'Check ' + rev + ' receipt' + (rev > 1 ? 's' : ''), () => { flt = { ...NO_FILTER, st: 'rev' }; go('list') }] : spend),
    list: () => ['camera', 'Scan a bill', () => openCam(addFiles)],
    bills: () => pay || ['plus', 'Add a bill', () => openBill({ name: '', amount: null, category: 'Other', payment: '', due_day: 1 })],
    sum: () => items.some(i => i.date) ? ['print', 'Download PDF', () => $('#bPdf').click()] : spend,
    bud: () => ['star', 'Suggest budgets', suggestBudgets],
    year: () => year && !year.answers ? ['star', 'Take the quiz', () => openQuiz()] : spend,
    goals: () => ['star', 'Add a goal', () => openGoal({ name: '', target: null, due: '' })]
  }[view]?.();
}
function drawQuick(){
  const b = $('#quick'), s = user && nextStep(); b.hidden = !s; if (!s) return;
  b.onclick = s[2]; if (b.dataset.label === s[1]) return;
  b.dataset.label = b.title = s[1]; b.innerHTML = ic(s[0]) + '<span>' + esc(s[1]) + '</span>';
  b.classList.remove('swap'); void b.offsetWidth; b.classList.add('swap');
}

/* ---------- search: pages, actions, receipts, and a spend in one line ---------- */
const GUESS = { // words that give away the category
  Food: /\b(tea|chai|coffee|lunch|dinner|breakfast|snacks?|grocer\w*|milk|vegetables|fruits?|restaurant|pizza|swiggy|zomato|food)\b/i,
  Travel: /\b(auto|cab|taxi|uber|ola|bus|train|metro|petrol|diesel|fuel|flight|parking|toll)\b/i,
  Health: /\b(medicines?|doctor|pharmacy|hospital|gym|dentist)\b/i, Shopping: /\b(clothes|shirt|shoes|amazon|flipkart|gift)\b/i,
  Electricity: /\b(electricity|power)\b/i, 'Internet & phone': /\b(recharge|wifi|internet|phone|mobile)\b/i, Rent: /\brent\b/i
};
// "chai 20 upi yesterday" as a spend, or null when there is no amount and name in it.
function readSpend(text){
  const found = /(?:^|\s)(?:₹|rs\.?\s?|[$€£¥])?(\d[\d,]*(?:\.\d{1,2})?)(?=\s|$)/i.exec(text), total = found && +found[1].replace(/,/g, '');
  if (!(total > 0) || total >= 1e10) return null;
  let rest = text.slice(0, found.index) + ' ' + text.slice(found.index + found[0].length), pay = '', date = today();
  rest = rest.replace(/\b(cash|card|upi|wallet)\b/i, m => { pay = PAYS.find(p => p.toLowerCase() === m.toLowerCase()); return ' ' });
  rest = rest.replace(/\b(today|yesterday)\b/i, m => { if (/y$/i.test(m) && /^yes/i.test(m)) { const d = new Date(); d.setDate(d.getDate() - 1); date = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-') } return ' ' });
  const vendor = rest.replace(/^\s*(add|spent|paid)\b/i, '').replace(/\b(on|for|by|with|at)\s*$/i, '').replace(/^\s*(on|for|at)\b/i, '').replace(/\s+/g, ' ').trim().slice(0, 200);
  if (!/\p{L}/u.test(vendor)) return null;
  return { total, vendor: vendor[0].toUpperCase() + vendor.slice(1), pay, date, cat: (Object.entries(GUESS).find(([, r]) => r.test(vendor)) || ['Other'])[0] };
}
function finds(q){
  const has = t => q.toLowerCase().split(/\s+/).every(w => t.toLowerCase().includes(w)), s = readSpend(q);
  const page = (v, name, words = '') => ['', name, 'Page', () => go(v), words], act = (icon, name, run, words = '') => [icon, name, 'Action', run, words];
  const all = [
    act('plus', 'Add spend', () => openSpend(), 'expense'), act('camera', 'Scan with camera', () => openCam(addFiles), 'photo receipt bill'), act('upload', 'Upload bills', () => $('#bUp').click(), 'pdf photo'),
    act('bill', 'Add a monthly bill', () => openBill({ name: '', amount: null, category: 'Other', payment: '', due_day: 1 }), 'rent'), act('star', 'Add a goal', () => openGoal({ name: '', target: null, due: '' }), 'save dream'),
    act('plus', 'Add income', () => openIncome({ name: '', amount: null, month: null }), 'salary'), act('chat', 'Ask Buddy', () => openChat(true), 'chat help'), act('star', 'Light or dark mode', () => $('#theme').click(), 'theme'),
    page('home', 'Home', 'month'), page('list', 'Receipts'), page('bills', 'Bills'), page('sum', 'Summary', 'report calendar'), page('bud', 'Budgets', 'limit'), page('year', 'Year', 'plan quiz'), page('goals', 'Goals', 'dreams'), page('acc', 'Account', 'settings email password currency household backup'), page('trash', 'Trash', 'deleted restore')
  ].filter(x => has(x[1] + ' ' + x[4]));
  const recs = q ? items.filter(i => has([i.vendor, i.cat, i.date, i.total, i.note, ...i.tags].join(' '))).slice(0, 6).map(i => ['bill', (i.vendor || 'Unnamed') + ', ' + money(i, i.total), i.date || 'No date', () => openItem(i)]) : [];
  return [...(s ? [['plus', 'Add ' + money({}, s.total) + ' for ' + s.vendor, [s.cat, s.pay, s.date === today() ? '' : 'yesterday'].filter(Boolean).join(', '), () => openSpend(s)]] : []), ...all.slice(0, q ? 5 : 20), ...recs];
}
function openFind(){
  if (!user || !$('#modal').hidden) return;
  const m = $('#modal'), was = document.activeElement; let list = [], at = 0;
  m.hidden = false; m.classList.add('top');
  m.innerHTML = '<div class="sheet cam find" role="dialog" aria-label="Search"><input id="fQ" role="combobox" aria-expanded="true" aria-controls="fL" aria-autocomplete="list" autocomplete="off" maxlength="200" placeholder="Find anything, or type “chai 20 upi”" aria-label="Find a page, action or receipt, or type a spend"><div id="fL" role="listbox" aria-label="Results"></div></div>';
  const close = () => { m.hidden = true; m.innerHTML = ''; if (was && was.isConnected) was.focus() };
  const run = n => { const x = list[n]; if (x) { close(); x[3]() } };
  const mark = () => { m.querySelectorAll('[role=option]').forEach((o, n) => { o.setAttribute('aria-selected', n === at); if (n === at) o.scrollIntoView({ block: 'nearest' }) }); $('#fQ').setAttribute('aria-activedescendant', list.length ? 'f' + at : '') };
  const show = () => {
    list = finds($('#fQ').value.trim()); at = 0;
    $('#fL').innerHTML = list.map((x, n) => '<div role="option" id="f' + n + '">' + ic(x[0] || 'search') + '<b>' + esc(x[1]) + '</b><span class="fine">' + esc(x[2]) + '</span></div>').join('') || '<p class="fine" role="status">Nothing found. A spend needs a name and an amount, such as “bus 40”.</p>';
    m.querySelectorAll('[role=option]').forEach((o, n) => { o.onclick = () => run(n); o.onpointermove = () => { if (at !== n) { at = n; mark() } } }); mark();
  };
  $('#fQ').oninput = show; m.onclick = e => { if (e.target === m) close() };
  $('#fQ').onkeydown = e => {
    if (e.isComposing) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (list.length) { at = (at + (e.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length; mark() } }
    else if (e.key === 'Enter') { e.preventDefault(); run(at) }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
    else if (e.key === 'Tab') e.preventDefault(); // the box is all there is; Escape leaves it
  };
  show(); $('#fQ').focus();
}
$('#find').onclick = $('#find2').onclick = openFind; // the second one is for phones
document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k' && user) { e.preventDefault(); openFind() } });

/* ---------- no-spend days ---------- */
function quietStrip(d){
  const day = n => n + ' day' + (n === 1 ? '' : 's'), names = { free: 'nothing spent', spent: 'spent', today: 'nothing spent so far', unknown: 'before your first receipt' };
  const got = d.badges.filter(b => b.earned).length, met = d.target && d.this_month >= d.target;
  return '<div class="sect"><div class="row" style="justify-content:space-between;margin-bottom:6px"><h2 style="margin:0">No-spend days</h2><button class="btn ghost sm" id="zSet">' + (d.target ? 'Change target' : 'Set a target') + '</button></div>' +
    '<p style="margin:0">' + (d.streak ? '<b>' + day(d.streak) + ' in a row</b> without spending' + (d.streak >= d.best ? ', your best yet.' : '. Your best is ' + day(d.best) + '.') : d.spent_today ? 'You spent something today, so a new run can start tomorrow.' : 'Get through today without spending to start a run.' ) + '</p>' +
    '<div class="quiet" role="img" aria-label="Last 4 weeks: ' + d.days.filter(x => x.kind === 'free').length + ' days without spending, ' + d.days.filter(x => x.kind === 'spent').length + ' with">' + d.days.map(x => '<i class="' + x.kind + '" title="' + dayName(x.date) + ': ' + names[x.kind] + '"></i>').join('') + '</div>' +
    (d.target ? '<div class="btrack"><i style="width:' + Math.min(100, d.this_month / d.target * 100) + '%' + (met ? ';background:var(--ok)' : '') + '"></i></div>' : '') +
    '<p class="fine" style="margin-top:6px">' + (d.target ? day(d.this_month) + ' this month, ' + (met ? 'so you reached your target of ' + d.target + '!' : 'and your target is ' + d.target + '.') : day(d.this_month) + ' this month so far.') + ' Counts your own receipts. Monthly bills don’t end a run.</p>' +
    '<details class="badges"><summary>Badges: ' + got + ' of ' + d.badges.length + '</summary><div class="ideas">' + d.badges.map(b => '<span class="badge' + (b.earned ? ' got' : '') + '">' + ic(b.earned ? 'check' : 'star') + '<span><b>' + esc(b.name) + '</b><span class="fine">' + esc(b.how) + (b.earned ? ' (earned)' : '') + '</span></span></span>').join('') + '</div></details></div>';
}
function bindQuiet(d){
  $('#zSet').onclick = () => openForm('No-spend days', '<label class="f"><span>How many days without spending do you aim for each month?</span><input id="zD" type="number" min="1" max="31" step="1" placeholder="8" value="' + (d.target || '') + '"></label><p class="fine">Leave it empty for no target.</p><div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button></div>',
    async () => { await api('/api/streaks/target', 'PUT', { days: +$('#zD').value || null }); await reloadHome(); return 'Saved.' });
}

/* ---------- confirming and changing the email address ---------- */
const confirmStrip = () => !acct.mail_ready && !acct.has_recovery ? '<div class="note row" style="margin-bottom:16px"><span>Get a recovery code, so you can choose a new password if you forget yours.</span><button class="btn ghost sm" id="rcGo">Get the code</button></div>' : acct.mail_ready && !acct.email_verified ? '<div class="note row" style="margin-bottom:16px"><span>Open the link we sent to <b>' + esc(acct.email) + '</b> to get reminders and summaries by email.</span><button class="btn ghost sm" id="mConf">Send it again</button></div>' : '';
function bindConfirm(){
  if ($('#rcGo')) $('#rcGo').onclick = openRecovery;
  const b = $('#mConf'); if (!b) return;
  b.onclick = async () => { b.disabled = true; try { toast('A link is on its way to ' + (await api('/api/account/confirm', 'POST')).sent_to + '.') } catch(e){ if (user) toast(e.message) } b.disabled = false };
}
function openNewEmail(){
  openForm('Change email address', '<label class="f"><span>New email address</span><input id="nE" type="email" required maxlength="255" autocomplete="email"></label><label class="f"><span>Your password</span><input id="nP" type="password" required autocomplete="current-password"></label><p class="fine">You get a link at the new address. Until you open it, everything stays with ' + esc(acct.email) + '.</p><div class="row" style="margin:14px 0 0"><button class="btn">Send the link</button><button type="button" class="btn ghost" data-x>Cancel</button></div>',
    async () => 'Open the link we sent to ' + (await api('/api/account/email', 'POST', { email: $('#nE').value, password: $('#nP').value })).sent_to + ' in this browser.');
}

/* ---------- PDF reports (report.py) ---------- */
const pdfLink = (kind, v, label, cls, id) => '<a class="btn ' + (cls || '') + '"' + (id ? ' id="' + id + '"' : '') + ' href="' + API_BASE + '/api/report/' + kind + '?' + kind + '=' + v + '" download title="A detailed report as a PDF file">' + ic('down') + esc(label) + '</a>';
// In the first week of a month, last month's report is offered on the home page, and in January last year's too.
const reportKey = () => 'rs:report:' + user.email;
function reportStrip(){
  const d = new Date(), last = new Date(d.getFullYear(), d.getMonth() - 1, 1), m = last.getFullYear() + '-' + String(last.getMonth() + 1).padStart(2, '0');
  try { if (localStorage.getItem(reportKey()) === m) return '' } catch(e){}
  if (d.getDate() > 7 || !monthsOf().includes(m)) return '';
  return '<div class="bill" style="margin-bottom:16px"><div><b>Your ' + esc(monthName(m, { month: 'long' })) + ' report is ready</b><span class="fine">Every receipt, category and budget of the month' + (d.getMonth() ? '.' : ', and the whole of ' + last.getFullYear() + ' month by month.') + '</span></div><span></span><div class="acts">' + pdfLink('month', m, 'Month PDF', 'sm') + (d.getMonth() ? '' : pdfLink('year', last.getFullYear(), 'Year PDF', 'sm')) + '<button class="btn ghost sm" id="rpHide" data-m="' + m + '">Hide</button></div></div>';
}
function bindReport(){ const b = $('#rpHide'); if (b) b.onclick = () => { try { localStorage.setItem(reportKey(), b.dataset.m) } catch(e){} showHome() } }

/* ---------- the daily coin (coins.py) ---------- */
const LOOK_NAMES = { forest: 'Forest', ocean: 'Ocean', berry: 'Berry', sunset: 'Sunset' };
function wear(){ if (coins && coins.look) root.dataset.look = coins.look; else delete root.dataset.look }
function coinStrip(){
  if (!coins) return '';
  const c = coins, n = k => k + ' day' + (k === 1 ? '' : 's');
  return '<div class="purse"><div class="row" style="justify-content:space-between;margin-bottom:10px"><b class="have">' + ic('coin') + c.coins + ' coin' + (c.coins === 1 ? '' : 's') + '</b><span class="fine">' + (c.collected ? n(c.run) + ' in a row. Come back tomorrow for more.' : c.run ? n(c.run) + ' in a row so far. Collect today’s to keep going.' : 'Open Budget Buddy every day and get more each time.') + '</span></div>' +
    '<ol class="week" aria-label="Coins for seven days in a row">' + c.week.map((v, i) => { const got = i < c.step || (i === c.step && c.collected); return '<li class="' + (got ? 'got' : i === c.step ? 'now' : '') + '"><small>Day ' + (i + 1) + '</small><b>' + (got ? ic('check') : v) + '</b>' + (got ? '<span class="sr">collected</span>' : '') + '</li>' }).join('') + '</ol>' +
    '<div class="row" style="margin:12px 0 0">' + (c.collected ? '' : '<button class="btn sm" id="coGet">' + ic('coin') + 'Collect ' + c.today + ' coins</button>') + '<button class="btn ghost sm" id="coUse">Use coins</button></div></div>';
}
function bindCoins(){ if ($('#coGet')) $('#coGet').onclick = collectCoins; if ($('#coUse')) $('#coUse').onclick = openLooks }
async function collectCoins(){
  const b = $('#coGet'), at = b && b.getBoundingClientRect();
  try {
    const d = await api('/api/coins', 'POST'); if (!user) return; coins = d;
    if (at && at.top > 0 && at.top < innerHeight) confetti(at.left + at.width / 2, at.top); else confetti();
    toast('+' + d.got + ' coins! ' + (d.run > 1 ? d.run + ' days in a row.' : 'Come back tomorrow for more.'));
  } catch(e){ if (!user) return; toast(e.message); try { coins = await api('/api/coins') } catch(x){} } // collected on another device
  if (user && $('#modal').hidden) draw();
}
function openLooks(){
  openForm('Use your coins', '<p class="fine">You have ' + coins.coins + ' coins. They buy new colours for your buttons and charts. Coins have no money value.</p><div class="stack" style="margin-top:12px">' +
    [{ name: '', price: 0, owned: true }, ...coins.looks].map(l => { const on = coins.look === l.name, short = !l.owned && coins.coins < l.price; return '<div class="bill"><div class="lk"><i' + (l.name ? ' data-look="' + l.name + '"' : ' data-look="usual"') + '></i><b>' + (LOOK_NAMES[l.name] || 'Classic') + '</b></div><span class="fine">' + (l.owned ? '' : l.price + ' coins') + '</span><div class="acts">' + (on ? '<span class="tag ok">In use</span>' : '<button type="button" class="btn sm' + (l.owned ? ' ghost' : '') + '" data-pick="' + l.name + '"' + (short ? ' disabled title="Not enough coins yet"' : '') + '>' + (short ? ic('lock') : '') + (l.owned ? 'Use' : 'Buy') + '</button>') + '</div></div>' }).join('') +
    '</div><div class="row" style="margin:14px 0 0"><button type="button" class="btn ghost" data-x>Close</button></div>', async () => '');
  document.querySelectorAll('[data-pick]').forEach(b => b.onclick = async () => {
    try { coins = await api('/api/coins/look', 'PUT', { look: b.dataset.pick }); if (!user) return; wear(); openLooks() } catch(e){ if (user) toast(e.message) }
  });
}

/* ---------- a recovery code, for a forgotten password without email ---------- */
function openRecovery(){
  openForm('Recovery code', '<p class="fine">' + (acct.has_recovery ? 'The code you have now stops working.' : 'With this code you can choose a new password if you forget yours.') + '</p><label class="f"><span>Your password</span><input id="rcP" type="password" required autocomplete="current-password"></label><div class="row" style="margin:14px 0 0"><button class="btn">Show the code</button><button type="button" class="btn ghost" data-x>Cancel</button></div>', async () => {
    const { code } = await api('/api/account/recovery', 'POST', { password: $('#rcP').value }); acct.has_recovery = true;
    setTimeout(() => { if (user) showCode(code) }); return 'Your new code is ready.';
  });
}
function showCode(code){
  openForm('Your recovery code', '<p>Write it down or keep it in a password manager. It is shown only now, and works once.</p><input id="rcC" class="mono" readonly aria-label="Recovery code" value="' + esc(code) + '"><div class="row" style="margin:14px 0 0"><button type="button" class="btn" id="rcY">Copy</button><button type="button" class="btn ghost" data-x>I have saved it</button></div>', async () => '');
  $('#modal').onclick = null; // a stray click must not lose it
  $('#rcC').onfocus = e => e.target.select();
  $('#rcY').onclick = async () => { try { await navigator.clipboard.writeText(code); toast('Copied.') } catch(e){ $('#rcC').select(); toast('Press Ctrl+C to copy it.') } };
}
