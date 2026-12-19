// The chat with Buddy. Uses the helpers in app.js; the server side is backend/app/assistant.py.

const MAX_CHAT_FILES = 10; // same as MAX_FILES in assistant.py
const MAX_SENT = 4 * 1024 * 1024; // all files of one message, because Vercel takes 4.5 MB at a time
let chatFiles = [], chatLoaded = false, answering = false;
const log = $('#cLog');

// Buddy's answer as HTML. It is escaped first, so only bold and lists can come out of it.
function rich(text){
  const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
  return text.trim().split(/\n{2,}/).map(part => {
    let html = '', para = [], list = [];
    const flush = () => { if (para.length) html += '<p>' + para.join('<br>') + '</p>'; if (list.length) html += '<ul>' + list.map(x => '<li>' + x + '</li>').join('') + '</ul>'; para = []; list = [] };
    part.split('\n').forEach(l => {
      const item = /^\s*(?:[-*•]|\d+[.)])\s+(.*)/.exec(l);
      if (item) { if (para.length) flush(); list.push(inline(item[1])) } else { if (list.length) flush(); para.push(inline(l)) }
    });
    flush(); return html;
  }).join('');
}
// Follows the conversation, unless the user has scrolled up to read something.
function put(el){ const end = log.scrollHeight - log.scrollTop - log.clientHeight < 80; if (el) log.append(el); if (end || el) log.scrollTop = log.scrollHeight; return el }
function bubble(cls, html){ const d = document.createElement('div'); d.className = cls; d.innerHTML = html; return put(d) }
function clearLog(){ log.innerHTML = '' }
const doing = text => { const old = log.querySelector('.doing'); if (old) old.remove(); if (text) bubble('doing', esc(text)) };
const pics = files => files && files.length ? '<div class="pics">' + files.map(f => f.pdf ? '<span>' + esc(f.name) + '</span>' : '<img alt="' + esc(f.name) + '" src="' + (f.url || '/api/chat/files/' + f.id) + '">').join('') + '</div>' : '';
function showMessage(m){
  if (m.who === 'me') return bubble('say me', pics(m.files) + esc(m.text));
  return bubble(m.who === 'did' ? 'did' : 'say bot', m.who === 'did' ? esc(m.text) : rich(m.text));
}
function hello(ready){
  const d = bubble('hello', ready
    ? '<p><b>Hi, I’m Buddy.</b> Add photos or PDFs of your bills and I’ll read and save them all. You can also ask me about your money, budgeting, or how something works here.</p>' + ['How much can I spend today?', life().chat, 'Which bills are due?', 'Help me make a budget', 'How do I share with my family?'].map(q => '<button class="btn ghost sm" data-q>' + q + '</button>').join('')
    : '<p><b>Buddy isn’t set up yet.</b></p><p>The person who runs this site needs a free Google Gemini key. Get one at aistudio.google.com/apikey, put it in backend/.env as GEMINI_API_KEY, then open this chat again.</p>');
  d.querySelectorAll('[data-q]').forEach(b => b.onclick = () => sendChat(b.textContent));
}
// Asks before something is deleted. Nothing happens until a button is pressed.
function showAsk(list){
  const d = bubble('ask', '<p><b>Is this OK?</b></p>' + list.map(x => '<p>' + esc(x) + '.</p>').join('') + '<div class="row" style="margin:12px 0 0"><button class="btn danger sm">Yes, do it</button><button class="btn ghost sm">No</button></div>');
  d.querySelectorAll('button').forEach((b, n) => b.onclick = () => { d.remove(); answer(() => fetch(API_BASE + '/api/chat/decide', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow: !n }) })) });
}

function setAnswering(on){ answering = on; $('#cGo').disabled = $('#cNew').disabled = on; log.setAttribute('aria-busy', on) }
async function loadChat(){
  const who = user;
  try {
    const d = await api('/api/chat'); if (user !== who) return;
    chatLoaded = true; clearLog(); d.messages.forEach(showMessage);
    if (!d.messages.length) hello(d.ready);
    if (d.ask.length) showAsk(d.ask);
    setAnswering(d.busy);
    // The page was reloaded during an answer: it goes on by itself, so wait for it.
    if (d.busy) { doing('Working'); setTimeout(() => { if (user === who) loadChat().then(() => answering || refresh()) }, 3000) }
  } catch(e){ if (user) bubble('say err', esc(e.message)) }
}
function openChat(on){
  $('#chat').hidden = !on; $('#chatBtn').hidden = on;
  if (on) { if (!chatLoaded || log.querySelector('.hello')) loadChat(); log.scrollTop = log.scrollHeight; $('#cText').focus() } else $('#chatBtn').focus();
}
function resetChat(){ chatFiles = []; chatLoaded = false; clearLog(); setAnswering(false); $('#cText').value = ''; drawFiles(); $('#chat').hidden = true; $('#chatBtn').hidden = false }

// Runs one request and shows its answer as it arrives. undo is called if the message was not kept.
async function answer(request, undo){
  const who = user; let text = '', box = null, unsaved = [], changed = false;
  setAnswering(true); doing('Thinking');
  const fail = (message, taken) => { doing(); if (taken && undo) undo(); bubble('say err', esc(message)) };
  const on = {
    text: e => { if (!box) { doing(); unsaved.push(box = bubble('say bot', '')) } text += e.v; box.innerHTML = rich(text); put() },
    again: () => { unsaved.forEach(x => x.remove()); unsaved = []; box = null; text = ''; doing('Thinking') },
    kept: () => { unsaved = [] },
    doing: e => { box = null; text = ''; doing(e.v) },
    did: e => { doing(); showMessage({ who: 'did', text: e.v }); doing('Thinking') },
    ask: e => { doing(); showAsk(e.v) },
    error: e => fail(e.v, e.undo),
    end: e => { doing(); changed = e.changed }
  };
  let finished = false;
  try {
    const r = await request().catch(() => { throw new Error('Could not reach the server. Is the backend running?') });
    if (r.status === 401) { signedOut('Your session ended. Please sign in again.'); return }
    if (!r.ok) { if (user === who) fail(await problem(r), true); finished = true }
    else {
      const reader = r.body.pipeThrough(new TextDecoderStream()).getReader(); let rest = '';
      for (;;) {
        const { value, done } = await reader.read(); if (user !== who) return; // signed out meanwhile
        if (done) break;
        const lines = (rest + value).split('\n'); rest = lines.pop();
        lines.filter(Boolean).forEach(l => { const e = JSON.parse(l); if (e.t === 'end') finished = true; if (on[e.t]) on[e.t](e) });
      }
    }
    if (!finished) throw new Error('The connection was lost. Your chat will be back when you open this page again.');
  } catch(e){ if (user === who) fail(e.message, false) }
  if (user !== who) return;
  setAnswering(false);
  if (changed) { await refresh(); setTimeout(checkBudgets, 2500) }
}
function sendChat(text){
  text = text.trim(); const files = chatFiles;
  if (answering || (!text && !files.length)) return;
  const h = log.querySelector('.hello'), ask = log.querySelector('.ask'); if (h) h.remove(); if (ask) ask.remove();
  log.querySelectorAll('.err').forEach(x => x.remove());
  const mine = showMessage({ who: 'me', text, files }), form = new FormData();
  form.append('text', text); files.forEach(f => form.append('files', f.blob, f.name));
  chatFiles = []; drawFiles(); $('#cText').value = ''; grow();
  answer(() => fetch(API_BASE + '/api/chat', { method: 'POST', body: form }), () => {
    mine.remove(); chatFiles = files.concat(chatFiles); drawFiles();
    if (!$('#cText').value) { $('#cText').value = text; grow() }
  });
}

/* ---------- files waiting to be sent ---------- */
function drawFiles(){
  const box = $('#cFiles'); box.hidden = !chatFiles.length;
  box.innerHTML = chatFiles.map((f, n) => '<span class="chip"><span>' + esc(f.name) + '</span><button type="button" data-n="' + n + '" aria-label="Remove ' + esc(f.name) + '">✕</button></span>').join('');
  box.querySelectorAll('button').forEach(b => b.onclick = () => { chatFiles.splice(+b.dataset.n, 1); drawFiles() });
}
async function addChatFiles(list){
  const bad = [];
  for (const f of list) {
    const pdf = f.type === 'application/pdf' || /\.pdf$/i.test(f.name);
    if (chatFiles.length >= MAX_CHAT_FILES) { bad.push('Send up to ' + MAX_CHAT_FILES + ' files at a time.'); break }
    if (pdf && f.size > MAX_PDF) { bad.push(f.name + ' is larger than 3 MB.'); continue }
    try { const p = await (pdf ? readPdf(f) : shrink(f)); if (chatFiles.reduce((a, x) => a + x.blob.size, p.blob.size) > MAX_SENT) { bad.push('These files are too large to send together. Send ' + f.name + ' in the next message.'); continue } chatFiles.push({ name: f.name, pdf, blob: p.blob, url: p.url }) }
    catch(e){ bad.push('Could not open ' + f.name + '.') }
  }
  drawFiles(); $('#cText').focus();
  if (bad.length) toast(bad.join('\n'));
}

/* ---------- controls ---------- */
function grow(){ const t = $('#cText'); t.style.height = 'auto'; t.style.height = t.scrollHeight + 3 + 'px' }
$('#chatBtn').onclick = () => openChat(true);
$('#cX').onclick = () => openChat(false);
$('#cForm').onsubmit = e => { e.preventDefault(); sendChat($('#cText').value) };
$('#cText').oninput = grow;
$('#cText').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendChat($('#cText').value) } };
$('#cText').onpaste = e => { const l = [...e.clipboardData.files]; if (l.length) { e.preventDefault(); addChatFiles(l) } };
$('#cAdd').onclick = () => $('#fChat').click();
$('#fChat').onchange = e => { addChatFiles([...e.target.files]); e.target.value = '' };
$('#cCam').onclick = () => openCam(addChatFiles);
$('#cNew').onclick = async () => {
  if (log.querySelector('.say') && !confirm('Start a new chat? This one is deleted. Everything that was saved stays.')) return;
  try { await api('/api/chat', 'DELETE'); if (user) loadChat() } catch(e){ if (user) toast(e.message) }
};
$('#chat').onkeydown = e => { if (e.key === 'Escape' && $('#modal').hidden) openChat(false) };
['dragover', 'dragenter'].forEach(ev => $('#chat').addEventListener(ev, e => { e.preventDefault(); $('#chat').classList.add('over') }));
['dragleave', 'drop'].forEach(ev => $('#chat').addEventListener(ev, e => { e.preventDefault(); $('#chat').classList.remove('over') }));
$('#chat').addEventListener('drop', e => addChatFiles([...e.dataTransfer.files]));
