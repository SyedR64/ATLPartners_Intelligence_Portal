/* Local signals: what the company tools say is moving, one row per signal, by company. Every reading comes from the
   five tools' sample data (Apr 2026) except the weather row, which reads NOAA's live alert counts. Market feeds the
   portal does not have (flight hours, freight rates, defense budgets, airport budgets, lease rates) are listed as
   "Not on file" so the gaps are visible, never filled with made-up numbers. */
import { SAMPLE, LIVE } from './copy.js?v=20261208p';

const TOOLS_AS_OF = 'Apr 2026';
const CO = {
  aa: { name: 'Aero Accessories', tool: 'Repair-station targets' },
  ar: { name: 'Arrive Logistics', tool: 'Carrier accounts' },
  tr: { name: 'Trident Solutions', tool: 'Federal opportunities' },
  sk: { name: 'SkyMark + Rampmaster', tool: 'Airport fueling territory' },
  sl: { name: 'SKY Leasing', tool: 'Airline placements' },
};
const STATUS = { act: ['Act', 'good'], watch: ['Watch', 'info'], none: ['Not on file', 'soft'] };
const NWS = 'https://api.weather.gov/alerts/active/count';
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ''); return m ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : ''; };
const dot = co => `<span class="sys-dot" style="--co:var(--co-${co})" aria-hidden="true"></span>`;
const count = (a, f) => a.filter(f).length;
const top = (a, k) => Object.entries(a.reduce((m, r) => (m[r[k]] = (m[r[k]] || 0) + 1, m), {})).sort((x, y) => y[1] - x[1])[0] || [null, 0];

/** The signals, built from the tool data. A row: { co, signal, reading, status, next, href, data } (data 'sample' | 'live' | 'none'). */
function build(d, today) {
  const aa = d.aa || [], ar = d.ar || [], tr = d.tr || [], sk = d.sk || [], sl = d.sl || [];
  const rows = [];
  const add = (co, signal, reading, status, next, href, data = 'sample') => rows.push({ id: `${co}:${rows.length}`, co, signal, reading, status, next, href, data });
  const tool = (co, q) => `#/${co}/tool${q ? `?q=${encodeURIComponent(q)}` : ''}`;

  if (aa.length) {
    const hi = count(aa, r => r.fit >= 90), st = s => count(aa, r => r.state === s);
    add('aa', 'Targets with fit 90 or more', `${hi} of ${aa.length}`, hi ? 'act' : 'watch', 'Work the top of the target list', tool('aa'));
    add('aa', 'Targets in the add-on states', `FL ${st('FL')} · NY ${st('NY')} · PA ${st('PA')}`, 'watch', 'Compare with the towns of past add-ons', tool('aa'));
  }
  add('aa', 'Flight hours and repair demand', 'Not on file', 'none', 'Connect a flight-activity feed', '#/connect/overview', 'none');

  if (ar.length) {
    const t1 = count(ar, r => r.tier === 'Tier 1'), [vert, vn] = top(ar, 'vertical');
    add('ar', 'Tier 1 carrier accounts', `${t1} of ${ar.length}`, 'act', 'Review Tier 1 account coverage', tool('ar'));
    add('ar', 'Largest vertical', `${vert} · ${vn} accounts`, 'watch', 'Check share of spend in that vertical', tool('ar'));
  }
  add('ar', 'Truckload rates and diesel', 'Not on file', 'none', 'Connect a freight-rate feed', '#/connect/overview', 'none');

  if (tr.length) {
    const team = count(tr, r => r.rec === 'Team'), dues = tr.map(r => r.due).filter(Boolean).sort(), last = dues[dues.length - 1];
    const open = count(tr, r => r.due && r.due >= today);
    add('tr', 'Bids marked Team', `${team} of ${tr.length}`, 'act', 'Line up teaming partners', tool('tr', 'Team'));
    add('tr', 'Bids still open', open ? `${open} of ${tr.length}` : `None · last due ${day(last)}`, open ? 'act' : 'watch', open ? 'Prioritise by due date' : 'Refresh the opportunity list', tool('tr'));
  }
  add('tr', 'Defense budget and awards', 'Not on file', 'none', 'Connect a contract-award feed', '#/connect/overview', 'none');

  if (sk.length) {
    const pursue = sk.filter(r => /^Pursue/.test(r.rec || '')), [next] = top(pursue, 'next');
    const com = count(sk, r => r.egse === 'Committed'), con = count(sk, r => r.egse === 'Considering');
    add('sk', 'Airports to pursue', `${pursue.length} of ${sk.length}`, 'act', next || 'Book discovery calls', tool('sk', 'Pursue'));
    add('sk', 'Committed to electric ground equipment', `${com} committed · ${con} considering`, 'watch', 'Lead with electric refuelers there', tool('sk', 'Committed'));
    add('sk', 'Weather alerts in Pursue states', 'Loading', 'watch', 'Check delivery and service schedules', '#/globe/view', 'live');
  }
  add('sk', 'Airport capital budgets', 'Not on file', 'none', 'Connect an airport-funding feed', '#/connect/overview', 'none');

  if (sl.length) {
    const concern = count(sl, r => r.drift === 'Concern'), watch = count(sl, r => r.drift === 'Watch');
    const y = new Date(today); y.setFullYear(y.getFullYear() + 1); const yr = y.toISOString().slice(0, 10);
    const ending = count(sl, r => r.expiry && r.expiry >= today && r.expiry <= yr), prospects = count(sl, r => r.status === 'Prospect');
    add('sl', 'Airlines on Concern', `${concern} · ${watch} more on Watch`, concern ? 'act' : 'watch', 'Review exposure to these lessees', tool('sl', 'Concern'));
    add('sl', 'Leases ending in 12 months', `${ending} airlines`, ending ? 'act' : 'watch', 'Start remarketing early', tool('sl'));
    add('sl', 'Prospects', `${prospects} airlines`, 'watch', 'Qualify the prospects', tool('sl', 'Prospect'));
  }
  add('sl', 'Lease rates and aircraft values', 'Not on file', 'none', 'Connect an aircraft-value feed', '#/connect/overview', 'none');
  return rows;
}

async function overview(ctx) {
  const { el, ui, esc, data, app, live, inspector } = ctx;
  el.innerHTML = ui.loading();
  const atl = await data.research('atl');
  if (!atl) { el.innerHTML = `${ui.pageHead({ title: 'Local signals' })}${ui.note('The tool data could not load.', 'warn')}`; return; }
  injectCss();
  const today = new Date().toISOString().slice(0, 10);
  const rows = build(atl, today);
  const by = s => rows.filter(r => r.status === s).length;
  const sk = atl.sk || [], sl = atl.sl || [], tr = atl.tr || [], ar = atl.ar || [];
  const pursueStates = [...new Set(sk.filter(r => /^Pursue/.test(r.rec || '')).map(r => r.state).filter(Boolean))];

  const kpi = (label, v, sub, co) => ({ label, value: `${esc(String(v))}${SAMPLE}`, sub, color: co ? `var(--co-${co})` : undefined });
  el.innerHTML = `${ui.pageHead({
      title: 'Local signals',
      sub: `${by('act')} signals to act on, ${by('watch')} to watch, ${by('none')} market feeds not on file.`,
    })}
    ${ui.kpis([
      kpi('Airports to pursue', count(sk, r => /^Pursue/.test(r.rec || '')), 'SkyMark + Rampmaster', 'sk'),
      kpi('Airlines on Concern', count(sl, r => r.drift === 'Concern'), 'SKY Leasing', 'sl'),
      kpi('Bids to team on', count(tr, r => r.rec === 'Team'), 'Trident Solutions', 'tr'),
      kpi('Tier 1 carriers', count(ar, r => r.tier === 'Tier 1'), 'Arrive Logistics', 'ar'),
      { label: 'Weather alerts', value: `<span data-wx>…</span>${LIVE}`, sub: `In the ${pursueStates.length} states with Pursue airports` },
    ])}
    ${ui.panel({ title: 'Signals by company', sub: 'Click a row for the reading and the next step', actions: '<div data-seg></div>', body: '<div data-tbl></div>', cls: 'sg-panel' })}
    <p class="sys-src" data-method>Readings come from the company tools' sample data (${TOOLS_AS_OF}). Act: the tool flags records ready for action. Watch: worth tracking. Not on file: the market feed is not connected, so no number is shown.</p>`;

  const $tbl = el.querySelector('[data-tbl]');
  const chip = s => `<span class="sys-chip sys-chip--${STATUS[s][1]}">${STATUS[s][0]}</span>`;
  const reading = r => r.data === 'none' ? '<span class="text-2">Not on file</span>' : `<span class="sys-num">${esc(r.reading)}</span>${r.data === 'live' ? LIVE : SAMPLE}`;
  const open = r => inspector.open({
    title: esc(r.signal), sub: esc(CO[r.co].name), color: `var(--co-${r.co})`,
    sections: [
      { label: 'Reading', html: ui.kv({ Reading: reading(r), Status: chip(r.status), Source: r.data === 'live' ? 'NOAA National Weather Service, live' : r.data === 'none' ? 'No feed connected' : `${esc(CO[r.co].tool)} tool, sample ${TOOLS_AS_OF}` }) },
      { label: 'Next step', html: `<p>${esc(r.next)}</p>` },
    ],
    actions: [{ label: r.data === 'none' ? 'Connections' : r.data === 'live' ? 'Open the globe' : `Open ${CO[r.co].tool.toLowerCase()}`, href: r.href }],
  });
  let co = 'all', t = null;
  const shown = () => co === 'all' ? rows : rows.filter(r => r.co === co);
  const columns = [
    { key: 'co', label: 'Company', fmt: (v, r) => `<span class="sg-co">${dot(r.co)}${esc(CO[r.co].name)}</span>`, sort: (a, b) => CO[a.co].name.localeCompare(CO[b.co].name) },
    { key: 'signal', label: 'Signal', wrap: true, fmt: v => esc(v) },
    { key: 'reading', label: 'Reading', fmt: (v, r) => reading(r) },
    { key: 'status', label: 'Status', fmt: v => chip(v), sort: (a, b) => 'act watch none'.indexOf(a.status) - 'act watch none'.indexOf(b.status) },
    { key: 'next', label: 'Next step', wrap: true, fmt: (v, r) => r.status === 'none' ? `<span class="text-2">${esc(v)}</span>` : esc(v) },
  ];
  const draw = () => { if (t) t.update(shown()); else t = ui.table($tbl, { columns, rows: shown(), pageSize: 40, onRow: open, rowKey: r => r.id }); };
  ui.seg(el.querySelector('[data-seg]'), [{ value: 'all', label: 'All five' }, ...Object.entries(CO).map(([k, c]) => ({ value: k, label: c.name.split(' ')[0] }))], co, v => { co = v; draw(); });
  draw();

  ui.setAsOf(`${TOOLS_AS_OF} · sample`);
  ui.addSource(`<p><b>Company tools</b></p><p class="sys-src">Repair-station targets, carrier accounts, federal opportunities, airport fueling territory and airline placements. Sample data, ${TOOLS_AS_OF}.</p>`);
  ui.addSource(`<p>${ui.source('NOAA National Weather Service, active alerts', 'https://www.weather.gov/documentation/services-web-api')}</p><p class="sys-src">Live count of active alerts by state.</p>`);
  app.index(rows.filter(r => r.status !== 'none').map(r => ({ label: r.signal, sub: `${CO[r.co].name} · Local signals`, href: '#/signals/overview', kind: 'Signal', color: `var(--co-${r.co})` })));

  // the one live reading: NOAA alert counts in the states where the tool marks airports Pursue
  try {
    const j = await live.fetchJSON(NWS, { ttl: 10 * 60e3, headers: { Accept: 'application/ld+json' } });
    const n = pursueStates.reduce((s, st) => s + (Number(j?.areas?.[st]) || 0), 0);
    const hit = pursueStates.filter(st => Number(j?.areas?.[st]) > 0);
    const w = rows.find(r => r.data === 'live'); if (w) { w.reading = `${n} alerts in ${hit.length} states`; w.status = n ? 'act' : 'watch'; }
    const $wx = el.querySelector('[data-wx]'); if ($wx) $wx.textContent = String(n);
  } catch (e) {
    console.debug('[signals] weather', e?.message || e);
    const w = rows.find(r => r.data === 'live'); if (w) { w.reading = 'Not available right now'; }
    const $wx = el.querySelector('[data-wx]'); if ($wx) $wx.textContent = '–';
  }
  if (el.isConnected && t) draw();
}

let cssDone = false;
function injectCss() {
  if (cssDone) return; cssDone = true;
  const s = document.createElement('style');
  s.textContent = `.sg-panel{margin-top:16px}
.sg-co{display:inline-flex;align-items:center;gap:8px;white-space:nowrap}
.sg-panel .sys-table td .sys-est{margin-left:6px}
@media (max-width:640px){.sg-panel .sys-table th:nth-child(5),.sg-panel .sys-table td:nth-child(5){display:none}.sg-panel .panel-head{flex-wrap:wrap}}`;
  document.head.appendChild(s);
}

export default {
  id: 'signals', name: 'Local signals', tag: 'Signals', color: 'var(--sys-brand)',
  tagline: 'What the company tools say is moving',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
