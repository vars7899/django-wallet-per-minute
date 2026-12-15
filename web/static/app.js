'use strict';
// Demo console for the billing API. Plain JS, no build step. The user and the provider sit side by side,
// and the page also plays the payment gateway; every action is a call to the real API. The bar at the
// bottom runs the brief's scenarios on fresh accounts and shows every request as it happens.

const CFG = JSON.parse(document.getElementById('demo-config').textContent);
const M = CFG.billingMinuteSeconds;
const MIN = CFG.minStartMinutes;
const ROLES = ['USER', 'PROVIDER'];
const DEMO = { USER: ['asha', 'ravi'], PROVIDER: ['dr_rao', 'meera'] };
const DEMO_PASSWORD = 'demo-pass-123';
const CHECK_PROVIDER = 'dr_check';
const CHECK_RATE = 50;
const TOP_UPS = [100, 290, 500, 1000];
const STEPS = ['unassigned', 'assigned', 'accepted_by_provider', 'in_progress', 'completed'];
const FINAL = ['completed', 'cancelled'];
const LABEL = {
  unassigned: 'Unassigned', assigned: 'Assigned', accepted_by_provider: 'Accepted', in_progress: 'In progress',
  completed: 'Completed', cancelled: 'Cancelled', pending: 'Pending', success: 'Paid', failed: 'Failed',
};
const PILL = {
  unassigned: 'gray', assigned: 'blue', accepted_by_provider: 'violet', in_progress: 'green',
  completed: 'gray', cancelled: 'red', pending: 'amber', success: 'green', failed: 'red',
};
const ACTIONS = { USER: ['assign', 'start', 'end', 'cancel', 'bill'], PROVIDER: ['accept', 'decline', 'end', 'cancel', 'bill'] };
const TARGET = { assign: 'assigned', decline: 'unassigned', accept: 'accepted_by_provider', start: 'in_progress', end: 'completed', cancel: 'cancelled' };
const NAME = { assign: 'Assign', accept: 'Accept', decline: 'Decline', start: 'Start session', end: 'End session', cancel: 'Cancel', bill: 'Bill now' };
const STYLE = { assign: 'primary', accept: 'primary', start: 'primary', end: 'danger', decline: '', cancel: '', bill: '' };

const ICONS = {
  chevron: '<path d="m6 9 6 6 6-6"/>',
};

const $ = (sel, root = document) => root.querySelector(sel);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const money = v => inr.format(Number(v || 0));
const clock = secs => {
  const s = Math.max(0, Math.floor(secs)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return (h ? `${h}:${String(m).padStart(2, '0')}` : `${m}`) + ':' + String(x).padStart(2, '0');
};
const duration = secs => (secs < 100 ? `${Math.round(secs)} s` : `${Math.round(secs / 60)} min`);
const timeOf = iso => (iso ? new Date(iso).toLocaleTimeString([], { hour12: false }) : '');
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const icon = (name, cls = '') => `<svg class="i ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;
const pill = (color, text, extra = '') => `<span class="pill p-${color} ${extra}">${text}</span>`;
const avatar = (name, size = '') => (name
  ? `<span class="avatar ${size}" aria-hidden="true">${esc(name[0].toUpperCase())}</span>`
  : `<span class="avatar a-none ${size}" aria-hidden="true">?</span>`);

const panes = Object.fromEntries(ROLES.map(role => [role, {
  role, token: localStorage.getItem(`token:${role}`), me: null, authMode: 'login', lastBalance: null,
  wallet: null, recharges: [], sessions: [], providers: [], providersAt: 0, offset: 0, sig: {}, loading: false, again: false,
  get el() { return document.getElementById(`side-${role}`); },
}]));
let publicProviders = [];
const openDetails = new Set();
const billing = new Map(); // session id -> earliest time to auto-bill it again
let showAll = false;
let logCount = 0;

// API

async function api(pane, method, path, body, { quiet = false, headers = {} } = {}) {
  const h = { 'Content-Type': 'application/json', ...headers };
  if (pane?.token) h.Authorization = `Token ${pane.token}`;
  let res;
  try {
    res = await fetch(path, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (err) {
    toast(`Network error: ${err.message}`, 'bad');
    throw err;
  }
  const data = await res.json().catch(() => null);
  if (method !== 'GET' && !quiet) {
    const tone = pane ? (pane.role === 'USER' ? 'u' : 'p') : 'g';
    log(pane ? pane.me?.username || pane.role.toLowerCase() : 'gateway', tone, method, path, res.status, data);
  }
  if (res.status === 401 && pane?.token) signOut(pane);
  if (!res.ok) {
    const err = new Error(describe(data, res.status));
    Object.assign(err, { status: res.status, data });
    throw err;
  }
  return data;
}

function describe(data, status) {
  if (!data) return `HTTP ${status}`;
  if (data.detail) return `${status} · ${data.code ? data.code + ': ' : ''}${data.detail}`;
  return `${status} · ` + Object.entries(data).map(([k, v]) => `${k}: ${[].concat(v).join(' ')}`).join(' · ');
}

// Auth

function adopt(pane, res) {
  Object.assign(pane, { token: res.token, me: res.user, wallet: null, recharges: [], sessions: [], providersAt: 0, lastBalance: null, authMode: 'login' });
  localStorage.setItem(`token:${pane.role}`, res.token);
  layout(pane);
  refresh(pane);
}

async function signIn(pane, form) {
  const register = pane.authMode === 'register' && !form.demo;
  const body = { username: form.username, password: form.password };
  if (register) Object.assign(body, { role: pane.role, rate_per_minute: form.rate_per_minute || null });
  try {
    const res = await api(null, 'POST', register ? '/api/auth/register/' : '/api/auth/login/', body, { quiet: true });
    if (res.user.role !== pane.role) {
      toast(`${res.user.username} is a ${res.user.role.toLowerCase()} account. Use the ${res.user.role.toLowerCase()} sign-in.`, 'bad');
      return false;
    }
    adopt(pane, res);
    return true;
  } catch (err) {
    toast(err.status === 401 && form.demo ? 'Demo accounts are missing. Run: python manage.py seed_demo' : err.message, 'bad');
    return false;
  }
}

function signOut(pane) {
  localStorage.removeItem(`token:${pane.role}`);
  Object.assign(pane, { token: null, me: null, wallet: null, recharges: [], sessions: [] });
  layout(pane);
}

async function quickstart() {
  if (await signIn(panes.USER, { username: 'asha', password: DEMO_PASSWORD, demo: true })) {
    await signIn(panes.PROVIDER, { username: 'dr_rao', password: DEMO_PASSWORD, demo: true });
  }
}

// Data

async function loadPublicProviders() {
  try { publicProviders = (await api(null, 'GET', '/api/providers/')).results; } catch { publicProviders = []; }
}

async function refresh(pane) {
  if (!pane.token || !pane.me) return;
  if (pane.loading) { pane.again = true; return; }
  pane.loading = true;
  const token = pane.token;
  try {
    const isUser = pane.role === 'USER';
    const [wallet, recharges, sessions, providers] = await Promise.all([
      isUser ? api(pane, 'GET', '/api/wallet/') : null,
      isUser ? api(pane, 'GET', '/api/wallet/recharges/') : null,
      api(pane, 'GET', '/api/sessions/'),
      isUser && Date.now() - pane.providersAt > 15000 ? api(pane, 'GET', '/api/providers/') : null,
    ]);
    if (pane.token !== token) return; // switched account meanwhile: this data belongs to the old one
    if (providers) Object.assign(pane, { providers: providers.results, providersAt: Date.now() });
    Object.assign(pane, { wallet, recharges: recharges ? recharges.results : [], sessions: sessions.results });
    if (pane.sessions.length) pane.offset = Date.parse(pane.sessions[0].server_time) - Date.now();
    renderDynamic(pane);
  } catch { /* already reported */ } finally {
    pane.loading = false;
    if (pane.again) { pane.again = false; refresh(pane); }
  }
}

const refreshAll = () => Promise.all(ROLES.map(r => refresh(panes[r])));

// Actions

async function act(pane, id, action, providerId) {
  try {
    const s = await api(pane, 'POST', `/api/sessions/${id}/${action}/`, action === 'assign' ? { provider: providerId } : {});
    if (s.ended_by === 'system') toast(`Session #${s.id} ended by the system: insufficient balance.`, 'warn');
    else if (action === 'bill') toast(`Billed up to minute ${s.billed_minutes} (${money(s.amount_billed)}). Billing again charges nothing new.`, 'info');
    else toast(`Session #${s.id} is now ${LABEL[s.status].toLowerCase()}.`, 'ok');
  } catch (err) {
    toast(err.message, 'bad');
  }
  await refreshAll();
}

async function book(pane, providerId) {
  try {
    const s = await api(pane, 'POST', '/api/sessions/', providerId ? { provider: providerId } : {});
    toast(s.provider ? `Session #${s.id} sent to ${s.provider}. It shows up in their requests.` : `Session #${s.id} created. Pick a provider to assign it.`, 'ok');
  } catch (err) {
    toast(err.message, 'bad');
  }
  await refreshAll();
}

async function recharge(pane, amount) {
  try {
    const r = await api(pane, 'POST', '/api/wallet/recharges/', { amount });
    toast(`${money(r.amount)} recharge is pending until the gateway calls back: press Pay or Fail.`, 'info');
  } catch (err) {
    toast(err.message, 'bad');
  }
  await refreshAll();
}

const pay = (reference, status) => api(null, 'POST', '/api/wallet/recharges/callback/', { reference, status }, { headers: { 'X-Webhook-Secret': CFG.webhookSecret } });

async function gateway(reference, status) {
  try {
    const r = await pay(reference, status);
    if (status === 'failed') toast('Payment failed. Nothing was credited.', 'info');
    else if (r.credited) toast(`Payment succeeded: ${money(r.amount)} credited.`, 'ok');
    else toast(`Callback #${r.callback_count} was a duplicate. The wallet was credited only once.`, 'info');
  } catch (err) {
    toast(err.message, 'bad');
  }
  await refreshAll();
}

async function saveRate(pane, rate) {
  const token = pane.token;
  try {
    const me = await api(pane, 'PATCH', '/api/auth/me/', { rate_per_minute: rate });
    if (pane.token !== token) return; // switched account while saving
    pane.me = me;
    panes.USER.providersAt = 0;
    renderSide(pane);
    toast(`New rate ${money(me.rate_per_minute)}/min. It applies to sessions that start from now; running sessions keep their rate.`, 'ok');
  } catch (err) {
    toast(err.message, 'bad');
  }
  await refreshAll();
}

// Charge each minute right after it starts, the way a scheduler calling the billing endpoint would.
async function autoBill() {
  if (!$('#auto-bill').checked) return;
  const pane = panes.USER.me ? panes.USER : panes.PROVIDER.me ? panes.PROVIDER : null;
  if (!pane) return;
  for (const s of pane.sessions) {
    if (s.status !== 'in_progress' || (billing.get(s.id) || 0) > Date.now()) continue;
    const elapsed = (Date.now() + pane.offset - Date.parse(s.started_at)) / 1000;
    if (elapsed < s.billed_minutes * M + 0.2) continue; // the running minute is already paid
    billing.set(s.id, Date.now() + 1000);
    try {
      const after = await api(pane, 'POST', `/api/sessions/${s.id}/bill/`, {}, { quiet: true });
      if (after.billed_minutes !== s.billed_minutes || after.status !== s.status) {
        log('auto-billing', 'a', 'POST', `/api/sessions/${s.id}/bill/`, 200, after);
        if (after.status === 'completed' && !run.active) {
          toast(`Session #${s.id} ended by the system: the wallet can't cover minute ${after.billed_minutes + 1}.`, 'warn');
        }
        await refreshAll();
      }
    } catch { /* already reported */ }
  }
}

// Brief checks: each scenario runs on a fresh user, step by step, on both halves

const run = { active: null, stop: false, state: {} };
class Stopped extends Error {}
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function wait(ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    if (run.stop) throw new Stopped();
    await sleep(Math.min(200, until - Date.now()));
  }
  if (run.stop) throw new Stopped();
}
const beat = async () => { await refreshAll(); await wait(650); }; // give the viewer time to see each step
const say = text => note('info', text);
function expectThat(ok, text) {
  note(ok ? 'pass' : 'fail', text);
  if (!ok) throw new Error(text);
}
const as = (role, method, path, body) => api(panes[role], method, path, body);

async function refused(role, method, path, status, code, label) {
  try {
    await as(role, method, path, {});
  } catch (err) {
    if (!err.status) throw err;
    expectThat(err.status === status && err.data?.code === code, `${label}: refused with ${err.status} ${err.data?.code || ''}`.trim());
    return;
  }
  expectThat(false, `${label}: expected ${status} ${code}, but the API accepted it`);
}

async function balanceIs(amount, text) {
  const w = await as('USER', 'GET', '/api/wallet/');
  expectThat(Number(w.balance) === amount, `${text}: wallet at ${money(w.balance)}`);
}

async function setup(n, amount) {
  const tag = Math.random().toString(36).slice(2, 6);
  const u = await api(null, 'POST', '/api/auth/register/', { username: `check${n}_${tag}`, password: DEMO_PASSWORD, role: 'USER' }, { quiet: true });
  let p;
  try {
    p = await api(null, 'POST', '/api/auth/login/', { username: CHECK_PROVIDER, password: DEMO_PASSWORD }, { quiet: true });
  } catch {
    p = await api(null, 'POST', '/api/auth/register/', { username: CHECK_PROVIDER, password: DEMO_PASSWORD, role: 'PROVIDER', rate_per_minute: CHECK_RATE }, { quiet: true });
  }
  if (p.user.role !== 'PROVIDER') throw new Error(`${CHECK_PROVIDER} exists but is not a provider`);
  adopt(panes.USER, u);
  if (panes.PROVIDER.me?.username !== CHECK_PROVIDER) adopt(panes.PROVIDER, p);
  if (Number(p.user.rate_per_minute) !== CHECK_RATE) {
    panes.PROVIDER.me = await as('PROVIDER', 'PATCH', '/api/auth/me/', { rate_per_minute: CHECK_RATE });
    renderSide(panes.PROVIDER);
  }
  say(`New user ${u.user.username} on the left, provider ${CHECK_PROVIDER} at ${money(CHECK_RATE)}/min on the right`);
  if (amount) {
    const r = await as('USER', 'POST', '/api/wallet/recharges/', { amount });
    const paid = await pay(r.reference, 'success');
    expectThat(paid.credited, `Recharged ${money(amount)}: pending, then credited by the gateway's success callback`);
  }
  await beat();
  return p.user.id;
}

async function bookAndAccept(providerId) {
  const s = await as('USER', 'POST', '/api/sessions/', { provider: providerId });
  expectThat(s.status === 'assigned', `User booked ${CHECK_PROVIDER}: session #${s.id} is assigned`);
  await beat();
  const a = await as('PROVIDER', 'POST', `/api/sessions/${s.id}/accept/`);
  expectThat(a.status === 'accepted_by_provider', `Provider accepted #${s.id}`);
  await beat();
  return a;
}

async function startIt(s) {
  const st = await as('USER', 'POST', `/api/sessions/${s.id}/start/`);
  expectThat(st.status === 'in_progress' && st.billed_minutes === 1 && Number(st.amount_billed) === CHECK_RATE,
    `User started #${s.id}: rate fixed at ${money(st.rate_per_minute)}, minute 1 charged up front`);
  st.offset = Date.parse(st.server_time) - Date.now();
  await beat();
  return st;
}

// Wait, on the server's clock, until minute k of a running session has begun.
const untilMinute = (st, k) => wait(Date.parse(st.started_at) + (k - 1) * M * 1000 + 400 - (Date.now() + st.offset));

async function cleanup(s, action) {
  await beat();
  const done = await as('USER', 'POST', `/api/sessions/${s.id}/${action}/`);
  say(`Tidy up: session #${s.id} is now ${LABEL[done.status].toLowerCase()}`);
}

const CHECKS = [
  {
    name: 'Insufficient balance', what: `Start is refused with less than ${MIN} × rate`, minutes: 0,
    async run() {
      const pid = await setup(1, 200);
      const s = await bookAndAccept(pid);
      say(`Wallet has ${money(200)}. Starting needs ${MIN} × ${money(CHECK_RATE)} = ${money(MIN * CHECK_RATE)}`);
      await refused('USER', 'POST', `/api/sessions/${s.id}/start/`, 400, 'insufficient_balance', 'Start');
      await balanceIs(200, 'Nothing was charged');
      const after = await as('USER', 'GET', `/api/sessions/${s.id}/`);
      expectThat(after.status === 'accepted_by_provider' && after.billed_minutes === 0, 'The session never started');
      await cleanup(s, 'cancel');
    },
  },
  {
    name: 'Happy path', what: 'Recharge, book, accept, start, 2 minutes billed, end', minutes: 1,
    async run() {
      const pid = await setup(2, 500);
      const st = await startIt(await bookAndAccept(pid));
      say(`Waiting for minute 2 to begin (a billing minute is ${M} s)`);
      await untilMinute(st, 2);
      const b = await as('USER', 'POST', `/api/sessions/${st.id}/bill/`);
      expectThat(b.billed_minutes === 2 && Number(b.amount_billed) === 2 * CHECK_RATE, `Minute 2 billed: ${money(b.amount_billed)} so far`);
      const e = await as('USER', 'POST', `/api/sessions/${st.id}/end/`);
      expectThat(e.status === 'completed' && e.ended_by === 'user' && e.billed_minutes === 2,
        `User ended it: completed after 2 minutes, ${money(e.amount_billed)} in total`);
      await balanceIs(500 - 2 * CHECK_RATE, 'Exactly 2 minutes charged');
    },
  },
  {
    name: 'Balance runs out', what: 'The system ends it; the wallet never goes negative', minutes: 5,
    async run() {
      const pid = await setup(3, 290);
      const st = await startIt(await bookAndAccept(pid));
      say(`${money(290)} pays for 5 minutes at ${money(CHECK_RATE)}. Billing each minute as it starts (about ${duration(5 * M)})`);
      let cur = st;
      for (let k = 2; cur.status === 'in_progress' && k <= 7; k++) {
        await untilMinute(st, k);
        cur = await as('USER', 'POST', `/api/sessions/${st.id}/bill/`);
        if (cur.status === 'in_progress') say(`Minute ${cur.billed_minutes} charged: ${money(cur.amount_billed)} so far`);
        await refreshAll();
      }
      expectThat(cur.status === 'completed' && cur.ended_by === 'system' && cur.end_reason === 'insufficient_balance',
        'Minute 6 was unaffordable, so the system ended it: ended_by system, reason insufficient balance');
      expectThat(cur.billed_minutes === 5 && Number(cur.amount_billed) === 5 * CHECK_RATE, `5 minutes billed (${money(cur.amount_billed)}); minute 6 never charged`);
      expectThat(cur.talk_seconds >= 5 * M, `Talk time saved on the session: ${clock(cur.talk_seconds)}`);
      await balanceIs(290 - 5 * CHECK_RATE, 'Never negative');
    },
  },
  {
    name: 'Invalid transition', what: 'Ending or starting out of order returns 400', minutes: 0,
    async run() {
      const pid = await setup(4, 0);
      const s = await as('USER', 'POST', '/api/sessions/', { provider: pid });
      expectThat(s.status === 'assigned', `Session #${s.id} is assigned and not yet accepted`);
      await beat();
      await refused('USER', 'POST', `/api/sessions/${s.id}/end/`, 400, 'invalid_transition', 'End before it started');
      await refused('USER', 'POST', `/api/sessions/${s.id}/start/`, 400, 'invalid_transition', 'Start before the provider accepted');
      const after = await as('USER', 'GET', `/api/sessions/${s.id}/`);
      expectThat(after.status === 'assigned', 'The session is unchanged');
      await cleanup(s, 'cancel');
    },
  },
  {
    name: 'Duplicate callback', what: 'The same success callback 3 times credits once', minutes: 0,
    async run() {
      await setup(5, 0);
      const r = await as('USER', 'POST', '/api/wallet/recharges/', { amount: 300 });
      expectThat(r.status === 'pending', `Recharge ${r.reference} for ${money(300)} is pending`);
      await beat();
      const credited = [];
      for (let i = 1; i <= 3; i++) {
        const res = await pay(r.reference, 'success');
        credited.push(res.credited);
        say(`Success callback ${i}: credited = ${res.credited}`);
        await beat();
      }
      expectThat(credited.join() === 'true,false,false', 'Only the first callback credited the wallet');
      await balanceIs(300, 'Credited once');
    },
  },
  {
    name: 'Duplicate billing', what: 'Billing the same minute 3 times charges once', minutes: 0,
    async run() {
      const pid = await setup(6, 500);
      const st = await startIt(await bookAndAccept(pid));
      let b;
      for (let i = 1; i <= 3; i++) {
        b = await as('USER', 'POST', `/api/sessions/${st.id}/bill/`);
        say(`Billing run ${i}: ${plural(b.billed_minutes, 'minute')} billed, ${money(b.amount_billed)}`);
      }
      expectThat(b.billed_minutes === 1 && b.charges.length === 1, 'Still only minute 1, with one charge row');
      await balanceIs(500 - CHECK_RATE, 'Charged once');
      await cleanup(st, 'end');
    },
  },
  {
    name: 'One live session', what: 'A second start for the same user is refused', minutes: 0,
    async run() {
      const pid = await setup(7, 600);
      const a = await bookAndAccept(pid);
      const b = await bookAndAccept(pid);
      const st = await startIt(a);
      await refused('USER', 'POST', `/api/sessions/${b.id}/start/`, 400, 'session_already_in_progress', `Start #${b.id} while #${a.id} is live`);
      await cleanup(st, 'end');
      await cleanup(b, 'cancel');
    },
  },
  {
    name: 'Rate fixed at start', what: 'A rate change mid-session leaves it alone', minutes: 1,
    async run() {
      const pid = await setup(8, 500);
      const st = await startIt(await bookAndAccept(pid));
      panes.PROVIDER.me = await as('PROVIDER', 'PATCH', '/api/auth/me/', { rate_per_minute: 80 });
      renderSide(panes.PROVIDER);
      say(`Provider raised the rate to ${money(80)}/min while #${st.id} runs. Waiting for minute 2`);
      await untilMinute(st, 2);
      const b = await as('USER', 'POST', `/api/sessions/${st.id}/bill/`);
      expectThat(Number(b.rate_per_minute) === CHECK_RATE && Number(b.amount_billed) === 2 * CHECK_RATE,
        `Minute 2 still billed at ${money(CHECK_RATE)}: ${money(b.amount_billed)} in total`);
      await cleanup(st, 'end');
      panes.PROVIDER.me = await as('PROVIDER', 'PATCH', '/api/auth/me/', { rate_per_minute: CHECK_RATE });
      renderSide(panes.PROVIDER);
    },
  },
];
const ALL_CHECKS = CHECKS.map((_, i) => i + 1);
const checksTime = () => duration(CHECKS.reduce((t, c) => t + c.minutes * M, 0) + CHECKS.length * 7);

async function runChecks(list) {
  if (run.active) return;
  run.stop = false;
  let passed = 0;
  for (const n of list) {
    const c = CHECKS[n - 1];
    run.active = n;
    run.state[n] = 'run';
    renderChecks();
    note('start', `Check ${n} · ${c.name}: ${c.what}`);
    try {
      await c.run();
      run.state[n] = 'pass';
      passed += 1;
      note('pass', `Check ${n} passed`);
    } catch (err) {
      if (err instanceof Stopped) {
        run.state[n] = null;
        note('info', `Check ${n} stopped`);
        break;
      }
      run.state[n] = 'fail';
      note('fail', `Check ${n} failed: ${err.message}`);
    }
  }
  run.active = null;
  renderChecks();
  await refreshAll();
  if (list.length > 1 && !run.stop) toast(`${passed} of ${list.length} checks passed.`, passed === list.length ? 'ok' : 'bad');
}

function renderChecks() {
  const states = CHECKS.map((_, i) => run.state[i + 1] || 'idle');
  const busy = run.active ? 'disabled' : '';
  $('#check-dots').innerHTML = CHECKS.map((c, i) =>
    `<button type="button" class="cdot ${states[i]}" data-do="check" data-n="${i + 1}" title="Run check ${i + 1}: ${esc(c.name)}. ${esc(c.what)}" ${busy}>${i + 1}</button>`).join('');
  $('#checks').innerHTML = CHECKS.map((c, i) => {
    const n = i + 1;
    const time = c.minutes ? `<span class="dur">${duration(c.minutes * M)}</span>` : '';
    return `<li><button type="button" class="check ${states[i]}" data-do="check" data-n="${n}" title="Run check ${n}" ${busy}>
      <span class="mark">${n}</span>
      <span class="grow"><b>${esc(c.name)}</b><small>${esc(c.what)}</small></span>${time}
    </button></li>`;
  }).join('');
  const passed = states.filter(s => s === 'pass').length;
  const failed = states.filter(s => s === 'fail').length;
  const status = $('#check-status');
  status.className = `bar-status ${failed ? 'down' : passed && !run.active ? 'up' : ''}`;
  status.textContent = run.active ? `Running ${run.active}/${CHECKS.length} · ${CHECKS[run.active - 1].name}`
    : passed + failed ? `${passed} of ${passed + failed} passed` : `${CHECKS.length} scenarios · ${checksTime()}`;
  const all = $('#run-all');
  all.dataset.do = run.active ? 'stop' : 'run-all';
  all.classList.toggle('primary', !run.active);
  all.textContent = run.active ? 'Stop' : 'Run all';
}

// Layout

function layout(changed) {
  const anyIn = ROLES.some(r => panes[r].me);
  const fromWelcome = !$('#welcome').hidden;
  $('#welcome').hidden = anyIn;
  $('#shell').hidden = !anyIn;
  document.body.classList.toggle('in-shell', anyIn);
  if (!anyIn) { renderWelcome(); return; }
  if (fromWelcome || !changed) ROLES.forEach(r => renderSide(panes[r]));
  else renderSide(changed);
}

function renderWelcome() {
  $('#welcome').innerHTML = `<div class="welcome-card">
    <div class="welcome-top">
      <h1>Per-minute session billing</h1>
      <p class="lead">A user on the left and a provider on the right, both using the real API. Top up the wallet, book a session, start it, and watch it get charged minute by minute until someone ends it or the money runs out.</p>
    </div>
    <div class="hero-actions">
      <button type="button" class="hero dark" data-do="quickstart">
        <b>Open the demo accounts</b><small>Signs in asha as the user and dr_rao as the provider. Each side says what to do next.</small>
      </button>
      <button type="button" class="hero" data-do="run-all">
        <b>Run the brief's ${CHECKS.length} scenarios</b><small>Each one runs on a fresh user, step by step on both sides. Takes about ${checksTime()}.</small>
      </button>
    </div>
    <div class="or">or sign in to each side yourself</div>
    <div class="login-grid">${loginBox('USER')}${loginBox('PROVIDER')}</div>
  </div>`;
}

function loginBox(role) {
  const pane = panes[role];
  const reg = pane.authMode === 'register';
  const provider = role === 'PROVIDER';
  const tiles = DEMO[role].map(u => {
    const p = publicProviders.find(x => x.username === u);
    const sub = provider ? (p ? `${money(p.rate_per_minute)} per minute` : 'Demo provider') : 'Demo user';
    return `<button type="button" class="demo-tile" data-do="demo" data-user="${u}">${avatar(u)}
      <span class="grow"><b>${u}</b><small>${sub}</small></span></button>`;
  }).join('');
  return `<div class="login-box" data-role="${role}">
    <div class="login-h">
      <div><h3>${provider ? 'Provider' : 'User'}</h3><div class="sub">${provider ? 'Accepts requests and runs paid sessions' : 'Tops up a wallet and pays per minute'}</div></div>
    </div>
    <div class="demo-tiles">${tiles}</div>
    <div class="or">${reg ? `create a ${provider ? 'provider' : 'user'} account` : 'or sign in with a username'}</div>
    <form class="stack" data-form="auth">
      <label class="field">Username<input name="username" required autocomplete="username" placeholder="${provider ? 'dr_rao' : 'asha'}"></label>
      <label class="field">Password<input name="password" type="password" required ${reg ? 'minlength="8"' : ''} autocomplete="${reg ? 'new-password' : 'current-password'}" placeholder="${reg ? 'At least 8 characters' : '••••••••'}"></label>
      ${reg && provider ? '<label class="field">Rate per minute (₹)<input name="rate_per_minute" type="number" min="1" max="100000" step="0.01" value="50" required></label>' : ''}
      <button class="btn primary block">${reg ? 'Create account' : 'Sign in'}</button>
    </form>
    <p class="mode">${reg ? 'Already have an account?' : 'New here?'}
      <button type="button" class="link" data-do="auth-mode" data-mode="${reg ? 'login' : 'register'}">${reg ? 'Sign in' : 'Create an account'}</button></p>
  </div>`;
}

function accountMenu(role, me) {
  return `<div class="menu" data-menu>
    <button type="button" class="btn sm" data-do="menu" aria-haspopup="menu" aria-expanded="false">Switch${icon('chevron', 'sm')}</button>
    <div class="menu-pop" role="menu">
      <div class="menu-label">${role === 'USER' ? 'Demo users' : 'Demo providers'}</div>
      ${DEMO[role].map(u => `<button type="button" role="menuitem" class="menu-item" data-do="demo" data-user="${u}"><span class="grow">${u}</span>${u === me ? '<span class="sub">signed in</span>' : ''}</button>`).join('')}
      <div class="menu-sep"></div>
      <button type="button" role="menuitem" class="menu-item" data-do="signout"><span class="grow">Sign out</span></button>
    </div>
  </div>`;
}

function bookMenu(pane) {
  return `<div class="menu" data-menu>
    <button type="button" class="btn sm" data-do="menu" aria-haspopup="menu" aria-expanded="false">New session${icon('chevron', 'sm')}</button>
    <div class="menu-pop" role="menu">
      <div class="menu-label">Book a provider</div>
      ${pane.providers.map(p => `<button type="button" role="menuitem" class="menu-item" data-do="book" data-provider="${p.id}"><span class="grow">${esc(p.username)}</span><span class="sub">${money(p.rate_per_minute)}/min</span></button>`).join('')}
      <div class="menu-sep"></div>
      <button type="button" role="menuitem" class="menu-item" data-do="book"><span class="grow">Without a provider</span><span class="sub">assign later</span></button>
    </div>
  </div>`;
}

function renderSide(pane) {
  pane.sig = {};
  if (!pane.el) return;
  if (!pane.me) {
    pane.el.innerHTML = `<div class="side-login">${loginBox(pane.role)}</div>`;
    return;
  }
  pane.el.innerHTML = pane.role === 'USER' ? userShell(pane.me) : providerShell(pane.me);
  renderDynamic(pane);
}

function profile(me, roleName, color, sub, actions, extra = '') {
  return `<header class="profile">
    <div class="phead">
      ${avatar(me.username, 'md')}
      <div class="grow">
        <div class="name">${esc(me.username)} ${pill(color, roleName)}<span data-slot="status"></span></div>
        <div class="sub">${sub}</div>
      </div>
      <div class="pid-actions">${actions}</div>
    </div>
    ${extra}
    <div class="metrics" data-slot="metrics"></div>
    <div class="guide" data-slot="guide"></div>
  </header>`;
}

const card = (title, slotName, right = '') => `<section class="card">
  <div class="card-h"><h3>${title}</h3>${right}</div>
  <div class="card-b" data-slot="${slotName}"></div>
</section>`;

function userShell(me) {
  const wallet = `<section class="card">
    <div class="card-h"><h3>Wallet</h3><span class="sub">mock gateway</span></div>
    <div class="card-b">
      <div class="topups">${TOP_UPS.map(a => `<button type="button" class="chip" data-do="topup" data-amount="${a}">+₹${a}</button>`).join('')}</div>
      <form class="recharge" data-form="recharge">
        <label class="input-group"><span>₹</span><input name="amount" type="number" min="1" max="100000" step="0.01" required placeholder="Other amount" aria-label="Recharge amount"></label>
        <button class="btn sm primary">Add</button>
      </form>
      <p class="note-line">A recharge stays pending until the gateway calls back. <b>Pay</b> or <b>Fail</b> plays that callback; <b>Resend</b> repeats it.</p>
      <ul class="rlist" data-slot="recharges"></ul>
    </div>
  </section>`;
  return `${profile(me, 'User', 'gray', `@${esc(me.username)} · pays per minute from a prepaid wallet`, accountMenu('USER', me.username))}
    <div class="body">
      <div class="col">${card('Sessions', 'open', '<span class="card-tools" data-slot="sessiontools"></span>')}</div>
      <div class="col">${wallet}${card('History', 'history', '<span data-slot="histcount"></span>')}</div>
    </div>`;
}

function providerShell(me) {
  const actions = `<button type="button" class="btn sm" data-do="rate-edit">Change rate</button>${accountMenu('PROVIDER', me.username)}`;
  const form = `<form class="rate-form" data-form="rate" hidden>
      <label class="input-group"><span>₹</span><input name="rate" type="number" min="1" max="100000" step="0.01" value="${Number(me.rate_per_minute)}" required aria-label="New rate per minute"><span class="suffix">/min</span></label>
      <button class="btn sm primary">Save rate</button>
      <button type="button" class="btn sm" data-do="rate-edit">Cancel</button>
      <span class="sub">Only sessions that start later use the new rate.</span>
    </form>`;
  return `${profile(me, 'Provider', 'gray', `@${esc(me.username)} · accepts requests and runs paid sessions`, actions, form)}
    <div class="body">
      <div class="col">${card('Sessions', 'open', '<span data-slot="opencount"></span>')}</div>
      <div class="col">
        ${card('History', 'history', '<span data-slot="histcount"></span>')}
        <section class="card explain">
          <h4>How billing works</h4>
          <ol>
            <li>Starting needs ${MIN} × the rate in the wallet; the rate is then fixed.</li>
            <li>Minute 1 is charged at start, each later minute as it begins. Re-billing a minute charges nothing.</li>
            <li>If the wallet can't pay the next minute, the system ends the session. It never goes negative.</li>
          </ol>
        </section>
      </div>
    </div>`;
}

// Replace a region only when its HTML changed, so focus, selections and open <details> survive polling.
function slot(pane, name, html) {
  if (pane.sig[name] === html) return false;
  const el = pane.el?.querySelector(`[data-slot="${name}"]`);
  if (!el) return false;
  pane.sig[name] = html;
  el.innerHTML = html;
  return true;
}

function renderDynamic(pane) {
  if (!pane.me) return;
  if (pane.role === 'USER') renderUser(pane); else renderProvider(pane);
  tick();
}

function metric(label, value, sub, attr = '') {
  return `<div class="metric" ${attr}><span class="sub">${label}</span><b>${value}</b><small>${sub}</small></div>`;
}

function liveMetric(pane, live) {
  if (!live) return metric('Live session', '—', 'none running');
  return `<div class="metric on" data-live data-pane="${pane.role}" data-start="${live.started_at}" data-billed="${live.billed_minutes}">
    <span class="sub">Live · #${live.id}</span><b data-t="elapsed">0:00</b><small>next charge <span data-t="next">—</span></small></div>`;
}

const guide = text => `<span><b>Next:</b> ${text}</span>`;

function renderUser(pane) {
  const open = pane.sessions.filter(s => !FINAL.includes(s.status)).sort((a, b) => (b.status === 'in_progress') - (a.status === 'in_progress'));
  const done = pane.sessions.filter(s => FINAL.includes(s.status));
  const live = open.find(s => s.status === 'in_progress');
  const balance = Number(pane.wallet?.balance || 0);
  const spent = pane.sessions.reduce((sum, s) => sum + Number(s.amount_billed), 0);
  const minutes = pane.sessions.reduce((sum, s) => sum + s.billed_minutes, 0);
  const lastCredit = pane.recharges.find(r => r.status === 'success');
  const covers = live ? Math.floor(balance / Number(live.rate_per_minute)) : null;

  slot(pane, 'status', live ? pill('green', 'Live', 'pulse') : '');
  const balanceNote = live ? `<span class="${covers < 2 ? 'down' : ''}">covers ${plural(covers, 'more minute')}</span>`
    : lastCredit ? `+${money(lastCredit.amount)} last top-up` : 'no money added yet';
  const changed = slot(pane, 'metrics',
    metric('Wallet', money(balance), balanceNote, 'data-balance')
    + metric('Spent', money(spent), `${plural(minutes, 'minute')} billed`)
    + liveMetric(pane, live)
    + metric('Sessions', `${open.length}<small> open</small>`, `${done.filter(s => s.status === 'completed').length} done · ${done.filter(s => s.status === 'cancelled').length} cancelled`));
  if (changed && pane.lastBalance !== null && pane.lastBalance !== balance) $('[data-balance] b', pane.el)?.classList.add('flash');
  pane.lastBalance = pane.wallet ? balance : null;
  slot(pane, 'guide', pane.wallet ? guide(userNext(pane, open, live, balance)) : '');

  slot(pane, 'sessiontools', open.length ? bookMenu(pane) : '');
  slot(pane, 'open', open.length ? open.map(s => sessionBlock(pane, s)).join('') : emptySessions(pane, done[0]));
  slot(pane, 'recharges', pane.recharges.map(rechargeRow).join('') || '<li class="empty-row">No recharges yet.</li>');
  slot(pane, 'histcount', done.length ? `<span class="sub">${done.length}</span>` : '');
  slot(pane, 'history', done.map(s => historyItem(pane, s)).join('') || '<p class="empty-row">Finished and cancelled sessions show up here.</p>');
}

function userNext(pane, open, live, balance) {
  if (live) return `Session #${live.id} is live: each minute is charged as it starts. End it, or let the wallet run out.`;
  const accepted = open.find(s => s.status === 'accepted_by_provider');
  if (accepted) {
    const need = Number(accepted.quoted_rate) * MIN;
    return balance < need
      ? `Starting needs ${money(need)} and the wallet has ${money(balance)}. Top up, or press <b>Start session</b> to see the API refuse.`
      : `${esc(accepted.provider)} accepted. Press <b>Start session</b>: the rate locks and minute 1 is charged.`;
  }
  const assigned = open.find(s => s.status === 'assigned');
  if (assigned) return `Waiting for ${esc(assigned.provider)} to accept on the provider side.`;
  if (open.some(s => s.status === 'unassigned')) return 'Pick a provider on the open session and press <b>Assign</b>.';
  const pending = pane.recharges.find(r => r.status === 'pending');
  if (pending) return `The ${money(pending.amount)} top-up is pending. Press <b>Pay</b> to play the gateway callback, then <b>Resend</b> to repeat it.`;
  if (balance <= 0) return 'Add money in the wallet. <b>+₹290</b> is enough to start at ₹50/min and runs out at minute 6.';
  return 'Book a provider. The request appears on the provider side.';
}

function renderProvider(pane) {
  const live = pane.sessions.filter(s => s.status === 'in_progress');
  const requests = pane.sessions.filter(s => s.status === 'assigned' || s.status === 'accepted_by_provider');
  const done = pane.sessions.filter(s => FINAL.includes(s.status));
  const billed = pane.sessions.reduce((sum, s) => sum + Number(s.amount_billed), 0);
  const minutes = pane.sessions.reduce((sum, s) => sum + s.billed_minutes, 0);
  const rate = Number(pane.me.rate_per_minute);
  const waiting = requests.filter(s => s.status === 'assigned');

  slot(pane, 'status', live.length ? pill('green', 'Live', 'pulse') : pill('green', 'Online'));
  slot(pane, 'metrics',
    metric('Rate', `${money(rate)}<small>/min</small>`, `users need ${money(rate * MIN)}`)
    + metric('Billed to users', money(billed), plural(minutes, 'minute'))
    + liveMetric(pane, live[0])
    + metric('Requests', String(waiting.length), waiting.length ? 'waiting for you' : 'none waiting'));
  const next = live.length ? `Session #${live[0].id} with ${esc(live[0].user)} is live. You can end it here.`
    : waiting.length ? `${esc(waiting[0].user)} wants a session. <b>Accept</b> or <b>Decline</b> it.`
      : requests.length ? `Accepted. Waiting for ${esc(requests[0].user)} to start it.`
        : 'No requests yet. Book this provider from the user side.';
  slot(pane, 'guide', guide(next));
  const count = live.length + requests.length;
  slot(pane, 'opencount', count ? pill('gray', `${count} open`) : '');
  slot(pane, 'open', live.map(s => sessionBlock(pane, s)).join('') + requests.map(s => requestItem(pane, s)).join('')
    || '<div class="empty-state"><div><b>No requests</b><p>When a user books you, the request shows up here.</p></div></div>');
  slot(pane, 'histcount', done.length ? `<span class="sub">${done.length}</span>` : '');
  slot(pane, 'history', done.map(s => historyItem(pane, s)).join('') || '<p class="empty-row">Nothing finished yet.</p>');
}

// Pieces

function statusPill(s) {
  if (s.status === 'completed') return s.ended_by === 'system' ? pill('red', 'Ended · low balance') : pill('gray', `Ended by ${s.ended_by}`);
  if (s.status === 'in_progress') return pill('green', 'In progress');
  if (s.status === 'cancelled') return pill('red', `Cancelled by ${s.ended_by}`);
  return pill(PILL[s.status], LABEL[s.status]);
}

function emptySessions(pane, last) {
  return `<div class="empty-state">
      <div><b>No open session</b><p>Book a provider. Starting needs ${MIN} × their rate in the wallet.</p></div>
    </div>
    <ul class="plist">${pane.providers.map(p => providerRow(pane, p)).join('')}</ul>
    <button type="button" class="btn sm ghost block" data-do="book">Book without a provider (assign one later)</button>
    ${last ? `<div class="last-h">Last session</div>${historyItem(pane, last)}` : ''}`;
}

function rechargeRow(r) {
  const ref = esc(r.reference);
  const acts = r.status === 'pending'
    ? `<button type="button" class="btn sm primary" data-do="gateway" data-ref="${ref}" data-status="success">Pay</button>
       <button type="button" class="btn sm" data-do="gateway" data-ref="${ref}" data-status="failed">Fail</button>`
    : r.status === 'success'
      ? `<button type="button" class="btn sm" data-do="gateway" data-ref="${ref}" data-status="success" title="Send the same success callback again">Resend</button>`
      : '';
  return `<li>
    <div class="grow"><div class="amt">${money(r.amount)} ${pill(PILL[r.status], LABEL[r.status])}</div>
      <div class="ref">${ref} · ${r.callback_count ? plural(r.callback_count, 'callback') : 'awaiting callback'}</div></div>
    <div class="ra">${acts}</div>
  </li>`;
}

function providerRow(pane, p) {
  const balance = Number(pane.wallet?.balance || 0);
  const need = Number(p.min_balance_to_start);
  const ok = balance >= need;
  return `<li>${avatar(p.username, 'sm')}
    <div class="grow"><b>${esc(p.username)}</b> <span class="sub">${money(p.rate_per_minute)}/min</span>
      <div class="sub"><span class="${ok ? 'up' : 'down'}">needs ${money(need)}</span>${ok ? '' : ` · short ${money(need - balance)}`}</div></div>
    <button type="button" class="btn sm primary" data-do="book" data-provider="${p.id}">Book</button>
  </li>`;
}

function reachedAt(s, status) {
  const ev = s.events.filter(e => e.to_status === status).pop();
  return ev ? timeOf(ev.at) : '';
}

function steps(s) {
  const cancelled = s.status === 'cancelled';
  let at = STEPS.indexOf(s.status);
  if (cancelled) {
    const ev = s.events.find(e => e.to_status === 'cancelled');
    at = (ev ? STEPS.indexOf(ev.from_status) : 0) + 1; // the step it never reached
  }
  return `<ol class="steps" aria-label="Session state">${STEPS.map((st, i) => {
    let cls = '';
    let label = LABEL[st];
    let when = reachedAt(s, st);
    if (cancelled) {
      if (i < at) cls = 'done';
      else if (i === at) { cls = 'stop'; label = 'Cancelled'; when = timeOf(s.ended_at); }
      else { cls = 'off'; when = 'skipped'; }
    } else if (i < at || s.status === 'completed') cls = 'done';
    else if (i === at) cls = s.status === 'in_progress' ? 'live' : 'now';
    return `<li class="${cls}"><span class="ring"></span><div><b>${label}</b><small>${when || 'next'}</small></div></li>`;
  }).join('')}</ol>`;
}

const fact = (label, value, sub = '', tone = '') =>
  `<span class="fact ${tone}"><span>${label}</span><b>${value}</b>${sub ? `<small>${sub}</small>` : ''}</span>`;

function liveBlock(pane, s) {
  const covers = pane.role === 'USER' && pane.wallet ? Math.floor(Number(pane.wallet.balance) / Number(s.rate_per_minute)) : null;
  const facts = [
    fact('Paid', money(s.amount_billed), plural(s.billed_minutes, 'minute')),
    fact('Rate', `${money(s.rate_per_minute)}/min`, 'fixed at start'),
  ];
  if (covers !== null) facts.push(fact('Wallet covers', plural(covers, 'more minute'), '', covers < 1 ? 'red' : covers < 3 ? 'amber' : ''));
  return `<div class="livebox" data-live data-pane="${pane.role}" data-start="${s.started_at}" data-billed="${s.billed_minutes}">
    <div class="lv-top"><div class="timer" data-t="elapsed">0:00</div>
      <div class="lv-next"><span class="sub">Next charge in</span> <b data-t="next">—</b> <span class="sub" data-t="nextsub"></span></div></div>
    <div class="bar" title="Progress through the current paid minute"><i data-t="bar"></i></div>
    <div class="facts">${facts.join('')}</div>
  </div>`;
}

function preStart(pane, s) {
  const rate = s.quoted_rate ? Number(s.quoted_rate) : null;
  const need = rate ? rate * MIN : null;
  const wallet = pane.wallet ? Number(pane.wallet.balance) : null;
  const short = need !== null && wallet !== null && wallet < need;
  const facts = [
    fact('Rate', rate ? `${money(rate)}/min` : '—', rate ? 'locks at start' : 'no provider yet'),
    fact('Needs', need ? money(need) : '—', `${MIN} min to start`),
    pane.role === 'USER'
      ? fact('Wallet', wallet === null ? '—' : money(wallet), short ? `short ${money(need - wallet)}` : need ? 'enough' : '', short ? 'red' : '')
      : fact('Booked', timeOf(s.created_at), `by ${esc(s.user)}`),
  ];
  return `<div class="facts">${facts.join('')}</div>`;
}

function doneFacts(s) {
  if (s.status === 'cancelled') {
    return `<div class="facts">${fact('Cancelled by', esc(s.ended_by), timeOf(s.ended_at))}${fact('Charged', money(0), 'never started')}</div>`;
  }
  const system = s.ended_by === 'system';
  return `<div class="facts">
    ${fact('Talk', clock(s.talk_seconds), `ended ${timeOf(s.ended_at)}`)}
    ${fact('Billed', plural(s.billed_minutes, 'minute'), `× ${money(s.rate_per_minute)}`)}
    ${fact('Charged', money(s.amount_billed))}
    ${fact('Ended by', esc(s.ended_by), system ? 'insufficient balance' : s.end_reason ? s.end_reason_display.toLowerCase() : '', system ? 'red' : '')}
  </div>`;
}

function actions(pane, s) {
  const valid = a => (a === 'bill' ? s.status === 'in_progress' : s.next_statuses.includes(TARGET[a]));
  // Bill is a periodic tick, not a transition: off a live session it is a harmless no-op, so it never shows as forbidden.
  const list = ACTIONS[pane.role].filter(a => valid(a) || (showAll && a !== 'bill'));
  const picker = pane.role === 'USER' && s.status === 'unassigned' && pane.providers.length
    ? `<select data-assign aria-label="Provider">${pane.providers.map(p => `<option value="${p.id}">${esc(p.username)} · ${money(p.rate_per_minute)}/min</option>`).join('')}</select>` : '';
  if (!list.length) return '<span></span>';
  return `<div class="acts">${picker}${list.map(a => valid(a)
    ? `<button type="button" class="btn sm ${STYLE[a]}" data-do="act" data-action="${a}" data-id="${s.id}">${NAME[a]}</button>`
    : `<button type="button" class="btn sm invalid" data-do="act" data-action="${a}" data-id="${s.id}" title="Not allowed from '${s.status}'. The API will refuse it.">${NAME[a]}</button>`).join('')}</div>`;
}

function timeline(pane, s) {
  const key = `t-${pane.role}-${s.id}`;
  return `<details class="tl" data-key="${key}" ${openDetails.has(key) ? 'open' : ''}>
    <summary>Timeline · ${s.events.length}${s.charges.length ? ` · ${plural(s.charges.length, 'charge')}` : ''}${icon('chevron', 'chev')}</summary>
    <ol class="events">${s.events.map(e => `<li><time>${timeOf(e.at)}</time><span class="actor ${e.actor}">${e.actor}</span>
      <span>${e.from_status ? `${LABEL[e.from_status]} → ` : 'Created · '}<b>${LABEL[e.to_status]}</b>${e.note ? ` <span class="muted">· ${esc(e.note)}</span>` : ''}</span></li>`).join('')}</ol>
    ${s.charges.length ? `<div class="charges">${s.charges.map(c => `<span title="charged at ${timeOf(c.charged_at)}">Minute ${c.minute} · ${money(c.amount)}</span>`).join('')}</div>` : ''}
  </details>`;
}

function sessionBlock(pane, s) {
  const other = pane.role === 'USER' ? s.provider : s.user;
  const sub = s.started_at
    ? `Started ${timeOf(s.started_at)} · ${money(s.rate_per_minute)}/min`
    : `Booked ${timeOf(s.created_at)}${s.quoted_rate ? ` · ${money(s.quoted_rate)}/min` : ''}`;
  const body = s.status === 'in_progress' ? liveBlock(pane, s) : FINAL.includes(s.status) ? doneFacts(s) : preStart(pane, s);
  return `<div class="sblock">
    <div class="sblock-h">${avatar(other, 'sm')}
      <div class="grow"><span class="t">${other ? esc(other) : 'No provider yet'}</span><span class="id">#${s.id}</span> <span class="sub">${sub}</span></div>
      ${statusPill(s)}
    </div>
    ${steps(s)}${body}
    <div class="sblock-f">${actions(pane, s)}${timeline(pane, s)}</div>
  </div>`;
}

function requestItem(pane, s) {
  const waiting = s.status === 'accepted_by_provider';
  return `<div class="ritem">
    ${avatar(s.user, 'sm')}
    <div class="grow">
      <div class="t">${waiting ? `Accepted · waiting for ${esc(s.user)} to start` : `${esc(s.user)} wants a session`}</div>
      <div class="sub">#${s.id} · booked ${timeOf(s.created_at)} · ${money(s.quoted_rate)}/min</div>
    </div>
    ${actions(pane, s)}
  </div>`;
}

function historyItem(pane, s) {
  const key = `h-${pane.role}-${s.id}`;
  const other = pane.role === 'USER' ? s.provider : s.user;
  const sub = s.status === 'completed' ? `${plural(s.billed_minutes, 'min')} · talk ${clock(s.talk_seconds)}` : 'never started';
  return `<details class="hitem" data-key="${key}" ${openDetails.has(key) ? 'open' : ''}>
    <summary>
      <div class="grow">
        <div class="h1"><span class="t">#${s.id} ${pane.role === 'USER' ? 'with' : 'from'} ${esc(other || 'no provider')}</span><b class="amt">${money(s.amount_billed)}</b></div>
        <div class="h2"><span class="sub">${sub} · ${timeOf(s.ended_at)}</span>${statusPill(s)}</div>
      </div>${icon('chevron', 'chev')}
    </summary>
    <div class="hdetail">${steps(s)}${doneFacts(s)}<div class="sblock-f">${actions(pane, s)}${timeline(pane, s)}</div></div>
  </details>`;
}

// Live numbers, redrawn every 250 ms from the server clock without touching the rest of the page.
function tick() {
  for (const el of document.querySelectorAll('[data-live]')) {
    const pane = panes[el.dataset.pane];
    const elapsed = (Date.now() + pane.offset - Date.parse(el.dataset.start)) / 1000;
    const billed = Number(el.dataset.billed);
    const left = billed * M - elapsed;
    const put = (key, text) => el.querySelectorAll(`[data-t="${key}"]`).forEach(n => { n.textContent = text; });
    put('elapsed', clock(elapsed));
    put('next', left > 0 ? clock(Math.ceil(left)) : 'now');
    put('nextsub', left > 0 ? `for minute ${billed + 1}` : 'billing…');
    const bar = el.querySelector('[data-t="bar"]');
    if (bar) bar.style.width = `${Math.min(100, Math.max(0, (1 - left / M) * 100))}%`;
  }
}

// Activity feed and toasts

const now = () => new Date().toLocaleTimeString([], { hour12: false });

function addFeed(cls, inner, data) {
  const list = $('#log-list');
  $('.empty', list)?.remove();
  const li = document.createElement('li');
  li.className = cls;
  li.innerHTML = data === undefined
    ? `<div class="log-line">${inner}</div>`
    : `<button type="button" class="log-line">${inner}</button><pre hidden>${esc(JSON.stringify(data, null, 2))}</pre>`;
  list.prepend(li);
  while (list.children.length > 300) list.lastChild.remove();
  const latest = $('#latest');
  latest.className = `latest log-line ${cls}`;
  latest.innerHTML = inner;
  $('#log-count').textContent = String(++logCount);
}

function log(who, tone, method, path, status, data) {
  addFeed(status >= 400 ? 'err' : '', `<time>${now()}</time><span class="who t-${tone}">${esc(who)}</span><span class="m">${method}</span><span class="p">${esc(path)}</span>${pill(status >= 400 ? 'red' : 'green', String(status))}<span class="s">${esc(summarize(data))}</span>`, data);
}

function note(kind, text) {
  addFeed(`note ${kind}`, `<time>${now()}</time><span class="s">${esc(text)}</span>`);
}

function summarize(d) {
  if (!d) return '';
  if (d.code || d.detail) return [d.code, d.detail].filter(Boolean).join(': ');
  if ('billed_minutes' in d) return `#${d.id} ${d.status}${d.started_at ? ` · ${d.billed_minutes} min · ${money(d.amount_billed)}` : ''}${d.ended_by ? ` · ended by ${d.ended_by}` : ''}`;
  if (d.username) return `${d.username} · ${d.role.toLowerCase()}${d.rate_per_minute ? ` · ${money(d.rate_per_minute)}/min` : ''}`;
  if (d.reference) return `${d.reference} ${d.status}${'credited' in d ? ` · credited: ${d.credited}` : ''}`;
  return JSON.stringify(d).slice(0, 160);
}

function toast(message, kind = 'info') {
  const t = document.createElement('div');
  t.className = `toast ${kind}`;
  t.textContent = message;
  const box = $('#toasts');
  while (box.children.length > 2) box.firstChild.remove();
  box.append(t);
  setTimeout(() => t.classList.add('out'), 4800);
  setTimeout(() => t.remove(), 5300);
}

// Events

function closeMenus(except) {
  document.querySelectorAll('[data-menu].open').forEach(m => {
    if (m !== except) { m.classList.remove('open'); m.querySelector('[data-do="menu"]').setAttribute('aria-expanded', 'false'); }
  });
}

function setDock(open) {
  document.body.classList.toggle('dock-open', open);
  $('#dock-toggle').setAttribute('aria-expanded', String(open));
}

document.addEventListener('click', e => {
  const line = e.target.closest('button.log-line');
  if (line) { const pre = line.nextElementSibling; if (pre) pre.hidden = !pre.hidden; return; }
  const b = e.target.closest('[data-do]');
  closeMenus(b?.dataset.do === 'menu' ? b.closest('[data-menu]') : null);
  if (!b) return;
  const host = b.closest('[data-role]');
  const pane = host ? panes[host.dataset.role] : null;
  const d = b.dataset;
  // Disable the button while its request runs. If nothing changes (say, a 400), the region
  // isn't re-rendered, so the same button has to be enabled again here.
  const busy = promise => { b.disabled = true; promise.finally(() => { b.disabled = false; }); };
  switch (d.do) {
    case 'menu': {
      const open = b.closest('[data-menu]').classList.toggle('open');
      b.setAttribute('aria-expanded', String(open));
      break;
    }
    case 'quickstart': busy(quickstart()); break;
    case 'run-all': runChecks(ALL_CHECKS); break;
    case 'check': runChecks([Number(d.n)]); break;
    case 'stop': run.stop = true; break;
    case 'auth-mode': pane.authMode = d.mode; host.outerHTML = loginBox(pane.role); break;
    case 'demo': if (d.user !== pane.me?.username) busy(signIn(pane, { username: d.user, password: DEMO_PASSWORD, demo: true })); break;
    case 'signout': signOut(pane); break;
    case 'topup': busy(recharge(pane, d.amount)); break;
    case 'gateway': busy(gateway(d.ref, d.status)); break;
    case 'book': busy(book(pane, d.provider ? Number(d.provider) : null)); break;
    case 'rate-edit': { const f = $('[data-form="rate"]', pane.el); f.hidden = !f.hidden; if (!f.hidden) f.querySelector('input').focus(); break; }
    case 'act': {
      const picked = b.closest('.acts')?.querySelector('[data-assign]')?.value || pane.providers[0]?.id;
      busy(act(pane, d.id, d.action, Number(picked)));
      break;
    }
  }
});

document.addEventListener('submit', e => {
  const form = e.target.closest('[data-form]');
  if (!form) return;
  e.preventDefault();
  const pane = panes[form.closest('[data-role]').dataset.role];
  const data = Object.fromEntries(new FormData(form));
  const button = form.querySelector('button:not([type="button"])');
  const runIt = promise => { button.disabled = true; promise.finally(() => { button.disabled = false; }); };
  if (form.dataset.form === 'auth') runIt(signIn(pane, data));
  if (form.dataset.form === 'recharge') { runIt(recharge(pane, data.amount)); form.reset(); }
  if (form.dataset.form === 'rate') runIt(saveRate(pane, data.rate));
});

// <details> "toggle" doesn't bubble, so listen in the capture phase.
document.addEventListener('toggle', e => {
  const key = e.target.dataset?.key;
  if (key) e.target.open ? openDetails.add(key) : openDetails.delete(key);
}, true);

document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenus(); });

$('#show-all').addEventListener('change', e => {
  showAll = e.target.checked;
  ROLES.forEach(r => { panes[r].sig = {}; renderDynamic(panes[r]); });
  if (showAll) toast('Forbidden actions now show with a dashed outline. Clicking one sends the request, and the API refuses it with 400 (or 403 for the wrong role).', 'info');
});
$('#log-clear').addEventListener('click', () => {
  $('#log-list').innerHTML = '<li class="empty">Cleared.</li>';
  logCount = 0;
  $('#log-count').textContent = '0';
});
$('#dock-toggle').addEventListener('click', () => setDock(!document.body.classList.contains('dock-open')));

// Boot

document.querySelectorAll('[data-icon]').forEach(el => { el.outerHTML = icon(el.dataset.icon); });
$('#fact-minute').textContent = M === 60 ? '60 s' : `${M} s (demo speed)`;
$('#fact-min').textContent = `${MIN} × rate`;
renderChecks();

(async () => {
  await Promise.all(ROLES.map(async r => {
    const pane = panes[r];
    if (!pane.token) return;
    try {
      pane.me = await api(pane, 'GET', '/api/auth/me/');
    } catch {
      pane.token = null;
      localStorage.removeItem(`token:${r}`);
    }
  }));
  await loadPublicProviders();
  layout(null);
  refreshAll();
  setInterval(refreshAll, 2500);
  setInterval(tick, 250);
  setInterval(autoBill, 500);
})();
