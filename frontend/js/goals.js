/* ---------- goals and dreams: anything worth saving for, from a recliner sofa to a business of your own ---------- */
// Sorts of goal, in the order the page shows them. ideas: [name, rough price in India in rupees, in the US in dollars,
// and a name for outside India where it differs]. local() in app.js turns the prices into the user's currency.
const GOAL_TYPES = {
  business: { icon: '🚀', name: 'Your own business', line: 'A café, a shop, a studio or freelancing: in any field.',
    tip: 'Save the setup cost and also 6 months of running costs, so a slow start doesn’t end it. Keep business money in its own account.',
    ideas: [['Home bakery business', 150000, 8000], ['My own café', 800000, 60000], ['Online clothing store', 200000, 10000], ['Freelance setup', 80000, 3000], ['Food stall', 100000, 15000], ['Start a tuition business', 60000, 3000]] },
  home: { icon: '🛋️', name: 'For the home', line: 'A recliner sofa, a new fridge, a kitchen makeover.',
    tip: 'Furniture and appliances are often 20–40% cheaper in festival and year-end sales. Plan to have the money by then.',
    ideas: [['Recliner sofa', 45000, 1200], ['Air conditioner', 40000, 800], ['Washing machine', 30000, 800], ['New fridge', 35000, 1500], ['New mattress', 20000, 900], ['Kitchen makeover', 150000, 15000]] },
  travel: { icon: '✈️', name: 'Travel', line: 'A trip abroad, a family vacation, a weekend away.',
    tip: 'Book flights 6 to 8 weeks ahead, and count food, local travel and shopping, not only tickets and the hotel.',
    ideas: [['Goa trip', 40000, 1500, 'Beach holiday'], ['Trip abroad', 150000, 4000], ['Family vacation', 80000, 5000], ['Weekend trip', 15000, 600], ['Himalayan trek', 25000, 2500, 'Mountain trek']] },
  safety: { icon: '🛟', name: 'Money set aside', line: 'An emergency fund, so a surprise never turns into a loan.',
    tip: 'Aim for 3 to 6 months of spending, in an account you can reach within a day but don’t use for shopping.',
    ideas: [['Rainy day money', 50000, 2000], ['Money set aside for surprises', 25000, 1000]] },
  buy: { icon: '🛍️', name: 'Something to buy', line: 'A car, a bike, a phone, a laptop.',
    tip: 'See how much you can pay without a loan: a bigger down payment means far less interest. “Can I buy it?” on the Year page works it out.',
    ideas: [['Car', 800000, 30000], ['Bike', 120000, 8000, 'Motorbike'], ['New phone', 60000, 1000], ['Laptop', 70000, 1200], ['Camera', 60000, 1000], ['Watch', 15000, 300]] },
  learning: { icon: '📚', name: 'Learning', line: 'A course, a degree, a certification.',
    tip: 'Look for scholarships, instalments and help from your employer before saving the whole amount.',
    ideas: [['Online course', 20000, 500], ['Certification exam', 30000, 600], ['Language classes', 15000, 800], ['MBA fees', 1500000, 80000]] },
  family: { icon: '💍', name: 'Family and events', line: 'A wedding, festival gifts, something for your parents.',
    tip: 'Events come on a fixed date: split the amount over the months until then, and start early.',
    ideas: [['Wedding', 500000, 30000], ['Festival gifts', 20000, 800, 'Holiday gifts'], ['Gold jewellery', 100000, 3000], ['Parents’ anniversary trip', 60000, 3000]] },
  health: { icon: '💪', name: 'Health', line: 'A gym membership, dental work, a check-up.',
    tip: 'A yearly gym or check-up plan is usually cheaper than paying each month, so save for the whole year at once.',
    ideas: [['Gym membership', 15000, 600], ['Dental treatment', 25000, 1500], ['Full health check-up', 8000, 400], ['New glasses', 10000, 300]] },
  other: { icon: '🎯', name: 'Something else', line: 'Any other dream.', tip: 'Give it a date: a goal with a date tells you how much to put aside each month.', ideas: [] }
};
// Words that give a goal's sort away, checked in this order. Keep it the same as TYPES in backend/app/goals.py.
const GOAL_WORDS = [
  ['business', ['business', 'startup', 'start up', 'shop', 'store', 'cafe', 'café', 'bakery', 'restaurant', 'stall', 'studio', 'salon', 'franchise', 'freelance', 'agency', 'brand', 'boutique', 'company']],
  ['health', ['health', 'gym', 'surgery', 'dental', 'dentist', 'glasses', 'treatment', 'hospital', 'medical', 'fitness']],
  ['learning', ['course', 'degree', 'college', 'university', 'fees', 'exam', 'certification', 'coaching', 'mba', 'books', 'class', 'classes', 'school']],
  ['family', ['wedding', 'marriage', 'gift', 'gifts', 'birthday', 'baby', 'festival', 'diwali', 'anniversary', 'jewellery', 'jewelry', 'gold', 'parents']],
  ['travel', ['trip', 'travel', 'vacation', 'holiday', 'flight', 'flights', 'tour', 'honeymoon', 'pilgrimage', 'goa', 'europe', 'abroad', 'trek']],
  ['home', ['sofa', 'recliner', 'fridge', 'refrigerator', 'ac', 'air conditioner', 'washing machine', 'furniture', 'bed', 'mattress', 'kitchen', 'renovation', 'house', 'flat', 'home', 'apartment', 'interior', 'curtains', 'table', 'chair', 'tv', 'television', 'inverter']],
  ['buy', ['car', 'bike', 'scooter', 'phone', 'iphone', 'mobile', 'laptop', 'computer', 'camera', 'watch', 'console', 'playstation', 'gadget', 'tablet', 'ipad', 'cycle', 'bicycle', 'motorbike', 'equipment']],
  ['safety', ['emergency', 'rainy day', 'buffer', 'safety', 'set aside', 'aside', 'fund', 'savings', 'retirement', 'pension']]
];
function guessKind(name){
  const text = ' ' + (String(name).toLowerCase().match(/[a-zé]+/g) || []).join(' ') + ' ';
  const hit = GOAL_WORDS.find(([, words]) => words.some(w => text.includes(' ' + w + ' ')));
  return hit ? hit[0] : 'other';
}
const goalType = g => GOAL_TYPES[g.kind] || GOAL_TYPES[guessKind(g.name)];
const payIn = () => (plan && plan.income) || (year && year.income) || 0;
// Rough prices of the ideas in year.js (LIVES) that aren't above: [in India, in the US].
const PRICES = { 'home down payment': [1000000, 40000], 'work equipment': [50000, 2000], 'phone': [30000, 700], 'trip with friends': [20000, 1200], 'course fees': [50000, 3000],
  'bicycle': [15000, 600], 'fridge': [35000, 1500], 'school fees': [60000, 10000], 'jewellery': [100000, 3000], 'family trip': [80000, 5000], 'health fund': [50000, 3000],
  'pilgrimage': [30000, 2500], 'home repairs': [50000, 5000], 'gift for the family': [10000, 300] };
const ideaName = i => BC() === '₹' || !i[3] ? i[0] : i[3];
// What an idea roughly costs in the user's currency, or null.
function priceOf(name){
  const n = String(name).trim().toLowerCase(); if (n === 'emergency fund') return emergency();
  const i = Object.values(GOAL_TYPES).flatMap(t => t.ideas).find(i => i[0].toLowerCase() === n || (i[3] || '').toLowerCase() === n), p = i ? [i[1], i[2]] : PRICES[n];
  return p ? local(...p) : null;
}
// Months from now until a date, at least one.
const monthsTo = due => { const d = new Date(due + 'T00:00'), n = new Date(); return Math.max(1, (d.getFullYear() - n.getFullYear()) * 12 + d.getMonth() - n.getMonth()) };
// Three months of spending: from the year plan, the income, or a round figure.
function emergency(){
  const m = year && year.answers && year.months;
  const v = m ? m.reduce((a, x) => a + x.budget, 0) / m.length * 3 : payIn() ? payIn() * 3 : local(100000, 5000);
  return v && Math.round(v / 1000) * 1000;
}
// Ideas for this person: from their kind of life, plus a safety net until they have one.
function ideasForYou(){
  const have = new Set(goals.map(g => g.name.toLowerCase())), list = [...life().buy];
  if (!goals.some(g => goalType(g) === GOAL_TYPES.safety)) list.unshift('Emergency fund');
  return list.filter(n => !have.has(n.toLowerCase())).slice(0, 6);
}
const ideaChip = (name, kind) => { const p = priceOf(name); return '<button type="button" class="btn ghost sm" data-idea="' + esc(name) + '" data-price="' + (p || '') + '"' + (kind ? ' data-kind="' + kind + '"' : '') + '>' + esc(name) + (p ? ' <span class="fine">≈ ' + about(p) + '</span>' : '') + '</button>' };

function drawGoals(){
  const c = $('#content'), sum = k => goals.reduce((a, g) => a + (g[k] || 0), 0), pay = payIn();
  const monthly = goals.reduce((a, g) => a + (g.saved < g.target && g.monthly ? g.monthly : 0), 0);
  const card = g => {
    const pct = Math.max(0, Math.min(100, g.saved / g.target * 100)), done = g.saved >= g.target, need = g.monthly == null ? 0 : Math.max(0, g.monthly - g.this_month), late = g.due && !done && g.due < today();
    return '<div class="bill" data-id="' + g.id + '"><div><b><span aria-hidden="true">' + goalType(g).icon + '</span> ' + esc(g.name) + '</b><span class="fine">' + money({}, g.saved) + ' of ' + money({}, g.target) + (g.due ? ', by ' + g.due : '') + '</span></div><span class="tag ' + (done ? 'ok' : late ? 'dup' : need ? 'rev' : 'ok') + '">' + (done ? 'Reached' : late ? 'Date passed' : Math.floor(pct) + '% saved') + '</span><div class="acts"><button class="btn sm" data-do="add">Add money</button><button class="btn ghost sm" data-do="buddy">Plan with Buddy</button><button class="btn ghost sm" data-do="edit" aria-label="Edit ' + esc(g.name) + '">Edit</button></div><div class="wideline"><div class="btrack" role="progressbar" aria-label="' + esc(g.name) + '" aria-valuenow="' + Math.floor(pct) + '"><i style="width:' + pct + '%"></i></div><span class="fine">' +
      (done ? 'You reached this goal.' : g.monthly == null || late ? money({}, g.target - g.saved) + ' to go' : need ? 'Put in ' + money({}, need) + ' more this month to stay on track' : 'On track: this month’s ' + money({}, g.monthly) + ' is in') + '</span></div></div>';
  };
  const groups = Object.entries(GOAL_TYPES).map(([k, t]) => [t, goals.filter(g => goalType(g) === t)]).filter(([, l]) => l.length);
  let h = '<div class="row" style="justify-content:space-between"><h2 style="margin:0">Goals and dreams</h2><button class="btn sm" id="gNew">Add a goal</button></div><p class="fine" style="margin:4px 0 16px">Anything worth saving for: something for the home, a trip, money set aside, or a business of your own.</p>';
  h += goals.length ? '<div class="stats"><div class="stat"><small>Saved so far</small><div class="mono">' + money({}, sum('saved')) + '</div></div><div class="stat"><small>Put in this month</small><div class="mono">' + money({}, sum('this_month')) + '</div></div>' +
      (monthly ? '<div class="stat"><small>Needed each month</small><div class="mono">' + money({}, monthly) + '</div>' + (pay ? '<span class="fine">' + Math.round(monthly / pay * 100) + '% of your ' + esc(life().pay) + '</span>' : '') + '</div>' : '') + '</div>' +
      groups.map(([t, l]) => '<h3 class="gkind"><span aria-hidden="true">' + t.icon + '</span> ' + esc(t.name) + '</h3><div class="stack">' + l.map(card).join('') + '</div>').join('')
    : '<div class="empty"><b>No goals yet</b><br>Pick an idea below or add your own, and see how much to put aside each month.</div>';
  const mine = ideasForYou();
  if (mine.length) h += '<div class="sect"><h2>Ideas for you</h2><p class="fine" style="margin-bottom:10px">' + (year && year.answers ? 'From your quiz. ' : '') + 'Tap one to start. Prices are rough, in ' + esc(BC()) + ': change them to your own.</p><div class="ideas">' + mine.map(i => ideaChip(i)).join('') + '</div></div>';
  h += '<div class="sect"><h2>Dream bigger</h2><div class="gtypes">' + Object.entries(GOAL_TYPES).map(([k, t]) => '<div class="gtype"><b><span aria-hidden="true">' + t.icon + '</span> ' + esc(t.name) + '</b><span class="fine">' + esc(t.line) + '</span><div class="ideas">' + t.ideas.slice(0, 4).map(i => ideaChip(ideaName(i), k)).join('') + '<button type="button" class="btn ghost sm" data-idea="" data-kind="' + k + '">' + (t.ideas.length ? 'Something else' : 'Add my own') + '</button></div></div>').join('') + '</div></div>';
  c.innerHTML = h;
  $('#gNew').onclick = () => openGoal({ name: '', target: null, due: '' });
  c.querySelectorAll('[data-idea]').forEach(b => b.onclick = () => openGoal({ name: b.dataset.idea, target: +b.dataset.price || null, due: '', kind: b.dataset.kind || '' }));
  c.querySelectorAll('.bill').forEach(el => {
    const g = goals.find(x => x.id === +el.dataset.id);
    el.querySelector('[data-do=edit]').onclick = () => openGoal(g); el.querySelector('[data-do=add]').onclick = () => openMoney(g);
    el.querySelector('[data-do=buddy]').onclick = () => planWithBuddy(g);
  });
}
// Opens the chat with a question about the goal, ready to send or change.
function planWithBuddy(g){
  openChat(true);
  $('#cText').value = 'Help me plan my goal "' + g.name + '" (' + goalType(g).name.toLowerCase() + '): ' + money({}, g.target) + ', with ' + money({}, g.saved) + ' saved so far' + (g.due ? ' and wanted by ' + g.due : '') + '. How much should I put aside each month, and where can I spend less to get there?';
  $('#cText').dispatchEvent(new Event('input')); $('#cText').focus();
}
const keepGoal = g => { goals = goals.some(x => x.id === g.id) ? goals.map(x => x.id === g.id ? g : x) : [...goals, g] };
function openGoal(g){
  let chosen = !!(g.kind || g.id); // once a sort is chosen, typing no longer changes it
  const close = openForm(g.id ? 'Edit goal' : 'Add a goal',
    '<label class="f"><span>What’s your dream?</span><input id="gN" required maxlength="100" placeholder="A recliner sofa, my own café, money set aside…" value="' + esc(g.name) + '"></label>' +
    '<label class="f"><span>What sort of goal</span><select id="gK">' + Object.entries(GOAL_TYPES).map(([k, t]) => '<option value="' + k + '">' + t.icon + ' ' + esc(t.name) + '</option>').join('') + '</select></label><p class="fine" id="gTip"></p>' +
    '<div class="two"><label class="f"><span>How much (' + esc(BC()) + ')</span><input id="gT" type="number" min="0.01" step="0.01" required value="' + (g.target ?? '') + '"></label><label class="f"><span>By when (optional)</span><input id="gD" type="date" min="' + today() + '" value="' + (g.due || '') + '"></label></div><p class="live" id="gL" role="status"></p>' +
    '<div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button>' + (g.id ? '<button type="button" class="btn danger" id="gDel" style="margin-left:auto">Delete</button>' : '') + '</div>',
    async () => { keepGoal(await api('/api/goals' + (g.id ? '/' + g.id : ''), g.id ? 'PUT' : 'POST', { name: $('#gN').value, target: +$('#gT').value, due: $('#gD').value || null, kind: $('#gK').value })); return 'Goal saved.' });
  const live = () => {
    if (!chosen) $('#gK').value = guessKind($('#gN').value);
    $('#gTip').textContent = GOAL_TYPES[$('#gK').value].tip;
    const left = (+$('#gT').value || 0) - (g.saved || 0), due = $('#gD').value, pay = payIn(), part = v => pay ? ', ' + Math.round(v / pay * 100) + '% of your ' + life().pay : '';
    if (left <= 0) { $('#gL').textContent = ''; return }
    if (due) { const n = monthsTo(due), v = left / n; $('#gL').textContent = about(v) + ' a month for ' + n + ' month' + (n > 1 ? 's' : '') + part(v); return }
    // No date yet: at a tenth of the income, how long it takes.
    $('#gL').textContent = pay ? 'Putting aside ' + about(pay / 10) + ' a month (10% of your ' + life().pay + '), you have it in ' + Math.ceil(left / (pay / 10)) + ' months. Add a date to plan it exactly.' : 'Add a date to see how much to put aside each month.';
  };
  $('#gK').value = g.kind || guessKind(g.name);
  $('#gK').onchange = () => { chosen = true; live() };
  ['#gN', '#gT', '#gD'].forEach(s => $(s).oninput = live); live();
  if (!g.name) $('#gN').focus(); else if (!g.target) $('#gT').focus();
  if (g.id) $('#gDel').onclick = async () => {
    if (!confirm('Delete this goal and its history?')) return;
    try { await api('/api/goals/' + g.id, 'DELETE'); goals = goals.filter(x => x.id !== g.id); close() } catch(e){ if (user) toast('Not deleted. ' + e.message) }
  };
}
function openMoney(g){
  openForm('Add money to ' + g.name,
    '<div class="two"><label class="f"><span>Amount (' + esc(BC()) + ')</span><input id="gA" type="number" step="0.01" required value="' + (g.monthly > g.this_month ? (g.monthly - g.this_month).toFixed(2) : '') + '"></label><label class="f"><span>Date</span><input id="gW" type="date" required value="' + today() + '"></label></div><p class="fine">To take money out, type a minus sign before the amount.</p><div class="row" style="margin:14px 0 0"><button class="btn">Save</button><button type="button" class="btn ghost" data-x>Close</button></div>' +
    (g.entries.length ? '<div class="sect"><h2>History</h2>' + g.entries.map(e => '<div class="row hist"><span>' + e.date + '</span><span class="num">' + (e.amount < 0 ? '−' : '') + money({}, Math.abs(e.amount)) + '</span><button type="button" class="link" data-e="' + e.id + '">Remove</button></div>').join('') + '</div>' : ''),
    async () => {
      const d = await api('/api/goals/' + g.id + '/entries', 'POST', { amount: +$('#gA').value, date: $('#gW').value }); keepGoal(d);
      if (g.saved < g.target && d.saved >= d.target) { setTimeout(() => confetti(), 250); return 'You reached ' + d.name + '!' }
      return 'Saved.';
    });
  document.querySelectorAll('[data-e]').forEach(b => b.onclick = async () => {
    try { const d = await api('/api/goals/' + g.id + '/entries/' + b.dataset.e, 'DELETE'); keepGoal(d); if (user) openMoney(d) } catch(e){ if (user) toast(e.message) }
  });
}
