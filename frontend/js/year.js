// The year plan: the quiz after signing in, a budget for every month, and "Can I buy it?".
// Uses the helpers in app.js. The figures come from backend/app/year.py, which Buddy uses too.

const monthName = (m, o) => new Date(m + '-01T00:00').toLocaleDateString(undefined, o || { month: 'short', year: 'numeric' });
const MONTHS = [...Array(12)].map((_, n) => new Date(2024, n, 1).toLocaleDateString(undefined, { month: 'long' }));
let calc = null; // what was typed into "Can I buy it?", with its answer
function resetYear(){ calc = null }

/* ---------- made for the kind of life the user has ---------- */
// eg: an example income, in India in rupees and in the US in dollars (see local() in app.js). pay: what their money is called. ask and hint: the question about it. off: about vacations. buy: ideas to save for. chat: what to ask Buddy.
const LIVES = {
  salaried: { pay: 'salary', ask: 'What is your monthly salary?', hint: 'Count what reaches your bank account, after tax.', eg: [50000, 4000], months: 12,
    off: 'When do you take your vacation?', offHint: 'Think of long weekends and festivals too.', buy: ['Car', 'Bike', 'Home down payment', 'New phone', 'Wedding'], chat: 'How much of my salary should I save?' },
  self: { pay: 'income', ask: 'What do you earn in a normal month?', hint: 'Does it go up and down? Take the average of the last 6 months.', eg: [60000, 5000], months: 12,
    off: 'When do you take time off work?', offHint: 'Those months may bring in less too.', buy: ['Emergency fund', 'Work equipment', 'Car', 'Laptop'], chat: 'How do I plan when my income changes?' },
  student: { pay: 'pocket money', ask: 'How much pocket money do you get each month?', hint: 'Count money from home, a scholarship and small jobs together.', eg: [5000, 400], months: 6,
    off: 'When are your semester breaks or trips?', offHint: 'Going home, a trip with friends or a college fest all count.', buy: ['Laptop', 'Phone', 'Trip with friends', 'Course fees', 'Bicycle'], chat: 'How do I make my pocket money last?' },
  home: { pay: 'household money', ask: 'How much household money do you have each month?', hint: 'Count everything you manage for the family.', eg: [30000, 3500], months: 12,
    off: 'When does the family travel?', offHint: 'School holidays and big festivals count too.', buy: ['Washing machine', 'Fridge', 'School fees', 'Jewellery', 'Family trip'], chat: 'Where can our household save money?' },
  retired: { pay: 'pension', ask: 'How much is your monthly pension?', hint: 'Add interest or rent if you get that every month.', eg: [25000, 2000], months: 12,
    off: 'When do you travel or have family over?', offHint: 'Visits and pilgrimages count too.', buy: ['Health fund', 'Pilgrimage', 'Home repairs', 'Gift for the family'], chat: 'How do I make my pension last the month?' }
};
const life = work => LIVES[work || (year && year.answers && year.answers.work)] || { ...LIVES.salaried, pay: 'income', ask: 'How much money comes in each month?', hint: '' };
// Whether the last action was a click or tap. Choosing with the keyboard never skips ahead by itself.
let pointed = false;
addEventListener('pointerdown', () => { pointed = true }, true); addEventListener('keydown', () => { pointed = false }, true);

/* ---------- the quiz ---------- */
// These are asked of everyone. The questions about habits come from the server, where a model picks them.
const QUIZ = {
  work: ['What describes you best?', [['salaried', '💼 I have a job with a salary'], ['self', '🛠️ I work for myself'], ['student', '🎓 I’m a student'], ['home', '🏡 I look after the home'], ['retired', '🌿 I’m retired']]],
  trip: ['What are your vacations like?', [['simple', '🎒 Short and simple'], ['comfortable', '🏖️ Comfortable'], ['big', '✈️ Big trips']]]
};
function choices(k, a, [text, list] = QUIZ[k]){
  return '<fieldset class="quiz"><legend>' + esc(text) + '</legend>' + list.map(([v, t]) => '<label class="pick"><input type="radio" name="' + k + '" value="' + v + '" required' + (a[k] === v ? ' checked' : '') + '><span>' + esc(t) + '</span></label>').join('') + '</fieldset>';
}
function goalFields(g, work){
  return '<div class="two"><label class="f"><span>Price (' + esc(BC()) + ')</span><input name="price" type="number" min="0.01" step="any" required value="' + (g.price || '') + '"></label><label class="f"><span>Already saved for it</span><input name="saved" type="number" min="0" step="any" placeholder="0" value="' + (g.saved || '') + '"></label></div>' +
    '<div class="two"><label class="f"><span>In how many months?</span><input name="months" type="number" min="1" max="120" required value="' + (g.months || life(work).months) + '"></label><label class="f"><span>What do you save up?</span><select name="upfront">' + opts([['100', 'The whole price'], ...((work || (year.answers || {}).work) === 'student' ? [['50', 'Half, my family pays the rest']] : [['50', 'Half, the rest as a loan'], ['30', '30% down payment'], ['20', '20% down payment']])], String(g.upfront || 100)) + '</select></label></div>';
}
const readGoal = f => ({ price: +f.price.value, saved: +f.saved.value || 0, months: +f.months.value, upfront: +f.upfront.value });

// first holds answers to start with, such as a goal from "Can I buy it?".
async function openQuiz(first = {}){
  const who = user;
  try { const d = await api('/api/year'); if (user !== who) return; year = d } catch(e){ if (user) toast(e.message); return } // the income may have changed
  const m = $('#modal'), a = { vacations: [], trip: 'comfortable', goal: null, income: year.income || '', ...year.answers, ...first }, again = !!year.answers;
  const said = {}; // answers about habits by question, kept while going back and forth
  let at = 0, steps = [
    { html: () => choices('work', a) + (year.income_sources > 1
        ? '<p class="fine">About ' + money({}, year.income) + ' comes in each month, from the incomes on your home page.</p>'
        : '<div id="qI" class="pop"><label class="f"><span class="big"></span><input name="income" type="number" min="0.01" step="any" required value="' + a.income + '"></label><p class="fine"></p><label class="row qcur"><span class="fine">In</span><select name="cur" aria-label="Your currency">' + [...new Set([BC(), ...Object.keys(CURS)])].map(x => '<option value="' + esc(x) + '"' + (x === BC() ? ' selected' : '') + '>' + esc(x) + ' ' + (CURS[x] ? CURS[x].name : '') + '</option>').join('') + '</select></label></div>'),
      after: f => {
        const box = $('#qI'); if (!box) return;
        const fit = () => { // the question about money speaks of a salary, pocket money or a pension
          const l = LIVES[f.work.value]; box.hidden = f.income.disabled = !l; if (!l) return;
          const eg = local(...l.eg); box.querySelector('.big').textContent = l.ask + ' (' + BC() + ')'; box.querySelector('.fine').textContent = l.hint; f.income.placeholder = eg ? 'For example ' + eg : '';
        };
        // Another currency: saved straight away, so the plan and its examples are in it.
        f.cur.onchange = async () => {
          try { acct = await api('/api/account', 'PUT', { currency: f.cur.value, rates: {} }); fit() } catch(e){ if (user) { toast(e.message); f.cur.value = BC() } }
        };
        f.querySelectorAll('[name=work]').forEach(x => x.onchange = () => { fit(); box.classList.remove('pop'); void box.offsetWidth; box.classList.add('pop'); if (pointed) f.income.focus() }); fit();
      },
      read: f => { a.work = f.work.value; if (f.income) a.income = f.income.value } },
    { html: () => '<fieldset class="quiz months"><legend>' + life(a.work).off + '</legend><p class="fine">' + life(a.work).offHint + ' Choose up to 4 months. They get a bigger budget and the others a smaller one. Choose none if you stay at home. <b id="qV" role="status"></b></p><div>' + MONTHS.map((t, n) => '<label class="pick"><input type="checkbox" name="vacation" value="' + (n + 1) + '"' + (a.vacations.includes(n + 1) ? ' checked' : '') + '><span>' + t + '</span></label>').join('') + '</div></fieldset>' + choices('trip', a),
      after: f => {
        const l = [...f.querySelectorAll('[name=vacation]')], count = () => { const n = l.filter(x => x.checked).length; $('#qV').textContent = n ? n + ' of 4 chosen.' : ''; l.forEach(x => x.disabled = n >= 4 && !x.checked) };
        l.forEach(x => x.onchange = count); count();
      },
      read: f => {
        a.vacations = [...f.querySelectorAll('[name=vacation]:checked')].map(x => +x.value); a.trip = f.trip.value;
        if (a.vacations.length > 4) return 'Choose 4 vacation months at most.';
      } },
    { html: () => '<fieldset class="quiz"><legend>' + (goals.length ? 'Do you want to save for anything else?' : 'Is there something big you want to buy?') + '</legend><p class="fine">Your plan then puts money aside for it. ' + (goals.length ? 'You have ' + goals.length + ' savings goal' + (goals.length > 1 ? 's' : '') + ' already, so leave this empty if that’s all.' : 'You can leave this empty.') + '</p><div class="ideas">' + life(a.work).buy.map(x => '<button type="button" class="btn ghost sm" data-idea="' + esc(x) + '">' + esc(x) + '</button>').join('') + '</div><label class="f"><span>What is it?</span><input name="what" maxlength="100" placeholder="' + esc(life(a.work).buy[0]) + '" value="' + esc(a.goal ? a.goal.name : '') + '"></label><div id="qG">' + goalFields(a.goal || {}, a.work) + '<p class="live" id="qL" role="status"></p></div></fieldset>',
      after: f => { const show = () => { const off = !f.what.value.trim(); $('#qG').hidden = off; $('#qG').querySelectorAll('input,select').forEach(x => x.disabled = off); sum() };
        const sum = () => { // what it takes each month, while typing
          const g = readGoal(f), each = Math.max(0, g.price * g.upfront / 100 - g.saved) / (g.months || 1), part = Math.round(each / a.income * 100);
          $('#qL').textContent = !g.price ? '' : 'That is about ' + about(each) + ' a month' + (a.income > 0 ? part > 100 ? ', more than your ' + life(a.work).pay + '. Try more months.' : ', ' + part + '% of your ' + life(a.work).pay + (part > 50 ? '. That’s a lot, so try more months.' : '.') : '.');
        };
        f.what.oninput = show; $('#qG').oninput = sum; show();
        f.querySelectorAll('[data-idea]').forEach(b => b.onclick = () => { f.what.value = b.dataset.idea; if (!+f.price.value && priceOf(b.dataset.idea)) f.price.value = priceOf(b.dataset.idea); show(); f.price.focus() });
      },
      read: f => { a.goal = f.what.value.trim() ? { name: f.what.value.trim(), ...readGoal(f) } : null } }
  ];
  const replies = () => steps.filter(s => s.q).map(s => ({ question: s.q.id, choice: +said[s.q.id] }));
  const habit = q => ({ q, html: () => choices(q.id, said, [q.text, q.options.map((t, n) => [String(n), t])]) + (q.personal ? '<p class="fine">Picked for you from what Budget Buddy knows about you.</p>' : ''), read: f => { said[q.id] = f[q.id].value },
    after: f => f.querySelectorAll('.pick input').forEach(x => x.onclick = () => { if (pointed) setTimeout(() => { if (f.isConnected && x.checked) f.requestSubmit() }, 260) }) }); // a tap is enough to go on
  // Fetches the next question. Later ones depend on the answer just given, so they are dropped.
  const follow = async () => {
    const done = steps.slice(0, at + 1), end = steps.slice(-2); steps = [...done, ...end];
    const d = await api('/api/year/question', 'POST', { work: a.work, income: +a.income || null, replies: replies() });
    if (d.question) steps = [...done, habit(d.question), ...end];
  };
  const close = () => { m.hidden = true; m.innerHTML = ''; draw() };
  let from = 0;
  const show = () => {
    const back = at < from; from = at;
    const s = steps[at], last = at === steps.length - 1, share = last ? 1 : at === steps.length - 2 ? .88 : (at + 1) / 9; // how many there will be isn't known yet
    m.hidden = false; m.onclick = null; // a click beside it must not throw the answers away
    m.innerHTML = '<form class="sheet cam step' + (back ? ' back' : '') + '" role="dialog" aria-modal="true" aria-label="Plan your year"><div class="row" style="justify-content:space-between;margin-bottom:8px"><h2 style="margin:0">Plan your year</h2><span class="fine" role="status">Question ' + (at + 1) + (last ? ', the last one' : '') + '</span></div><div class="btrack" aria-hidden="true" style="height:8px;margin-bottom:16px"><i style="width:' + share * 100 + '%"></i></div>' +
      (at || again ? '' : '<p style="margin:0 0 14px"><b>Hi ' + esc(firstName()) + '!</b> A few quick questions, so that your budget and Buddy fit the way you live. Buddy uses your answers, and Buddy runs on Google Gemini. The quiz also learns from everyone’s answers together, without names.</p>') + s.html() +
      '<div class="row" style="margin:18px 0 0">' + (at ? '<button type="button" class="btn ghost" id="qB">Back</button>' : '') + '<button class="btn" id="qN">' + (last ? 'Make my plan' : 'Next') + '</button><button type="button" class="link" id="qX" style="margin-left:auto">' + (again ? 'Cancel' : 'Skip') + '</button></div></form>';
    const f = m.firstChild; if (s.after) s.after(f);
    (f.querySelector('input:checked') || f.querySelector('input')).focus();
    if (at) $('#qB').onclick = () => { if (!s.q || f[s.q.id].value) s.read(f); at--; show() };
    $('#qX').onclick = () => {
      if (!again) { year.skipped = true; api('/api/year/skip', 'POST').catch(() => {}) }
      close(); if (!again) toast('You can plan your year any time on the Year page.');
    };
    f.onsubmit = async e => {
      e.preventDefault(); if ($('#qN').disabled) return;
      const wrong = s.read(f); if (wrong) { toast(wrong); return }
      $('#qN').disabled = true;
      if (!last) {
        try { if (!at || s.q) await follow() } catch(err){ if (user && f.isConnected) { $('#qN').disabled = false; toast(err.message) } return }
        if (user && f.isConnected) { at++; show() }
        return;
      }
      const { work, vacations, trip, goal, income } = a;
      try {
        await api('/api/year', 'PUT', { work, replies: replies(), vacations, trip, goal, income: year.income_sources > 1 ? null : +income });
        await load(); if (!user) return;
        reveal();
      } catch(err){ if (user && $('#qN')) { $('#qN').disabled = false; toast(err.message) } }
    };
  };
  show();
}

// The result of the quiz, before the plan itself.
function mixBars(p){
  return '<div class="bars mix" style="margin-top:14px">' + p.mix.map(x => '<div class="brow"><span>' + esc(x.name.replace('The ', '')) + '</span><div class="btrack" aria-hidden="true"><i style="width:' + x.percent + '%"></i></div><span class="num">' + x.percent + '%</span></div>').join('') + '</div>';
}
function reveal(){
  const m = $('#modal'), p = year.personality, trips = year.months.filter(x => x.vacation).length, g = year.goals.find(x => x.ready);
  const done = () => { m.hidden = true; m.innerHTML = ''; go('year') };
  m.hidden = false;
  m.innerHTML = '<div class="sheet cam step reveal" role="dialog" aria-modal="true" aria-label="Your result"><div class="face" aria-hidden="true">' + { planner: '🧭', balancer: '⚖️', free: '🎈' }[p.kind] + '</div><p class="fine">You are most like</p><h2>' + esc(p.name) + '</h2><p style="margin:0">' + esc(p.text) + '</p>' + mixBars(p) +
    '<p class="lead">' + (year.saved_in_total > 0 ? 'Your plan saves about <b>' + about(year.saved_in_total) + '</b> in a year' : 'Your year is planned') + (trips ? ', with extra for ' + (trips > 1 ? trips + ' vacation months' : 'your vacation') : '') + '.' + (g ? ' ' + esc(g.name) + ' is in reach by <b>' + monthName(g.ready, { month: 'long', year: 'numeric' }) + '</b>.' : '') + '</p><button type="button" class="btn wide" id="rGo">See my year</button></div>';
  m.onclick = e => { if (e.target === m) done() }; $('#rGo').onclick = done; $('#rGo').focus();
}

/* ---------- the page ---------- */
// This month's part of the plan, for the home page.
function yearStrip(d){
  const x = year.answers && year.months.find(m => m.month === d.month); if (!x) return '';
  const lim = x.to_spend ?? x.budget, over = d.spent > lim, pct = Math.max(0, Math.min(100, d.spent / lim * 100));
  return '<div class="sect"><div class="row" style="justify-content:space-between;margin-bottom:8px"><h2 style="margin:0">' + (x.vacation ? 'Vacation month in your year plan' : 'This month in your year plan') + '</h2><button class="btn ghost sm" id="oYear">See your year</button></div><div class="btrack" role="progressbar" aria-label="Budget of this month used" aria-valuenow="' + Math.round(pct) + '"><i style="width:' + pct + '%' + (over ? ';background:var(--bad)' : pct >= 80 ? ';background:var(--warn)' : '') + '"></i></div><p class="fine" style="margin-top:4px">' + money({}, d.spent) + ' spent of ' + money({}, lim) + ', ' + (over ? 'over by ' + money({}, d.spent - lim) + (year.carry_over ? ', which comes off the next months' : '') : money({}, lim - d.spent) + ' left') + (x.taken_off ? '. ' + money({}, x.taken_off) + ' less than planned, because an earlier month went over' : '') + '</p></div>';
}
function yearPlan(){
  const y = year, p = y.personality, top = Math.max(...y.months.flatMap(m => [m.budget, m.spent || 0])), trips = y.months.filter(m => m.vacation), other = y.months.filter(m => !m.vacation);
  const usual = l => new Set(l.map(m => m.budget)).size === 1 ? about(l[0].budget) : 'about ' + about(l.reduce((a, m) => a + m.budget, 0) / l.length);
  let h = '<div class="row" style="justify-content:space-between"><h2 style="margin:0">Your year, ' + monthName(y.months[0].month) + ' to ' + monthName(y.months[11].month) + '</h2><button class="btn ghost sm" id="yQ">Take the quiz again</button></div>';
  if (y.ended) h += '<div class="note">This plan has ended. Take the quiz again to plan the next 12 months.</div>';
  h += '<div class="bill" style="display:block;margin-bottom:18px"><b>' + esc(p.name) + '</b><span>' + esc(p.text) + '</span><ul class="out" style="margin-top:8px">' + y.tips.map(t => '<li class="good">' + esc(t) + '</li>').join('') + '</ul>' + mixBars(p) + '<p class="fine" style="margin-top:10px">An estimate from your ' + p.answers + ' answers' + (p.seen.length ? ' and your last months. ' + esc(p.seen.join('. ')) + '.' : '. It follows your real spending once you have added receipts for a few months.') + '</p></div>' +
    '<div class="stats"><div class="stat"><small>Income in the year</small><div class="mono">' + about(y.income_in_total) + '</div></div><div class="stat"><small>To spend</small><div class="mono">' + about(y.budget_in_total) + '</div></div><div class="stat ' + (y.saved_in_total < 0 ? 'bad' : 'good') + '"><small>' + (y.saved_in_total < 0 ? 'Short by' : 'Saved at the end') + '</small><div class="mono">' + about(Math.abs(y.saved_in_total)) + '</div></div></div>';
  if (trips.length && other.length) h += '<p class="lead" style="margin:0 0 14px">You can spend <b>' + usual(trips) + '</b> in a vacation month and <b>' + usual(other) + '</b> in the others, bills included.</p>';
  if (y.short) h += '<div class="note">By ' + monthName(y.short.month) + ' this plan needs ' + about(y.short.amount) + ' more than has come in by then. Use earlier savings, or lower a budget before that.</div>';
  if (y.goals.length) h += '<div class="sect" style="margin:0 0 22px"><h2>What you are saving for</h2><div class="stack" style="margin-top:10px">' + y.goals.map(g => '<div class="bill"><div><b>' + esc(g.name) + '</b><span class="fine">' + (g.ready ? 'If you keep to the plan, you have the ' + about(g.target) + ' in ' + monthName(g.ready, { month: 'long', year: 'numeric' }) : about(g.missing_at_the_end) + ' of ' + about(g.target) + ' is still missing when this plan ends') + (g.due ? '. Wanted by ' + monthName(g.due.slice(0, 7)) : '') + '.</span></div><span class="tag ' + (g.late ? 'rev' : 'ok') + '">' + (g.late ? 'Later than you want' : g.ready ? 'In reach' : 'On the way') + '</span></div>').join('') + '</div></div>';
  h += '<h2>Month by month</h2><p class="fine">The most to spend in each month. Change any amount to see what it does to your savings.' + (y.carry_over ? ' Going over in one month takes the difference off the next ones, at most 30% of each (you can turn this off on the Budgets page).' : '') + '</p>';
  if (y.not_taken_off > 0) h += '<div class="note">' + about(y.not_taken_off) + ' of what went over doesn’t fit in the rest of this plan, so it comes out of your savings.</div>';
  h += '<div class="year">' + y.months.map((m, n) => {
    const past = m.month < y.this_month, lim = m.to_spend ?? m.budget, over = m.spent > lim, pct = v => Math.max(0, v) / top * 100, before = y.months[n - 1];
    const why = m.taken_off ? '<span class="carry"><span aria-hidden="true">↘</span> ' + about(m.taken_off) + ' less, because ' + (before && before.over ? monthName(before.month, { month: 'long' }) : 'an earlier month') + ' went over. </span>' : '';
    return '<div class="ym' + (m.month === y.this_month ? ' now' : '') + '"><div><b>' + monthName(m.month) + '</b>' + (m.vacation ? ' <span class="tag rev">Vacation</span>' : '') + '</div><input type="number" min="0.01" step="any" data-m="' + m.month + '" value="' + m.budget + '" aria-label="Budget for ' + monthName(m.month) + '"' + (past ? ' disabled' : '') + '><div class="yb" aria-hidden="true"><span class="yline"><i' + (m.vacation ? ' class="trip"' : '') + ' style="width:' + pct(lim) + '%"></i>' + (m.taken_off ? '<s style="width:' + pct(m.taken_off) + '%"></s>' : '') + '</span>' + (m.spent ? '<u style="width:' + pct(m.spent) + '%' + (over ? ';background:var(--bad)' : '') + '"></u>' : '') + '</div><span class="fine">' + why + (m.spent == null ? (m.saving < 0 ? 'Uses ' + about(-m.saving) + ' of your savings' : 'Saves ' + about(m.saving)) : 'Spent ' + about(m.spent) + ' of ' + about(lim) + (over ? ', over by ' + about(m.spent - lim) : ', ' + about(lim - m.spent) + ' left')) + '. Saved by then: ' + (m.saved_by_then < 0 ? '−' : '') + about(Math.abs(m.saved_by_then)) + '</span></div>';
  }).join('') + '</div>';
  return h;
}
function calcResult(){
  const r = calc && calc.result; if (!r) return '';
  const span = n => n === 1 ? '1 month' : n < 24 ? n + ' months' : 'about ' + (n / 12).toFixed(1).replace('.0', '') + ' years';
  const text = r.save_in_total <= 0 ? 'You have already saved enough for it.'
    : r.answer === 'yes' ? 'Yes. Save <b>' + about(r.per_month) + ' a month</b> and ' + (r.rest_to_borrow ? 'you have the down payment' : 'you can buy it') + ' in ' + span(r.months) + '.'
    : r.answer === 'tight' ? 'It’s possible, but tight. You would save <b>' + about(r.per_month) + ' a month</b> for ' + span(r.months) + '.'
    : 'Not in ' + span(r.months) + '. You would need to save <b>' + about(r.per_month) + ' a month</b>, and you can put aside about ' + about(r.can_save_per_month) + '.';
  return '<div class="bill" style="display:block;margin-top:14px"><div class="row" style="justify-content:space-between;margin-bottom:6px"><b>' + esc(calc.what) + '</b><span class="tag ' + ({ yes: 'ok', tight: 'rev', no: 'dup' })[r.answer] + '">' + ({ yes: 'You can do it', tight: 'Tight', no: 'Not in this time' })[r.answer] + '</span></div><p style="margin:0">' + text + '</p><ul class="out" style="margin-top:8px">' +
    (r.save_in_total > 0 ? '<li>That is ' + r.percent_of_salary + '% of your ' + life().pay + '.</li>' : '') +
    (r.answer === 'no' && r.possible_in_months ? '<li>At ' + about(r.can_save_per_month) + ' a month it takes ' + span(r.possible_in_months) + '.</li>' : '') +
    (r.highest_price_in_time > 0 ? '<li>In ' + span(r.months) + ' you could save ' + (r.rest_to_borrow ? 'this down payment for a price of up to about ' : 'up to a price of about ') + about(r.highest_price_in_time) + '.</li>' : '') +
    (r.rest_to_borrow ? '<li>You would borrow the other ' + about(r.rest_to_borrow) + '. Its monthly payments and interest aren’t counted here.</li>' : '') +
    '</ul><p class="fine" style="margin-top:8px">Keeps at least half your ' + life().pay + ' for living' + (r.monthly_bills ? ', including ' + about(r.monthly_bills) + ' of monthly bills' : '') + (r.other_goals_per_month ? ', and sets ' + about(r.other_goals_per_month) + ' a month aside for your other goals' : '') + '. An estimate, not financial advice.</p>' +
    (r.save_in_total > 0 ? '<button type="button" class="btn sm" id="kG" style="margin-top:12px">Make it my goal</button>' : '') + '</div>';
}
function drawYear(){
  const c = $('#content'), k = calc || { salary: year.income || '' };
  c.innerHTML = (year.answers ? yearPlan() : '<h2>Plan your year</h2><div class="bill"><div><b>Get a budget for every month</b><span class="fine">Answer a few short questions, picked for you as you go. Vacation months get a bigger budget, the others a smaller one, and you see when you can buy what you are saving for.</span></div><span></span><div class="acts"><button class="btn sm" id="yQ">Start the quiz</button></div></div>') +
    '<div class="dots" style="margin:26px 0 18px"></div><h2>Can I buy it?</h2><p class="fine">Fill in your ' + life().pay + ' and what you want, to see what to save each month.</p><form id="kF"><div class="two"><label class="f"><span>What do you want to buy?</span><input name="what" required maxlength="100" placeholder="' + esc(life().buy[0]) + '" list="kI" autocomplete="off" value="' + esc(k.what || '') + '"><datalist id="kI">' + life().buy.map(x => '<option value="' + esc(x) + '">').join('') + '</datalist></label><label class="f"><span>Your monthly ' + life().pay + ' (' + esc(BC()) + ')</span><input name="salary" type="number" min="0.01" step="any" required value="' + k.salary + '"></label></div>' + goalFields(k) + '<button class="btn">Work it out</button></form><div id="kR" role="status">' + calcResult() + '</div>';
  $('#yQ').onclick = () => openQuiz();
  c.querySelectorAll('[data-m]').forEach(el => el.onchange = async () => {
    const v = Math.round(el.value * 100) / 100; if (!(v > 0)) { drawYear(); return }
    try { const d = await api('/api/year/months', 'PUT', { month: el.dataset.m, budget: v }); if (!user) return; year = d; if (view === 'year') drawYear() }
    catch(e){ if (user) toast('Not saved. ' + e.message) }
  });
  // An idea from the list starts with a rough price in the user's currency.
  $('#kF').what.addEventListener('change', e => { const f = e.target.form, p = priceOf(f.what.value); if (p && !+f.price.value) f.price.value = p });
  const f = $('#kF'), wire = () => {
    const b = $('#kG'); if (!b) return;
    b.onclick = async () => {
      const goal = { name: calc.what, price: calc.price, saved: calc.saved, months: calc.months, upfront: calc.upfront };
      if (!year.answers) { openQuiz({ goal, income: year.income || calc.salary }); return }
      if (!confirm('Add ' + goal.name + ' to your goals and work out your year again? Months you changed yourself are set anew.')) return;
      b.disabled = true;
      try { await api('/api/year', 'PUT', { ...year.answers, goal }); calc = null; await load(); if (user) { draw(); scrollTo(0, 0); toast(goal.name + ' is now one of your goals.') } }
      catch(e){ if (user) { b.disabled = false; toast(e.message) } }
    };
  };
  wire();
  f.onsubmit = async e => {
    e.preventDefault(); const b = f.querySelector('button'), ask = { salary: +f.salary.value, ...readGoal(f) }, what = f.what.value.trim(); b.disabled = true;
    try { const result = await api('/api/year/afford', 'POST', ask); if (!user) return; calc = { what, ...ask, result }; if (f.isConnected) { $('#kR').innerHTML = calcResult(); wire() } }
    catch(err){ if (user) toast(err.message) }
    b.disabled = false;
  };
}
