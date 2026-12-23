// Adding a spend by hand in a few seconds, the investment share, and the 12-hour spending reminders.

/* ---------- quick add ---------- */
function openSpend(pre = {}){
  openForm('Add spend',
    '<div class="two"><label class="f"><span>Amount (' + esc(BC()) + ')</span><input id="qA" type="number" inputmode="decimal" min="0.01" step="0.01" required value="' + (pre.total ?? '') + '"></label><label class="f"><span>Date</span><input id="qD" type="date" required value="' + (pre.date || today()) + '"></label></div>' +
    '<label class="f"><span>What was it for?</span><input id="qV" required maxlength="200" placeholder="Tea, auto fare, groceries" value="' + esc(pre.vendor || '') + '"></label>' +
    '<div class="two"><label class="f"><span>Category</span><select id="qC">' + opts(CATS.map(x => [x, x]), pre.cat || 'Food') + '</select></label><label class="f"><span>Paid by</span><select id="qP">' + opts(PAYS.map(x => [x, x || 'Not set']), pre.pay || 'UPI') + '</select></label></div>' +
    '<div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button></div>',
    async () => {
      items.unshift(await create({ img: '', date: $('#qD').value, vendor: $('#qV').value.trim(), total: +$('#qA').value, tax: null, cat: $('#qC').value, pay: $('#qP').value, cur: BC(), conf: 1, reviewed: true }));
      plan = await api('/api/month'); setTimeout(checkBudgets, 2500);
      return 'Spend saved.';
    });
  $(pre.total ? '#modal .btn' : '#qA').focus();
}
$('#bSpend').onclick = () => openSpend();
// A tapped notification opens the form: in a new window by its address, in an open one by a message.
function spendFromLink(){
  if (new URLSearchParams(location.search).get('add') !== 'spend') return false;
  history.replaceState(null, '', location.pathname); openSpend(); return true;
}
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', e => { if (e.data === 'add-spend' && user && $('#modal').hidden) openSpend() });

/* ---------- investing ---------- */
function investStrip(d){
  const v = d.investing;
  let line;
  if (!v.percent) line = 'Choose what share of your income to invest each month. It is kept out of your money left.';
  else if (!d.income) line = 'You plan to invest ' + v.percent + '% of your income. Add your income to see the amount.';
  else line = v.percent + '% of your income is <b>' + money({}, v.target) + '</b>. Invested this month: <b>' + money({}, v.done) + '</b>' + (v.to_go ? ', ' + money({}, v.to_go) + ' to go.' : '. Done for this month.');
  return '<div class="sect"><h2>Investing</h2><p style="margin:0">' + line + '</p>' + (v.target ? '<div class="btrack" style="margin-top:10px"><i style="width:' + Math.min(100, v.done / v.target * 100) + '%"></i></div>' : '') +
    '<div class="row" style="margin:12px 0 0"><button class="btn sm" id="vAdd">I invested</button><button class="btn ghost sm" id="vShare">' + (v.percent ? 'Change share' : 'Set share') + '</button><button class="btn ghost sm" id="vAll">History</button></div></div>';
}
async function reloadHome(){ plan = await api('/api/month') }
function openShare(){
  openForm('Share to invest', '<label class="f"><span>Percent of monthly income</span><input id="vP" type="number" min="0" max="100" step="0.5" required value="' + plan.investing.percent + '"></label><p class="fine">0 turns it off.</p><div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button></div>',
    async () => { await api('/api/investments/share', 'PUT', { percent: +$('#vP').value }); await reloadHome(); return 'Saved.' });
}
async function openInvest(){
  let d; try { d = await api('/api/investments') } catch(e){ toast(e.message); return }
  openForm('Record an investment', '<div class="two"><label class="f"><span>Amount (' + esc(BC()) + ')</span><input id="vA" type="number" min="0.01" step="0.01" required value="' + (plan.investing.to_go || '') + '"></label><label class="f"><span>Where?</span><select id="vK">' + opts(d.kinds.map(x => [x, x]), d.kinds[0]) + '</select></label></div><label class="f"><span>Note (optional)</span><input id="vN" maxlength="100"></label><p class="fine">This only keeps a record. No money is moved.</p><div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button></div>',
    async () => { await api('/api/investments', 'POST', { amount: +$('#vA').value, kind: $('#vK').value, note: $('#vN').value }); await reloadHome(); return 'Investment recorded.' });
}
async function investHistory(){
  let d; try { d = await api('/api/investments') } catch(e){ toast(e.message); return }
  const kinds = Object.entries(d.by_kind).map(([k, v]) => '<li class="good">' + esc(k) + ': ' + money({}, v) + '</li>').join('');
  openForm('Investments', (d.entries.length ? '<p>Total recorded: <b>' + money({}, d.total) + '</b></p><ul class="out">' + kinds + '</ul><div class="stack" style="margin-top:12px">' + d.entries.map(i => '<div class="bill"><div><b>' + money({}, i.amount) + '</b><span class="fine">' + dayName(i.date) + ', ' + esc(i.kind) + (i.note ? ', ' + esc(i.note) : '') + '</span></div><span></span><div class="acts"><button type="button" class="btn ghost sm" data-vdel="' + i.id + '" aria-label="Delete the investment of ' + money({}, i.amount) + '">Delete</button></div></div>').join('') + '</div>' : '<p>Nothing recorded yet.</p>') +
    '<div class="row" style="margin:14px 0 0"><button type="button" class="btn ghost" data-x>Close</button></div>', async () => '');
  document.querySelectorAll('[data-vdel]').forEach(b => b.onclick = async () => {
    if (!confirm('Delete this record?')) return;
    try { await api('/api/investments/' + b.dataset.vdel, 'DELETE'); await reloadHome(); await investHistory() } catch(e){ toast(e.message) }
  });
}

/* ---------- reminders every 12 hours ---------- */
const canPush = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const mySubscription = async () => canPush() ? (await navigator.serviceWorker.ready).pushManager.getSubscription() : null;
const keyBytes = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
async function drawNudges(){
  const box = $('#nudges'); if (!box) return;
  let d, sub = null;
  try { d = await api('/api/nudges'); if (canPush() && Notification.permission === 'granted') sub = await mySubscription() } catch(e){ return }
  if (!box.isConnected) return;
  box.innerHTML = '<h2>Remind me to add spending</h2><p class="fine">Every 12 hours, in the morning and evening, even when Budget Buddy is closed.</p>' +
    (canPush() ? '<div class="row" style="margin-top:10px"><button class="btn sm" id="nPush">' + (sub ? 'Turn off on this device' : 'Notify this device') + '</button>' + (sub ? '<button class="btn ghost sm" id="nTest">Send a test</button>' : '') + '</div>'
      : '<p class="fine">This browser can’t receive notifications. On an iPhone, add Budget Buddy to the Home Screen first, then open it from there.</p>') +
    '<label class="check"><input type="checkbox" id="nMail"' + (d.email ? ' checked' : '') + (d.mail_ready ? '' : ' disabled') + '>Also email me' + (d.mail_ready ? '' : ' (email isn’t set up on this server)') + '</label>';
  const act = (id, ev, run) => { const el = $(id); if (el) el[ev] = async () => { el.disabled = true; try { await run(el) } catch(e){ toast(e.message) } drawNudges() } };
  act('#nPush', 'onclick', async () => {
    if (sub) { await api('/api/nudges/devices/remove', 'POST', { endpoint: sub.endpoint }); await sub.unsubscribe(); toast('Notifications are off on this device.'); return }
    if (await Notification.requestPermission() !== 'granted') { toast('Notifications were not allowed. You can change that in the browser’s site settings.'); return }
    const made = await (await navigator.serviceWorker.ready).pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(d.public_key) });
    await api('/api/nudges/devices', 'POST', made.toJSON()); toast('This device will be reminded.');
  });
  // A subscription the server has forgotten (another account used this browser) is saved again.
  if (sub && !d.devices) api('/api/nudges/devices', 'POST', sub.toJSON()).catch(() => {});
  act('#nTest', 'onclick', async () => { await api('/api/nudges/test', 'POST', { endpoint: sub.endpoint }); toast('Test sent.') });
  act('#nMail', 'onchange', async el => { await api('/api/nudges', 'PUT', { email: el.checked }) });
}
// Before signing out, so the next person at this browser doesn't get your reminders.
async function forgetDevice(){
  try {
    if (!canPush() || !await navigator.serviceWorker.getRegistration()) return;
    const sub = await mySubscription(); if (!sub) return;
    await api('/api/nudges/devices/remove', 'POST', { endpoint: sub.endpoint }); await sub.unsubscribe();
  } catch(e){}
}
