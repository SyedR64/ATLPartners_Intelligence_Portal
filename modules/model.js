/* Acquisition model: a buyout with add-ons, a roll-up and two sensitivity tables, worked from the visitor's own inputs.
   Nothing here is an ATL figure: ATL discloses no revenue, EBITDA, prices or debt for its companies, so the model has no
   company presets and no market benchmarks. It opens on round example inputs, labelled as such; every output is an
   estimate and carries est. The maths is Broad Sky OS's model (modules/deal-lib.js there: irr, lbo, rollup, sensTable,
   solveEntry), ported unchanged. A link carries the inputs (#/model/overview?rev=…), and the year table exports as CSV. */
import { EST } from './copy.js?v=20261209l';

const injectCss = () => { if (!document.getElementById('css-model')) { const l = document.createElement('link'); l.id = 'css-model'; l.rel = 'stylesheet'; l.href = 'modules/model.css?v=20261209l'; document.head.appendChild(l); } };

/* ── the maths (from Broad Sky OS deal-lib.js) ── */
const H = 7;   // horizon in years; the exit year is 2 to 7
const clampYrs = v => Math.max(2, Math.min(H, Math.round(v || 5)));
const fin = v => typeof v === 'number' && isFinite(v);
function irr(cfs) {
  if (!cfs.some(c => c > 0) || !cfs.some(c => c < 0)) return null;
  const npv = r => cfs.reduce((s, c, t) => s + c / Math.pow(1 + r, t), 0);
  const d = r => cfs.reduce((s, c, t) => s - t * c / Math.pow(1 + r, t + 1), 0);
  let r = 0.15;
  for (let i = 0; i < 60; i++) { const f = npv(r), g = d(r); if (!fin(f) || !fin(g) || g === 0) break; const nr = r - f / g; if (!fin(nr) || nr <= -0.9999) break; if (Math.abs(nr - r) < 1e-10) return nr; r = nr; }
  let lo = -0.9999, hi = 10, flo = npv(lo), fhi = npv(hi);
  if (!fin(flo) || !fin(fhi) || flo * fhi > 0) return null;
  for (let i = 0; i < 200; i++) { const m = (lo + hi) / 2, fm = npv(m); if (Math.abs(fm) < 1e-9) return m; if (flo * fm < 0) { hi = m; fhi = fm; } else { lo = m; flo = fm; } }
  return (lo + hi) / 2;
}
function lbo(p) {
  const N = clampYrs(p.yrs), g = p.gr / 100, m0 = p.mg / 100, dm = p.dm / 100, r = p.ir / 100, conv = p.cc / 100, adp = p.ad / 100, fee = p.fee / 100;
  const z = () => new Array(H + 1).fill(0);
  const o = { N, yr: [...Array(H + 1).keys()], rev: z(), mgn: z(), org: z(), add: z(), ebitda: z(), buy: z(), adebt: z(), aeq: z(), int: z(), cash: z(), nd: z(), cf: z() };
  for (let y = 0; y <= H; y++) {
    o.rev[y] = y ? o.rev[y - 1] * (1 + g) : p.rev;
    o.mgn[y] = m0 + dm * y;
    o.org[y] = o.rev[y] * o.mgn[y];
    o.add[y] = y ? o.add[y - 1] * (1 + g) + (y >= 2 && y <= N ? p.ae : 0) : 0;
    o.ebitda[y] = o.org[y] + o.add[y];
    o.buy[y] = y && y <= N - 1 ? p.ae * p.am : 0;
    o.adebt[y] = o.buy[y] * adp;
    o.aeq[y] = o.buy[y] - o.adebt[y];
    o.int[y] = y ? Math.max(0, o.nd[y - 1]) * r : 0;
    o.cash[y] = y ? o.ebitda[y] * conv - o.int[y] : 0;
    o.nd[y] = y ? o.nd[y - 1] - o.cash[y] + o.adebt[y] : o.ebitda[0] * p.lev;
    o.cf[y] = y === 0 ? -(o.ebitda[0] * p.em * (1 + fee) - o.nd[0]) : y < N ? -o.aeq[y] : y === N ? o.ebitda[y] * p.xm - o.nd[y] - o.aeq[y] : 0;
  }
  o.ev0 = o.ebitda[0] * p.em; o.fees = o.ev0 * fee; o.debt0 = o.nd[0]; o.eq0 = o.ev0 + o.fees - o.debt0;
  o.addEq = o.aeq.reduce((s, v) => s + v, 0); o.totalEq = o.eq0 + o.addEq; o.addSpend = o.buy.reduce((s, v) => s + v, 0);
  o.exitE = o.ebitda[N]; o.exitEV = o.exitE * p.xm; o.exitND = o.nd[N]; o.exitEq = o.exitEV - o.exitND;
  o.moic = o.totalEq > 0 ? o.exitEq / o.totalEq : null;
  o.irr = o.eq0 > 0 ? irr(o.cf) : null;
  const cashIn = o.cash.slice(1, N + 1).reduce((s, v) => s + v, 0);
  o.bridge = [
    { label: 'Earnings growth', v: (o.exitE - o.ebitda[0]) * p.em, note: 'EBITDA added, valued at the entry multiple' },
    { label: 'Exit multiple versus entry', v: (p.xm - p.em) * o.exitE, note: 'Selling at a higher or lower multiple' },
    { label: 'Cash that repaid debt', v: cashIn, note: 'Operating cash after interest' },
    { label: 'Paid for add-ons', v: -o.addSpend, note: 'Price of the companies bought' },
    { label: 'Deal fees', v: -o.fees, note: 'Paid at entry' },
  ];
  o.gain = o.exitEq - o.totalEq;
  return o;
}
function rollup(p) {
  const n = Math.max(0, Math.round(p.n)), g = p.gr / 100, N = clampYrs(p.yrs);
  const o = { n };
  o.coEV = p.ce * p.cm; o.addE = n * p.ra; o.addPrice = o.addE * p.rm; o.integ = n * p.ic;
  o.cost = o.coEV + o.addPrice + o.integ;
  o.pfE = p.ce + o.addE;
  o.blended = o.pfE ? (o.coEV + o.addPrice) / o.pfE : null;
  o.grownE = o.pfE * Math.pow(1 + g, N);
  o.synE = o.addE * p.syn / 100;
  o.exitE = o.grownE + o.synE; o.exitEV = o.exitE * p.rx;
  o.created = o.exitEV - o.cost;
  o.parts = [
    { label: 'Multiple arbitrage', v: o.blended == null ? 0 : (p.rx - o.blended) * o.pfE, note: 'Bought at the blended multiple, sold at the exit multiple' },
    { label: 'Operating growth', v: (o.grownE - o.pfE) * p.rx, note: `EBITDA growth over ${N} years, valued at exit` },
    { label: 'Synergies', v: o.synE * p.rx, note: 'Extra EBITDA from combining, valued at exit' },
    { label: 'Integration cost', v: -o.integ, note: 'One-off cost to merge each add-on' },
  ];
  o.onCost = o.cost ? o.exitEV / o.cost : null;
  o.steps = [];
  for (let k = 0; k <= Math.min(n, 12); k++) { const e = p.ce + k * p.ra, c = o.coEV + k * p.ra * p.rm; o.steps.push({ k, ebitda: e, paid: c, blended: e ? c / e : null }); }
  return o;
}
const SENS = {
  irr: { rowKey: 'em', colKey: 'xm', rowStep: 1, colStep: 1, rowLabel: 'Entry multiple', colLabel: 'Exit multiple', out: 'irr' },
  moic: { rowKey: 'gr', colKey: 'dm', rowStep: 2, colStep: 0.5, rowLabel: 'Revenue growth', colLabel: 'Margin gain a year', out: 'moic' },
};
const OFFS = [-2, -1, 0, 1, 2];
const sensAxis = (base, step, key) => OFFS.map(o => key === 'em' || key === 'xm' ? Math.max(1, base + o * step) : base + o * step);
function sensTable(p, spec) {
  const rows = sensAxis(p[spec.rowKey], spec.rowStep, spec.rowKey), cols = sensAxis(p[spec.colKey], spec.colStep, spec.colKey);
  return { rows, cols, cells: rows.map(rv => cols.map(cv => lbo({ ...p, [spec.rowKey]: rv, [spec.colKey]: cv })[spec.out])) };
}
function solveEntry(p, target) {
  const f = em => { const r = lbo({ ...p, em }); return r.irr == null ? -1 : r.irr; };
  let lo = Math.max(1, p.lev / (1 + p.fee / 100) + 0.05), hi = 40;
  if (f(lo) < target) return null;
  if (f(hi) >= target) return hi;
  for (let i = 0; i < 60; i++) { const m = (lo + hi) / 2; if (f(m) >= target) lo = m; else hi = m; }
  return lo;
}

/* ── inputs: round examples, not ATL or market figures ── */
const INPUTS = [
  ['The company', [['rev', 'Revenue', '$M', 100, 0, 1e5, 1], ['mg', 'EBITDA margin', '%', 15, -50, 90, 0.5], ['gr', 'Revenue growth a year', '%', 5, -30, 60, 0.5], ['dm', 'Margin gain a year', 'pts', 0.5, -5, 5, 0.1]]],
  ['Price and debt', [['em', 'Entry multiple', 'x EBITDA', 10, 1, 40, 0.25], ['lev', 'Debt at entry', 'x EBITDA', 4, 0, 10, 0.25], ['ir', 'Interest rate', '%', 9, 0, 30, 0.25], ['fee', 'Deal fees', '% of price', 2, 0, 10, 0.25], ['cc', 'EBITDA turned to cash', '%', 60, 0, 100, 1]]],
  ['Add-ons and exit', [['ae', 'EBITDA bought each year', '$M', 2, 0, 1e4, 0.5], ['am', 'Add-on multiple', 'x EBITDA', 6, 1, 40, 0.25], ['ad', 'Add-on price paid with debt', '%', 50, 0, 100, 5], ['yrs', 'Exit year', 'year', 5, 2, 7, 1], ['xm', 'Exit multiple', 'x EBITDA', 10, 1, 40, 0.25], ['tirr', 'Target return', '% IRR', 20, 1, 80, 1]]],
  ['Roll-up', [['ce', 'Platform EBITDA', '$M', 15, 0, 1e4, 0.5], ['cm', 'Platform multiple', 'x EBITDA', 10, 1, 40, 0.25], ['n', 'Add-ons bought', 'count', 4, 0, 30, 1], ['ra', 'EBITDA per add-on', '$M', 2, 0, 1e3, 0.5], ['rm', 'Add-on multiple', 'x EBITDA', 6, 1, 40, 0.25], ['rx', 'Exit multiple', 'x EBITDA', 10, 1, 40, 0.25], ['ic', 'Integration cost per add-on', '$M', 0.5, 0, 100, 0.1], ['syn', 'Synergies', '% of add-on EBITDA', 10, 0, 100, 1]]],
];
const FIELDS = INPUTS.flatMap(([, f]) => f);
const DEFAULTS = Object.fromEntries(FIELDS.map(f => [f[0], f[3]]));
const VIEW_KEY = 'atl-model-view';

const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const m$ = v => fin(v) ? `${v < 0 ? '−' : ''}$${Math.abs(v) >= 1000 ? (Math.abs(v) / 1000).toFixed(2) + 'B' : Math.abs(v).toFixed(Math.abs(v) >= 100 ? 0 : 1) + 'M'}` : '—';
const pct = v => fin(v) ? `${(v * 100).toFixed(1)}%` : '—';
const x = v => fin(v) ? `${v.toFixed(2)}x` : '—';

async function overview(ctx) {
  injectCss();
  const { el, ui, params } = ctx;
  const p = { ...DEFAULTS };
  for (const [k] of FIELDS) if (params[k] != null && params[k] !== '' && isFinite(+params[k])) p[k] = +params[k];
  const fromLink = FIELDS.some(([k]) => params[k] != null);
  let view = 'returns'; try { view = localStorage.getItem(VIEW_KEY) || 'returns'; } catch { /* default */ }
  if (!['returns', 'rollup', 'sens'].includes(view)) view = 'returns';

  const field = ([k, label, unit, , min, max, step]) => `<label class="md-f"><span class="md-l">${h(label)}</span><span class="md-in"><input class="sys-input" type="number" inputmode="decimal" data-k="${k}" value="${p[k]}" min="${min}" max="${max}" step="${step}" aria-label="${h(label)} (${h(unit)})"><span class="md-u">${h(unit)}</span></span></label>`;
  el.innerHTML = `<div class="md">
    ${ui.pageHead({ title: 'Acquisition model', sub: 'Your inputs, worked through a buyout with add-ons and a roll-up.', chips: `${EST}<span class="sys-chip">Your inputs, not ATL figures</span>`, actions: `<button type="button" class="${ui.btnCls('secondary', 'sm')}" data-md="link">Copy link</button><button type="button" class="${ui.btnCls('ghost', 'sm')}" data-md="reset">Reset</button>` })}
    ${ui.note(fromLink ? 'Inputs from a shared link. Every output is an estimate.' : 'Starting values are round examples, not ATL or market figures: ATL discloses no revenue, EBITDA, prices or debt for its companies. Change any input; every output is an estimate.', fromLink ? '' : 'warn')}
    <div class="md-grid">
      ${ui.panel({ title: 'Inputs', cls: 'md-inputs', body: INPUTS.map(([g, fs]) => `<fieldset class="md-set"><legend>${h(g)}</legend>${fs.map(field).join('')}</fieldset>`).join('') })}
      <div class="md-out"><div class="md-seg"></div><div class="md-body"></div></div>
    </div>
    <p class="sys-src" data-method>${EST} Every output is worked from the inputs on this page. Buyout: revenue grows each year, margin moves by the yearly gain, add-ons are bought each year until the year before exit (part with debt), cash after interest repays debt, and the company is sold at the exit multiple. IRR comes from the yearly equity cash flows; MOIC is exit equity over all equity put in. Roll-up: the platform plus add-ons bought at their own multiple, grown and sold at the exit multiple. Sensitivity re-runs the buyout with two inputs moved. Same maths as Broad Sky OS's acquisition model.</p>
  </div>`;

  const body = el.querySelector('.md-body');
  const bars = items => { const mx = Math.max(1e-9, ...items.map(i => Math.abs(i.v))); return `<ul class="md-bars">${items.map(i => `<li><span class="md-bl"><b>${h(i.label)}</b><span class="dim small">${h(i.note)}</span></span><span class="md-bt"><i class="${i.v < 0 ? 'neg' : ''}" style="width:${(Math.abs(i.v) / mx * 100).toFixed(1)}%"></i></span><span class="md-bv">${m$(i.v)}${EST}</span></li>`).join('')}</ul>`; };
  let yearRows = [];
  const paint = () => {
    if (view === 'returns') {
      const r = lbo(p), cap = solveEntry(p, p.tirr / 100);
      yearRows = r.yr.slice(0, r.N + 1).map(y => ({ year: y ? `Year ${y}` : 'Entry', revenue: r.rev[y], margin: r.mgn[y], ebitda: r.ebitda[y], debt: r.nd[y], equity_cf: r.cf[y] }));
      body.innerHTML = `${ui.kpis([
        { label: 'IRR', value: `${pct(r.irr)}${EST}`, sub: `Sold in year ${r.N}` },
        { label: 'Money multiple', value: `${x(r.moic)}${EST}`, sub: 'Exit equity over equity in' },
        { label: 'Equity in', value: `${m$(r.totalEq)}${EST}`, sub: `${m$(r.eq0)} at entry` },
        { label: 'Equity out', value: `${m$(r.exitEq)}${EST}`, sub: `Exit value ${m$(r.exitEV)}` },
      ])}
        <p class="md-line">Highest entry multiple for a ${h(p.tirr)}% IRR: <b>${cap == null ? 'none in range' : x(cap)}</b>${EST}</p>
        ${ui.panel({ title: 'Where the gain comes from', sub: `${m$(r.gain)} in all`, body: bars(r.bridge) })}
        ${ui.panel({ title: 'Year by year', sub: '$M', body: '<div class="md-years"></div>' })}`;
      ui.table(body.querySelector('.md-years'), { columns: [
        { key: 'year', label: 'Year' }, { key: 'revenue', label: 'Revenue', num: true, fmt: v => m$(v) }, { key: 'margin', label: 'Margin', num: true, fmt: v => pct(v) },
        { key: 'ebitda', label: 'EBITDA', num: true, fmt: v => m$(v) }, { key: 'debt', label: 'Net debt', num: true, fmt: v => m$(v) }, { key: 'equity_cf', label: 'Equity cash flow', num: true, fmt: v => m$(v) },
      ], rows: yearRows, rowKey: r => r.year, pageSize: 10, exportName: 'acquisition_model' });
    } else if (view === 'rollup') {
      const r = rollup(p);
      body.innerHTML = `${ui.kpis([
        { label: 'Total cost', value: `${m$(r.cost)}${EST}`, sub: `${r.n} add-on${r.n === 1 ? '' : 's'} plus the platform` },
        { label: 'Blended multiple', value: `${x(r.blended)}${EST}`, sub: 'What was paid over EBITDA bought' },
        { label: 'Exit value', value: `${m$(r.exitEV)}${EST}`, sub: `At ${x(p.rx)}` },
        { label: 'Value created', value: `${m$(r.created)}${EST}`, sub: `${x(r.onCost)} cost` },
      ])}
        ${ui.panel({ title: 'Where the value comes from', body: bars(r.parts) })}
        ${ui.panel({ title: 'Each add-on lowers the blended multiple', body: `<div class="sys-table-wrap"><table class="sys-table"><thead><tr><th>Add-ons</th><th class="sys-n">EBITDA</th><th class="sys-n">Paid</th><th class="sys-n">Blended multiple</th></tr></thead><tbody>${r.steps.map(s => `<tr><td>${s.k}</td><td class="sys-n">${m$(s.ebitda)}</td><td class="sys-n">${m$(s.paid)}</td><td class="sys-n">${x(s.blended)}</td></tr>`).join('')}</tbody></table></div>` })}`;
    } else {
      const tbl = (spec, fmtv, unit) => {
        const t = sensTable(p, spec), all = t.cells.flat().filter(fin), lo = Math.min(...all), hi = Math.max(...all);
        const ax = (k, v) => k === 'em' || k === 'xm' ? x(v) : k === 'dm' ? `${v.toFixed(1)} pts` : `${v.toFixed(1)}%`;
        return `<div class="sys-table-wrap"><table class="sys-table md-sens"><caption class="sys-sr">${h(spec.rowLabel)} down, ${h(spec.colLabel)} across</caption><thead><tr><th scope="col">${h(spec.rowLabel)} ↓ · ${h(spec.colLabel)} →</th>${t.cols.map(c => `<th scope="col" class="sys-n">${ax(spec.colKey, c)}</th>`).join('')}</tr></thead><tbody>${t.rows.map((rv, i) => `<tr><th scope="row">${ax(spec.rowKey, rv)}</th>${t.cells[i].map((v, j) => `<td class="sys-n${i === 2 && j === 2 ? ' is-base' : ''}" style="--t:${fin(v) && hi > lo ? ((v - lo) / (hi - lo)).toFixed(2) : 0}">${fmtv(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
      };
      body.innerHTML = `${ui.panel({ title: `IRR by entry and exit multiple ${EST}`, sub: 'Middle cell is your inputs', body: tbl(SENS.irr, pct) })}
        ${ui.panel({ title: `Money multiple by growth and margin gain ${EST}`, sub: 'Middle cell is your inputs', body: tbl(SENS.moic, x) })}`;
    }
  };
  ui.seg(el.querySelector('.md-seg'), [{ value: 'returns', label: 'Returns' }, { value: 'rollup', label: 'Roll-up' }, { value: 'sens', label: 'Sensitivity' }], view, v => { view = v; try { localStorage.setItem(VIEW_KEY, v); } catch { /* this visit */ } paint(); });
  el.querySelectorAll('input[data-k]').forEach(i => {
    i.oninput = () => { const f = FIELDS.find(f => f[0] === i.dataset.k), v = +i.value; if (i.value === '' || !isFinite(v)) return; p[i.dataset.k] = Math.max(f[4], Math.min(f[5], v)); paint(); };
    i.onblur = () => { i.value = p[i.dataset.k]; };
  });
  el.querySelector('[data-md="reset"]').onclick = () => { Object.assign(p, DEFAULTS); el.querySelectorAll('input[data-k]').forEach(i => { i.value = p[i.dataset.k]; }); paint(); };
  el.querySelector('[data-md="link"]').onclick = async () => {
    const q = new URLSearchParams(Object.fromEntries(FIELDS.filter(([k]) => p[k] !== DEFAULTS[k]).map(([k]) => [k, p[k]]))).toString();
    const url = `${location.origin}${location.pathname}#/model/overview${q ? `?${q}` : ''}`;
    try { await navigator.clipboard.writeText(url); ui.toast('Link copied'); } catch { ui.toast('Copy failed: the link is in the address bar'); history.replaceState(null, '', url); }
  };
  paint();
}

export default {
  id: 'model', name: 'Acquisition model', tag: 'Model', color: 'var(--sys-brand)',
  tagline: 'Returns from your own inputs',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
