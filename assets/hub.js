/* ATL Partners · the hub: rail, screens, Home, the globe, ⌘K search, the Sources and Method drawer, and Ask.
   Screens are addressed by the hash: #home, #globe[?tour=…|?lat=…&lng=…&label=…], #aa … #sl[?q=…].
   The five tools are their own pages, framed with ?embed=1 (assets/theme.js); Home and the globe are drawn here.
   Every figure on Home is read from data/atl.json (scripts/build_data.py), the same records the tools show. */
import { Ask } from './ask.js';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 0) => Number(v).toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d });
const money = m => m >= 1000 ? `$${fmt(m / 1000, 2)}B` : `$${fmt(m, m < 10 ? 1 : 0)}M`;

/* ── screens ─────────────────────────────────────────────────────────────── */
const TOOLS = [
  { id: 'aa', co: 'Aero Accessories', tag: 'MRO', name: 'Part 145 MRO acquisition targets', fig: '150 targets', src: 'tools/aero-accessories.html', search: '#search',
    sources: [['EASA list of US Part-145 organisations', 'Dual FAA + EASA certified repair stations: name, city, state, approval'], ['Illustrative overlays', 'Ratings from name keywords, employee counts, ownership class']],
    method: 'Fit score blends rating overlap with Aero\'s thesis (accessories, instruments, avionics), size, ownership and geographic gap-fill. Aero\'s footprint is FL (Miramar HQ), NY and PA.' },
  { id: 'ar', co: 'Arrive Logistics', tag: '3PL', name: 'Carrier universe and target accounts', fig: '185 carriers', src: 'tools/arrive-logistics.html', search: '#search-box',
    sources: [['FMCSA Company Census File', 'Active US for-hire and contract carriers, 100–25,000 power units, pulled Apr 2026'], ['MCS-150 filings', 'Annual mileage, operation and cargo classes']],
    method: 'Score: fleet size rank (0.5), estimated revenue band (0.25), cargo-mix fit with Arrive\'s van, reefer and flatbed books (0.15), annual mileage as a utilisation proxy (0.10). Fleet revenue is power units × $200K, not reported revenue. Verticals come from name keywords and are directional only.' },
  { id: 'tr', co: 'Trident Solutions', tag: 'Defense', name: 'Defense program and contract pipeline', fig: '120 opportunities', src: 'tools/trident-solutions.html', search: '#searchbox',
    sources: [['SAM.gov', 'Live solicitations posted in the 180 days to Apr 2026'], ['USASpending.gov and FPDS', 'Award history and incumbents'], ['SBIR.gov and GAO decisions', 'Small-business awards and protests']],
    method: 'Fit scores and pursuit calls are illustrative and do not reflect Trident\'s actual business-development priorities.' },
  { id: 'sk', co: 'SkyMark + Rampmaster', tag: 'GSE', name: 'Airport fueling territory', fig: '300 airports', src: 'tools/skymark-rampmaster.html', search: '#search',
    sources: [['FAA Airport Master Record', 'Public-use airports and their operations'], ['NATA FBO directory, ICAO, BTS T-100', 'Operators and traffic']],
    method: 'Fuel demand is a proxy from traffic. Fleet age and recommendations are illustrative.' },
  { id: 'sl', co: 'SKY Leasing', tag: 'Aircraft', name: 'Fleet and airline health', fig: '88 airlines', src: 'tools/sky-leasing.html', search: '#search-box',
    sources: [['FAA registry', '1,317 next-gen narrowbody tails (737 MAX and A320neo), daily refresh; 551 under common owner-trustees'], ['ICAO and BTS T-100', 'Airline universe']],
    method: 'Lease expiries, credit drift and placement scores are synthetic composites for illustration, not forecasts. Placement blends narrowbody share, capacity additions, regional growth, SKY incumbency and credit drift.' },
];
const VIEWS = [
  { id: 'home', co: 'Portfolio', name: 'Portfolio overview', icon: 'home',
    sources: [['The five tools', 'Every figure here is read from the same records the tools show (data compiled Apr 2026)']],
    method: 'Counts and totals are summed from the tools\' records. All five tools are illustrative models built on public data; see each tool\'s Method.' },
  { id: 'globe', co: 'Portfolio', name: 'Globe', icon: 'globe',
    sources: [['The five tools', 'Repair stations and airports at their own coordinates'], ['Approximate places', 'Carriers at their HQ city when known, else the state centre; airlines at their country']],
    method: 'Hollow points are approximate. Live layers come from public services (USGS, NASA, NOAA) and say so on the globe.' },
];
const SCREENS = Object.fromEntries([...VIEWS, ...TOOLS].map(s => [s.id, s]));
const isTool = id => TOOLS.some(t => t.id === id);

/* ── data (one fetch, shared) ─────────────────────────────────────────────── */
let dataP = null;
const loadData = () => (dataP ||= fetch('data/atl.json', { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }).catch(e => { dataP = null; throw e; }));

/* ── elements ────────────────────────────────────────────────────────────── */
const $ = (s, r = document) => r.querySelector(s);
const content = $('#content'), railNav = $('#rail-nav'), pick = $('#rail-pick');
const drawer = $('#drawer'), drawerBody = $('#drawer-body'), drawerTitle = $('#drawer-title');
let current = null, drawerKind = null, ask = null;

/* rail: Overview, then Portfolio */
const RAIL_ICON = {
  home: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M2.5 7 8 2.5 13.5 7v6.5h-4v-4h-3v4h-4Z"/></svg>',
  globe: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="8" cy="8" r="5.5"/><path d="M2.5 8h11M8 2.5c1.8 2 1.8 9 0 11M8 2.5c-1.8 2-1.8 9 0 11"/></svg>',
};
function buildRail() {
  const item = s => `<a class="rail-item" href="#${s.id}" id="nav-${s.id}" ${isTool(s.id) ? `data-co="${s.id}"` : ''}>${isTool(s.id) ? '<span class="sys-dot"></span>' : `<span class="rail-icon">${RAIL_ICON[s.icon]}</span>`}<span>${esc(isTool(s.id) ? s.co : s.id === 'home' ? 'Home' : s.name)}</span>${s.tag ? `<span class="rail-tag">${esc(s.tag)}</span>` : ''}</a>`;
  railNav.innerHTML = `<div class="rail-section">Overview</div>${VIEWS.map(item).join('')}<div class="rail-section">Portfolio</div>${TOOLS.map(item).join('')}`;
  pick.innerHTML = [...VIEWS.map(v => `<option value="${v.id}">${v.id === 'home' ? 'Home' : v.name}</option>`), ...TOOLS.map(t => `<option value="${t.id}">${esc(t.co)}</option>`)].join('');
  pick.addEventListener('change', () => { location.hash = pick.value; });
}

/* ── screens: a wrap per screen, made on first visit ─────────────────────── */
const loaded = {};
function wrapOf(id) {
  let w = document.getElementById('wrap-' + id);
  if (w) return w;
  w = document.createElement('div'); w.id = 'wrap-' + id;
  if (isTool(id)) {
    const t = SCREENS[id];
    w.className = 'frame-wrap';
    w.innerHTML = `<div class="frame-loader" id="loader-${id}"><div class="bar"></div><span>Loading ${esc(t.co)}</span></div><iframe id="frame-${id}" title="${esc(t.co)}: ${esc(t.name)}" allowfullscreen></iframe>`;
  } else w.className = 'frame-wrap view-wrap view-' + id;
  content.appendChild(w);
  return w;
}

/* a tool loads once; a query fills its own search box (the tools filter as you type) */
function loadTool(id, q) {
  const f = document.getElementById('frame-' + id), l = document.getElementById('loader-' + id);
  const apply = () => { if (q == null) return; try { const box = f.contentDocument.querySelector(SCREENS[id].search); if (box) { box.value = q; box.dispatchEvent(new Event('input', { bubbles: true })); } } catch { /* not ready */ } };
  if (loaded[id]) { apply(); return; }
  loaded[id] = true; l.classList.remove('hidden');
  f.addEventListener('load', () => { l.classList.add('hidden'); setTimeout(apply, 60); }, { once: true });
  f.src = SCREENS[id].src + '?embed=1';
}

function parseHash() {
  const [id, qs] = location.hash.slice(1).split('?');
  return { id: SCREENS[id] ? id : 'home', params: new URLSearchParams(qs || '') };
}

function show() {
  const { id, params } = parseHash(), s = SCREENS[id];
  const changed = id !== current; current = id;
  Object.keys(SCREENS).forEach(k => { const w = document.getElementById('wrap-' + k); if (w) w.classList.toggle('active', k === id); });
  const w = wrapOf(id); w.classList.add('active');
  document.querySelectorAll('.rail-item').forEach(a => a.id === 'nav-' + id ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  pick.value = id;
  const co = isTool(id) ? id : '';
  ['crumb-dot', 'view-dot'].forEach(d => { const e = document.getElementById(d); co ? e.setAttribute('data-co', co) : e.removeAttribute('data-co'); });
  $('#crumb-co').textContent = isTool(id) ? s.co : id === 'home' ? 'Home' : s.name;
  $('#view-name').textContent = s.name;
  const fig = $('#view-fig'); fig.hidden = !s.fig; fig.textContent = s.fig || '';
  const full = $('#view-full'); full.hidden = !isTool(id); if (isTool(id)) full.href = s.src;
  document.title = `${isTool(id) ? s.co : s.name} · Portfolio Intelligence · ATL Partners`;
  document.body.dataset.screen = id;
  if (isTool(id)) loadTool(id, params.get('q'));
  else if (id === 'home') renderHome(w);
  else if (id === 'globe') renderGlobe(w, params);
  if (drawerKind && changed) fillDrawer(drawerKind);
  ask?.setDocked(id === 'home');
  if (changed) unloadLater(id);
}

/* at 900px and narrower, tools left in the background are unloaded after 8 s so a phone can reclaim the memory;
   coming back reloads them (the same as the hub before this one) */
const UNLOAD_DELAY = 8000;
let unloadTimer = null;
function unloadLater(keep) {
  clearTimeout(unloadTimer);
  if (!matchMedia('(max-width:900px)').matches) return;
  unloadTimer = setTimeout(() => TOOLS.forEach(t => {
    if (t.id === keep || !loaded[t.id]) return;
    const f = document.getElementById('frame-' + t.id); if (f) f.src = 'about:blank';
    loaded[t.id] = false;
  }), UNLOAD_DELAY);
}

/* ── Home ────────────────────────────────────────────────────────────────── */
function greeting() { const h = new Date().getHours(); return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'; }
function figures(d) {
  const team = d.tr.filter(o => o.rec === 'Team'), hot = d.sk.filter(a => a.score >= 85), concern = d.sl.filter(a => a.drift === 'Concern');
  const top = [...d.aa].sort((a, b) => b.fit - a.fit)[0];
  return {
    team, hot, concern, top,
    pipeline: d.tr.reduce((s, o) => s + o.value_m, 0), teamValue: team.reduce((s, o) => s + o.value_m, 0),
    fuel: d.sk.reduce((s, a) => s + a.fuel_k, 0) / 1000, tier1: d.ar.filter(c => c.tier === 'Tier 1').length,
    strong: d.aa.filter(a => a.fit >= 85).length, skyAc: concern.filter(a => a.sky_ac > 0).length,
  };
}
const words = n => ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten'][n] || fmt(n);
/* ATL Partners itself: reported facts (data/firm.json), shown apart from the tools' illustrative figures */
const usd = v => typeof v !== 'number' ? 'Undisclosed' : v >= 1e9 ? `$${fmt(v / 1e9, 2)}B` : `$${fmt(v / 1e6, 0)}M`;
const month = iso => { const m = /^(\d{4})-(\d{2})/.exec(iso || ''); return m ? `${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+m[2] - 1]} ${m[1]}` : esc(iso || ''); };
const PORTCO_RX = { aa: /aero accessories/i, ar: /arrive/i, tr: /trident/i, sk: /skymark|rampmaster/i, sl: /sky leasing/i };
const portcoOf = (f, id) => (f?.portcos || []).find(c => PORTCO_RX[id].test(c.name || ''));
function firmSection(f) {
  if (!f) return '';
  const a = f.aum || {}, funds = f.funds || [], cs = f.portcos || [], deals = (f.deals || []).slice().sort((x, y) => String(y.date).localeCompare(String(x.date)));
  const yr = String(f.as_of || '').slice(0, 4), inYr = deals.filter(x => String(x.date).startsWith(yr));
  const latest = funds.slice().sort((x, y) => (y.vintage || 0) - (x.vintage || 0))[0];
  const current = cs.filter(c => c.status === 'current').length;
  const kpi = (label, value, sub) => `<div class="sys-kpi"><span class="sys-kpi-label">${label}</span><span class="sys-kpi-value">${value}</span><span class="kpi-sub">${sub}</span></div>`;
  const kinds = t => inYr.filter(x => t.test(x.type || '')).length;
  return `<section class="home-firm">
      <div class="home-h"><h2>ATL Partners</h2><span class="sys-est">reported · as of ${month(f.as_of)}</span></div>
      <div class="firm-kpis">
        ${kpi('Assets under management', a.value_usd ? usd(a.value_usd) : '—', a.value_usd ? `${esc(a.kind || 'reported')}, ${month(a.as_of)}` : 'not on file')}
        ${kpi('Funds', fmt(funds.length), latest ? `latest: ${esc(latest.name)}${latest.status ? ', ' + esc(latest.status) : ''}` : '')}
        ${kpi('Portfolio companies', fmt(current), `current${cs.length > current ? ` · ${cs.length - current} partly or fully exited` : ''}`)}
        ${kpi(`Deals in ${yr}`, fmt(inYr.length), `${kinds(/platform/)} platform · ${kinds(/add-on/)} add-on · ${kinds(/exit/)} exit`)}
      </div>
      ${deals.length ? `<div class="flags-label">Recent deals</div><ul class="deals">${deals.slice(0, 6).map(x => `<li class="deal"><span class="deal-when">${month(x.date)}</span><span class="deal-type">${esc(x.type || '')}</span><span class="deal-main"><b>${esc(x.company || '')}</b>${x.counterparty ? `<small>${esc(x.counterparty)}</small>` : ''}</span><span class="deal-val">${usd(x.value_usd)}</span>${/^https:\/\//.test(x.source || '') ? `<a class="deal-src" href="${esc(x.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` : '<span></span>'}</li>`).join('')}</ul>
      <button type="button" class="link-btn" data-ask="What deals has ATL done this year?">Ask about ATL's deals</button>` : ''}
    </section>`;
}
function portcoNote(c) {
  if (!c) return '';
  const st = c.status && c.status !== 'current' ? `<span class="sys-chip sys-chip--mono co-status">${esc(c.status)}</span>` : '';
  return `<p class="co-atl">${st}ATL since ${month(c.invested)}${c.fund ? ` · ${esc(c.fund)}` : ''}${(c.add_ons || []).length ? ` · ${c.add_ons.length} add-on${c.add_ons.length > 1 ? 's' : ''}` : ''}</p>`;
}

async function renderHome(w) {
  if (w.dataset.ready) return;
  w.dataset.ready = '1';
  w.innerHTML = '<div class="home"><div class="home-loading">Loading the portfolio…</div></div>';
  let d; try { d = await loadData(); } catch { w.innerHTML = '<div class="home"><div class="sys-note">The portfolio data did not load. Reload the page to try again.</div></div>'; delete w.dataset.ready; return; }
  const f = figures(d);
  firmFacts = d.firm || null;
  const flag = (co, when, title, meta, q, tool) => `<li class="flag" data-co="${co}"><span class="flag-when"><b>${when[0]}</b><small>${when[1]}</small></span>
    <span class="flag-main"><span class="flag-title"><span class="sys-dot"></span>${title}</span><span class="flag-meta">${meta}<a href="#${tool}">Open ${esc(SCREENS[tool].co)}</a><button type="button" class="link-btn" data-ask="${esc(q)}">Ask about it</button></span></span></li>`;
  const card = (t, a, b, q) => `<article class="sys-card co-card" data-co="${t.id}">
      <div class="sys-card-label"><span class="sys-dot"></span>${esc(t.co)}<span class="co-tag">${esc(t.tag)}</span></div>
      <div class="co-figs"><div><span class="sys-kpi-label">${a[0]}</span><span class="co-val">${a[1]}</span></div><div><span class="sys-kpi-label">${b[0]}</span><span class="co-val">${b[1]}</span></div></div>
      <p class="co-what">${esc(t.name)}</p>${portcoNote(portcoOf(d.firm, t.id))}
      <div class="co-actions"><a class="sys-btn" href="#${t.id}">Open tool</a>${['aa', 'ar', 'sk', 'sl'].includes(t.id) ? `<a class="sys-btn sys-btn--ghost" href="#globe?show=${t.id}">On the globe</a>` : ''}<button type="button" class="sys-btn sys-btn--ghost" data-ask="${esc(q)}">Ask</button></div>
    </article>`;
  const T = Object.fromEntries(TOOLS.map(t => [t.id, t]));
  w.innerHTML = `<div class="home">
    <section class="hero">
      <div class="hero-kicker"><span class="sys-dot sys-dot--live"></span>${greeting()} · ATL Partners</div>
      <h1 class="hero-title">${words(f.team.length)} bids to team on. ${words(f.hot.length)} airports to pitch.</h1>
      <p class="hero-sub">From the five portfolio tools, data as of Apr 2026.</p>
      <form class="hero-ask" id="hero-ask"><input class="hero-input" name="q" autocomplete="off" placeholder="Ask about the portfolio, a company, a target or an airport"><button class="sys-btn sys-btn--icon hero-go" aria-label="Ask"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg></button></form>
      <div class="hero-chips"><button type="button" class="sys-chip chip-lead" data-ask="Best 3 acquisition targets for Aero">Best 3 acquisition targets for Aero →</button><button type="button" class="sys-chip" data-ask="Which Trident bids should we team on?">Bids to team on</button><button type="button" class="sys-chip" data-ask="Which airlines are on the concern list?">Airlines on watch</button></div>
      <div class="hero-grid">
        <div class="hero-kpis">
          <div class="sys-kpi"><span class="sys-kpi-label">Defense pipeline</span><span class="sys-kpi-value">${money(f.pipeline)}</span><span class="kpi-sub">${fmt(d.tr.length)} open opportunities</span></div>
          <div class="sys-kpi"><span class="sys-kpi-label">MRO targets</span><span class="sys-kpi-value">${fmt(d.aa.length)}</span><span class="kpi-sub">${f.strong} with fit 85+</span></div>
          <div class="sys-kpi"><span class="sys-kpi-label">Jet fuel in territory</span><span class="sys-kpi-value">${fmt(f.fuel, 1)}M</span><span class="kpi-sub">gallons a day, ${fmt(d.sk.length)} airports</span></div>
        </div>
        <div class="hero-flags"><div class="flags-label">Flagged · 4</div><ul class="flags">
          ${flag('tr', [f.team.length, 'bids'], `${f.team.length} Trident bids worth teaming on`, `${money(f.teamValue)} ceiling · `, 'Which Trident bids should we team on?', 'tr')}
          ${flag('sk', [f.hot.length, 'airports'], `${f.hot.length} airports score 85+ for new refuelers`, `Top: ${esc(f.hot.sort((a, b) => b.score - a.score)[0]?.name || '')} · `, 'Top SkyMark airports by score', 'sk')}
          ${flag('sl', [f.concern.length, 'airlines'], `${f.concern.length} airlines on the credit concern list`, `${f.skyAc} fly SKY aircraft · `, 'Which airlines are on the concern list?', 'sl')}
          ${flag('aa', [f.top.fit, 'fit'], `Top MRO target: ${esc(f.top.name)}`, `${esc(f.top.city)}, ${esc(f.top.state)} · `, `Tell me about ${f.top.name}`, 'aa')}
        </ul></div>
      </div>
    </section>
    ${firmSection(d.firm)}
    <section class="home-cos">
      <div class="home-h"><h2>Five companies</h2><span class="sys-est sys-est--illus">tool figures illustrative</span></div>
      <div class="co-grid">
        ${card(T.aa, ['Targets', fmt(d.aa.length)], ['Fit 85+', fmt(f.strong)], 'Tell me about Aero Accessories')}
        ${card(T.ar, ['Carriers', fmt(d.ar.length)], ['Tier 1', fmt(f.tier1)], 'Tell me about Arrive Logistics')}
        ${card(T.tr, ['Pipeline', money(f.pipeline)], ['To team on', fmt(f.team.length)], 'Tell me about Trident Solutions')}
        ${card(T.sk, ['Airports', fmt(d.sk.length)], ['Fuel / day', fmt(f.fuel, 1) + 'M gal'], 'Tell me about SkyMark + Rampmaster')}
        ${card(T.sl, ['Airlines', fmt(d.sl.length)], ['On concern list', fmt(f.concern.length)], 'Tell me about SKY Leasing')}
        <article class="sys-card co-card co-globe"><div class="sys-card-label">${RAIL_ICON.globe}Globe</div><p class="co-what">Targets, carriers, airports and airlines on one globe, with tours and live weather.</p><div class="co-actions"><a class="sys-btn" href="#globe">Open the globe</a><a class="sys-btn sys-btn--ghost" href="#globe?tour=overview">Take the tour</a></div></article>
      </div>
    </section>
  </div>`;
  w.querySelector('#hero-ask').addEventListener('submit', e => { e.preventDefault(); const q = e.target.q.value.trim(); if (q) { ask?.open(q); e.target.q.value = ''; } });
}
content.addEventListener('click', e => { const b = e.target.closest('[data-ask]'); if (b) { e.preventDefault(); ask?.open(b.dataset.ask); } });

/* ── Globe ───────────────────────────────────────────────────────────────── */
let globe = null, globeP = null;
async function renderGlobe(w, params) {
  const go = g => {
    g.resize?.();
    const lat = parseFloat(params.get('lat')), lng = parseFloat(params.get('lng'));
    if (params.get('tour')) g.tour(params.get('tour'));
    else if (!isNaN(lat) && !isNaN(lng)) g.fly({ lat, lng, zoom: parseFloat(params.get('zoom')) || 7, label: params.get('label') || '' });
    else if (params.get('show')) { const t = { aa: 'aa-top', ar: 'ar-tier1', sk: 'sk-top', sl: 'sl-concern' }[params.get('show')]; if (t) g.tour(t); }
  };
  if (globe) { requestAnimationFrame(() => go(globe)); return; }
  if (!globeP) {
    w.innerHTML = '<div class="frame-loader"><div class="bar"></div><span>Loading the globe</span></div>';
    globeP = Promise.all([import('./globe.js'), loadData(), cssOnce('assets/globe.css')]).then(async ([m, d]) => {
      w.innerHTML = '';
      const host = document.createElement('div'); host.className = 'globe-host'; w.appendChild(host);
      globe = await m.mountGlobe(host, { data: d, theme: ATLTheme.get(), onOpen: (tool, q) => { location.hash = `${tool}?q=${encodeURIComponent(q || '')}`; } });
      ATLTheme.onChange(t => globe?.setTheme(t));
      addEventListener('resize', () => { if (current === 'globe') globe?.resize(); });
      return globe;
    }).catch(err => { console.warn('[globe]', err); globeP = null; w.innerHTML = '<div class="home"><div class="sys-note">The globe could not load. Check the connection and open it again.</div></div>'; });
  }
  const g = await globeP; if (g && current === 'globe') go(g);
}
function cssOnce(href) {
  if (document.querySelector(`link[href="${href}"]`)) return Promise.resolve();
  return new Promise(res => { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; l.onload = l.onerror = res; document.head.appendChild(l); });
}

/* ── Sources and Method drawer ───────────────────────────────────────────── */
var firmFacts;   // set by Home once the data has loaded; the drawer lists its sources. var without a value, so load order cannot reset it
function firmSources(f) {
  const seen = new Map();
  const add = (u, what) => { if (/^https:\/\//.test(u || '') && !seen.has(u)) seen.set(u, what); };
  add(f.aum?.source, 'Assets under management');
  (f.funds || []).forEach(x => add(x.source, x.name));
  (f.portcos || []).forEach(c => { add(c.source, c.name); (c.add_ons || []).forEach(a => add(a.source, `${c.name}: ${a.name}`)); });
  (f.deals || []).forEach(x => add(x.source, `${x.company} (${x.type})`));
  (f.firm?.sources || []).forEach(u => add(u, 'The firm'));
  return [...seen].map(([u, what]) => { let h = u; try { h = new URL(u).hostname.replace(/^www\./, ''); } catch { /* keep */ } return `<li><b>${esc(what)}</b><span><a href="${esc(u)}" target="_blank" rel="noopener">${esc(h)}</a></span></li>`; }).join('');
}
function fillDrawer(kind) {
  const s = SCREENS[current];
  drawerTitle.textContent = kind === 'src' ? 'Sources' : 'Method';
  const firm = current === 'home' && firmFacts;
  drawerBody.innerHTML = kind === 'src'
    ? `${firm ? `<p class="side-kicker">ATL Partners · reported, as of ${esc(firmFacts.as_of || '')}</p><ol class="src-list">${firmSources(firmFacts)}</ol>` : ''}<p class="side-kicker"${firm ? ' style="margin-top:18px"' : ''}>${esc(isTool(current) ? s.co : firm ? 'The five tools' : s.name)}</p><ol class="src-list">${s.sources.map(([n, d]) => `<li><b>${esc(n)}</b><span>${esc(d)}</span></li>`).join('')}</ol><p class="side-foot">${firm ? 'Firm figures are reported, with the dates above. ' : ''}Tool figures are illustrative model data, compiled Apr 2026.</p>`
    : `<p class="side-kicker">${esc(isTool(current) ? s.co : s.name)}</p><p class="method-text">${esc(s.method)}</p>`;
}
content.addEventListener('click', e => { const b = e.target.closest('[data-drawer-open]'); if (b) { e.preventDefault(); if (drawerKind !== b.dataset.drawerOpen) openDrawer(b.dataset.drawerOpen); } });
function openDrawer(kind) {
  if (drawerKind === kind) return closeDrawer();
  ask?.close();
  drawerKind = kind; fillDrawer(kind);
  drawer.classList.add('open'); drawer.setAttribute('aria-hidden', 'false');
  document.querySelectorAll('.drawer-btn').forEach(b => { const on = b.dataset.drawer === kind; b.setAttribute('aria-expanded', on); b.classList.toggle('on', on); });
}
function closeDrawer() {
  drawerKind = null; drawer.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true');
  document.querySelectorAll('.drawer-btn').forEach(b => { b.setAttribute('aria-expanded', 'false'); b.classList.remove('on'); });
}
document.querySelectorAll('.drawer-btn').forEach(b => b.addEventListener('click', () => openDrawer(b.dataset.drawer)));
$('#drawer-close').addEventListener('click', closeDrawer);

/* ── ⌘K search ───────────────────────────────────────────────────────────── */
const pal = document.createElement('div');
pal.className = 'palette'; pal.hidden = true;
pal.innerHTML = `<div class="pal-box" role="dialog" aria-modal="true" aria-label="Search">
  <div class="pal-in"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/></svg><input id="pal-q" autocomplete="off" spellcheck="false" placeholder="Search companies, targets, airports, carriers, programs" aria-controls="pal-list"><kbd class="sys-kbd">Esc</kbd></div>
  <ul class="pal-list" id="pal-list" role="listbox"></ul>
  <div class="pal-foot"><span><kbd class="sys-kbd">↑</kbd><kbd class="sys-kbd">↓</kbd> Move</span><span><kbd class="sys-kbd">↵</kbd> Open</span></div></div>`;
document.body.appendChild(pal);
const palQ = pal.querySelector('#pal-q'), palList = pal.querySelector('#pal-list');
let palItems = [], palSel = 0;

function staticItems() {
  return [
    ...VIEWS.map(v => ({ kind: 'Screen', label: v.id === 'home' ? 'Home · Portfolio overview' : v.name, run: () => { location.hash = v.id; } })),
    ...TOOLS.map(t => ({ kind: 'Screen', co: t.id, label: t.co, sub: t.name, run: () => { location.hash = t.id; } })),
    { kind: 'Action', label: 'Ask a question', run: () => ask?.open() },
    { kind: 'Action', label: 'Open Sources', run: () => openDrawer('src') },
    { kind: 'Action', label: 'Open Method', run: () => openDrawer('method') },
    { kind: 'Action', label: `Switch to ${ATLTheme.get() === 'dark' ? 'light' : 'dark'} theme`, run: () => ATLTheme.toggle() },
    { kind: 'Action', label: 'Take the globe tour', run: () => { location.hash = 'globe?tour=overview'; } },
  ];
}
function recordItems(q, d) {
  const n = q.toLowerCase(), out = [];
  const hit = (...f) => f.some(v => v && String(v).toLowerCase().includes(n));
  const geo = r => r.lat != null ? () => { location.hash = `globe?lat=${r.lat}&lng=${r.lng}&zoom=${r.geo ? 4 : 8}&label=${encodeURIComponent(r.name)}`; } : null;
  for (const r of d.aa) if (hit(r.name, r.city)) out.push({ kind: 'Target', co: 'aa', label: r.name, sub: `${r.city}, ${r.state} · fit ${r.fit}`, run: () => { location.hash = `aa?q=${encodeURIComponent(r.name)}`; }, alt: geo(r) });
  for (const r of d.sk) if (hit(r.name, r.city, r.code)) out.push({ kind: 'Airport', co: 'sk', label: `${r.code} · ${r.name}`, sub: `${r.city}, ${r.state} · score ${r.score}`, run: () => { location.hash = `sk?q=${encodeURIComponent(r.code)}`; }, alt: geo(r) });
  for (const r of d.ar) if (hit(r.name, r.city)) out.push({ kind: 'Carrier', co: 'ar', label: r.name, sub: `${r.city}, ${r.state} · ${r.tier}`, run: () => { location.hash = `ar?q=${encodeURIComponent(r.name)}`; }, alt: geo(r) });
  for (const r of d.sl) if (hit(r.name, r.iata, r.country)) out.push({ kind: 'Airline', co: 'sl', label: r.name, sub: `${r.country} · ${r.drift}`, run: () => { location.hash = `sl?q=${encodeURIComponent(r.name)}`; }, alt: geo(r) });
  for (const r of d.tr) if (hit(r.name, r.agency, r.incumbent)) out.push({ kind: 'Program', co: 'tr', label: r.name, sub: `${r.agency} · ${money(r.value_m)} · due ${r.due}`, run: () => { location.hash = `tr?q=${encodeURIComponent(r.name.slice(0, 40))}`; } });
  // names that start with the query first
  return out.sort((a, b) => (b.label.toLowerCase().startsWith(n) - a.label.toLowerCase().startsWith(n))).slice(0, 12);
}
async function palRender() {
  const q = palQ.value.trim();
  const base = staticItems().filter(i => !q || (i.label + ' ' + (i.sub || '')).toLowerCase().includes(q.toLowerCase()));
  let recs = [];
  if (q.length >= 2) { try { recs = recordItems(q, await loadData()); } catch { /* data later */ } }
  palItems = [...base, ...recs];
  if (q.length >= 2) palItems.push({ kind: 'Ask', label: `Ask: “${q}”`, run: () => ask?.open(q) });
  palSel = Math.min(palSel, Math.max(0, palItems.length - 1));
  palList.innerHTML = palItems.length ? palItems.map((it, i) => `<li role="option" class="pal-item${i === palSel ? ' sel' : ''}" data-i="${i}" ${it.co ? `data-co="${it.co}"` : ''} aria-selected="${i === palSel}">
      <span class="pal-kind"><span class="sys-dot"></span>${it.kind}</span><span class="pal-label">${esc(it.label)}${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</span>${it.alt ? '<button type="button" class="pal-alt" data-alt="' + i + '" title="Show on the globe">Globe</button>' : ''}</li>`).join('')
    : '<li class="pal-empty">Nothing found. Press ↵ to ask instead.</li>';
}
function palMove(dlt) { if (!palItems.length) return; palSel = (palSel + dlt + palItems.length) % palItems.length; palList.querySelectorAll('.pal-item').forEach((li, i) => { li.classList.toggle('sel', i === palSel); li.setAttribute('aria-selected', i === palSel); if (i === palSel) li.scrollIntoView({ block: 'nearest' }); }); }
function palRun(i, alt) { const it = palItems[i]; palClose(); if (it) (alt && it.alt ? it.alt : it.run)(); }
function palOpen() { pal.hidden = false; palQ.value = ''; palSel = 0; palRender(); requestAnimationFrame(() => palQ.focus()); }
function palClose() { pal.hidden = true; }
palQ.addEventListener('input', () => { palSel = 0; palRender(); });
palQ.addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { e.preventDefault(); palMove(1); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); palMove(-1); }
  else if (e.key === 'Enter') { e.preventDefault(); if (palItems.length) palRun(palSel); else if (palQ.value.trim()) { const q = palQ.value.trim(); palClose(); ask?.open(q); } }
  else if (e.key === 'Escape') palClose();
});
palList.addEventListener('click', e => { const a = e.target.closest('[data-alt]'); if (a) return palRun(+a.dataset.alt, true); const li = e.target.closest('.pal-item'); if (li) palRun(+li.dataset.i); });
pal.addEventListener('mousedown', e => { if (e.target === pal) palClose(); });
$('#search-btn').addEventListener('click', palOpen);

/* ── keys ────────────────────────────────────────────────────────────────── */
function keys(e) {
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); pal.hidden ? palOpen() : palClose(); }
  else if (mod && e.key.toLowerCase() === 'j') { e.preventDefault(); ask?.toggle(); }
  else if (e.key === 'Escape' && pal.hidden) { if (drawerKind) closeDrawer(); else if (ask?.isOpen()) ask.close(); }
}
addEventListener('keydown', keys);
// the shortcuts work while focus is inside a tool too (same origin)
function hookFrame(f) { try { f.contentWindow.addEventListener('keydown', keys); } catch { /* not ready */ } }
new MutationObserver(() => document.querySelectorAll('iframe').forEach(f => { if (!f.dataset.keys) { f.dataset.keys = '1'; f.addEventListener('load', () => hookFrame(f)); } })).observe(content, { childList: true, subtree: true });

/* ── frame bits ──────────────────────────────────────────────────────────── */
$('#theme-btn').addEventListener('click', () => ATLTheme.toggle());
const clock = $('#clock');
const tick = () => { const d = new Date(); clock.textContent = d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' }) + ' · ' + d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }); };
tick(); setInterval(tick, 30000);

/* ── start ───────────────────────────────────────────────────────────────── */
buildRail();
ask = Ask.mount({
  panel: $('#ask-panel'), button: $('#ask-btn'), live: $('#ask-live'), data: loadData,
  onOpen: () => closeDrawer(),
  context: () => { const s = SCREENS[current]; return { view: isTool(current) ? `${s.co}: ${s.name}` : s.name, screen: screenText() }; },
});
/* what is on screen, as text, for the hosted assistant (the tool's visible rows, capped) */
function screenText() {
  try {
    if (isTool(current)) { const doc = document.getElementById('frame-' + current)?.contentDocument; return (doc?.body?.innerText || '').replace(/\n{2,}/g, '\n').slice(0, 12000); }
    return (document.getElementById('wrap-' + current)?.innerText || '').slice(0, 6000);
  } catch { return ''; }
}
addEventListener('hashchange', show);
show();
