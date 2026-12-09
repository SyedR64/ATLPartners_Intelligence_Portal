/* Fundamentals: the portfolio picture from the firm's reported facts only (data/firm.json: Form ADV, fund closes,
   ATL Partners announcements). Revenue, EBITDA, debt and marks are not public for ATL's companies, so they show as
   "Not on file", never as a guess. Two views: the portfolio picture, and what is on file per company.
   #/fin/overview?co=<name> opens one company. */
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?/.exec(String(s || '')); return !m ? '' : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : m[2] ? `${MON[m[2] - 1]} ${m[1]}` : m[1]; };
const STATUS = { current: ['Current', 'good'], 'partially exited': ['Partially exited', 'info'], exited: ['Realized', 'warn'] };
const fund$ = v => v >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : `$${(v / 1e6).toFixed(1).replace(/\.0$/, '')}M`;
const KIND = { 'sold to date': 'sold to date', sold: 'sold', 'final close': 'final close' };
const TOOL = { 'Aero Accessories': 'aa', 'Arrive Logistics': 'ar', 'Trident Solutions': 'tr', 'SkyMark + Rampmaster': 'sk', 'SKY Leasing': 'sl' };
const NOT = '<span class="text-2">Not on file</span>';
/** Years from a reported date to `to` (a full date; a year alone counts from mid-year, shown rounded). */
function years(from, to) {
  const m = /^(\d{4})(?:-(\d{2})-(\d{2}))?/.exec(String(from || '')); if (!m) return null;
  const a = m[2] ? Date.UTC(+m[1], m[2] - 1, +m[3]) : Date.UTC(+m[1], 6, 1);
  return Math.max(0, (Date.parse(to) - a) / (365.25 * 864e5));
}
const yrs = (v, exact) => v == null ? '—' : exact ? `${v.toFixed(1)} yrs` : `about ${Math.round(v)} yrs`;
const chip = st => st ? `<span class="sys-chip sys-chip--${st[1]}">${st[0]}</span>` : '';

async function load(ctx) {
  const firm = await ctx.data.research('firm');
  if (!firm) { ctx.el.innerHTML = `${ctx.ui.pageHead({ title: 'Fundamentals' })}${ctx.ui.note('The firm record could not load.', 'warn')}`; return null; }
  const today = new Date().toISOString().slice(0, 10);
  const exitOf = name => (firm.deals || []).find(d => /exit/.test(d.type) && d.company.startsWith(name.split(' (')[0]));
  const cos = (firm.portcos || []).map(p => {
    const ex = p.status === 'exited' ? exitOf(p.name) : null;
    const held = years(p.invested, ex ? ex.date : today);
    return { ...p, id: p.name, st: STATUS[p.status] || null, exit: ex, held: p.status === 'exited' && !ex ? null : held, exact: /^\d{4}-\d{2}-\d{2}$/.test(p.invested || ''), n_add: (p.add_ons || []).length, tool: TOOL[p.name] || null };
  });
  ctx.ui.setAsOf(day(firm.as_of));
  ctx.ui.addSource(`<p>${ctx.ui.source('SEC Form ADV (regulatory AUM)', firm.aum?.source)}</p><p class="sys-src">As of ${day(firm.aum?.as_of)}, filed ${day(firm.aum?.filed)}. Reported.</p>`);
  ctx.ui.addSource(`<p>${ctx.ui.source('ATL Partners announcements', 'https://www.atlpartners.com/portfolio/')}</p><p class="sys-src">Fund closes, investment dates, add-ons and exits. Reported.</p>`);
  return { firm, cos, today };
}

function openCo(ctx, c) {
  const { ui, esc, inspector } = ctx;
  const addOns = c.add_ons?.length ? ui.timeline(c.add_ons.map(a => ({ date: a.date ? day(a.date) : 'Date not on file', html: a.source ? `<a href="${esc(a.source)}" target="_blank" rel="noopener">${esc(a.name)}</a>` : esc(a.name) }))) : '<p class="text-2">None reported</p>';
  inspector.open({
    title: esc(c.name), sub: esc(c.what || ''), color: c.tool ? `var(--co-${c.tool})` : 'var(--sys-brand)',
    sections: [
      { label: 'Facts', html: ui.kv({ Status: chip(c.st) || NOT, 'With ATL since': c.invested ? esc(day(c.invested)) : NOT, 'Time held': c.held == null ? NOT : esc(yrs(c.held, c.exact)), Fund: c.fund ? esc(c.fund) : NOT, Headquarters: c.hq ? esc(c.hq) : NOT, Exit: c.exit ? `${esc(day(c.exit.date))} · ${esc(c.exit.counterparty)}` : c.status === 'exited' ? 'Date not on file' : '' }) },
      { label: 'Financials', html: ui.kv({ Revenue: NOT, EBITDA: NOT, Debt: NOT, 'Valuation mark': NOT }) },
      { label: 'Add-ons', html: addOns },
      { label: 'Sources', html: c.source ? `<p>${ui.source('ATL Partners announcement', c.source)}</p>` : '' },
    ],
    actions: [...(c.tool ? [{ label: 'Company page', href: `#/${c.tool}/overview` }] : []), { label: 'Deal record', href: '#/deal/overview' }],
  });
}

async function portfolio(ctx) {
  const { el, ui, esc, fmt, charts, params, app } = ctx;
  el.innerHTML = ui.loading();
  const d = await load(ctx); if (!d) return;
  const { firm, cos } = d;
  injectCss();
  const held = cos.filter(c => c.status !== 'exited' && c.held != null);
  const cur = cos.filter(c => c.status === 'current');
  const avg = cur.length ? cur.reduce((s, c) => s + c.held, 0) / cur.length : null;
  const f2 = (firm.funds || []).filter(f => f.size_usd).sort((a, b) => b.size_usd - a.size_usd)[0], undisclosed = (firm.funds || []).filter(f => !f.size_usd).map(f => f.name);
  const exits = (firm.deals || []).filter(x => /exit/.test(x.type));

  el.innerHTML = `${ui.pageHead({ title: 'Fundamentals', sub: `${cur.length} current companies, ${cos.length - cur.length} realized in full or in part. Financials are not public, so none are shown.` })}
    ${ui.kpis([
      { label: 'Regulatory AUM', value: firm.aum?.value_usd ? esc(fund$(firm.aum.value_usd)) : 'Not on file', sub: `Form ADV · ${day(firm.aum?.as_of)}` },
      { label: 'Largest fund on file', value: f2 ? esc(fund$(f2.size_usd)) : '—', sub: f2 ? `${esc(f2.name)} · ${f2.vintage}${KIND[f2.size_kind] ? ` · ${KIND[f2.size_kind]}` : ''}${undisclosed.length ? ` · ${undisclosed.join(', ')} not disclosed` : ''}` : '' },
      { label: 'Current companies', value: String(cur.length), sub: `of ${cos.length} on file · ${cos.reduce((s, c) => s + c.n_add, 0)} add-ons reported` },
      { label: 'Average time held', value: avg == null ? '—' : `${avg.toFixed(1)} yrs`, sub: 'Current companies, from reported dates' },
    ])}
    ${ui.panel({ title: 'Companies', sub: 'Click a company for its facts and add-ons', body: '<div data-tbl></div>', cls: 'fn-gap' })}
    <div class="sys-grid fn-grid">
      ${ui.panel({ title: 'Time held', sub: 'Years since ATL invested · companies still held', body: charts.hbar(held.sort((a, b) => b.held - a.held).map(c => ({ label: c.name, value: +c.held.toFixed(1) })), { fmt: v => `${v} yrs`, labelW: 190, color: 'var(--sys-brand)' }) })}
      ${ui.panel({ title: 'Funds', sub: 'Final close where announced, otherwise sold per SEC Form D', body: ui.kv(Object.fromEntries((firm.funds || []).map(f => [`${f.name} · ${f.vintage}`, f.size_usd ? `<span class="sys-num">${esc(fund$(f.size_usd))}</span>${KIND[f.size_kind] ? ` <span class="text-2">${KIND[f.size_kind]}</span>` : ''}` : '<span class="text-2">Size not disclosed</span>']))) })}
      ${ui.panel({ title: 'Exits', sub: 'Full and partial, as reported', body: exits.length ? ui.timeline(exits.map(x => ({ date: day(x.date), html: `${esc(x.company)} · ${esc(x.counterparty || 'buyer not named')}${x.value_usd ? ` · <span class="sys-num">${esc(fmt.money(x.value_usd))}</span>${x.value_note ? ` ${esc(x.value_note)}` : ''}` : ''}` }))) : '<p class="text-2">None on file</p>' })}
    </div>
    <p class="sys-src" data-method>Time held runs from the reported investment date to today (to the exit date for a full exit). A year with no month counts from mid-year and is rounded. Revenue, EBITDA, debt and valuation marks are not published for ATL's companies, so they are not on file.</p>`;

  const t = ui.table(el.querySelector('[data-tbl]'), {
    columns: [
      { key: 'name', label: 'Company', fmt: (v, c) => `<b>${esc(v)}</b>` },
      { key: 'status', label: 'Status', fmt: (v, c) => chip(c.st) },
      { key: 'invested', label: 'With ATL since', fmt: v => esc(day(v)) || NOT },
      { key: 'held', label: 'Held', num: true, fmt: (v, c) => v == null ? NOT : esc(yrs(v, c.exact)) },
      { key: 'fund', label: 'Fund', fmt: v => v ? esc(v) : NOT },
      { key: 'n_add', label: 'Add-ons', num: true, fmt: v => String(v) },
      { key: 'fin', label: 'Revenue · EBITDA', fmt: () => NOT, sort: () => 0 },
    ],
    rows: cos, pageSize: 20, sortKey: 'invested', sortDir: -1, rowKey: c => c.id, onRow: c => openCo(ctx, c), exportName: 'atl_portfolio_facts',
  });
  const want = params?.co && cos.find(c => c.name.toLowerCase() === String(params.co).toLowerCase() || c.tool === params.co);
  if (want) { t.select(want.id); openCo(ctx, want); }
  app.index(cos.map(c => ({ label: c.name, sub: `Fundamentals · ${c.st?.[0] || ''}`, href: `#/fin/overview?co=${encodeURIComponent(c.tool || c.name)}`, kind: 'Company', color: c.tool ? `var(--co-${c.tool})` : 'var(--sys-brand)' })));
}

/** What is on file for each company: reported facts, and the financial fields that are not public. */
async function coverage(ctx) {
  const { el, ui, esc } = ctx;
  el.innerHTML = ui.loading();
  const d = await load(ctx); if (!d) return;
  injectCss();
  const FIELDS = [
    ['Status', c => !!c.status], ['Invested', c => !!c.invested], ['Fund', c => !!c.fund], ['HQ', c => !!c.hq], ['Add-ons', c => true],
    ['Revenue', () => false], ['EBITDA', () => false], ['Debt', () => false], ['Mark', () => false],
  ];
  const on = '<span class="sys-chip sys-chip--good">On file</span>', off = '<span class="sys-chip sys-chip--soft">Not on file</span>';
  const total = d.cos.length * FIELDS.length, have = d.cos.reduce((s, c) => s + FIELDS.filter(f => f[1](c)).length, 0);
  el.innerHTML = `${ui.pageHead({ title: 'What is on file', sub: `${have} of ${total} facts on file. Every financial field is missing because ATL does not publish it.` })}
    ${ui.panel({ title: 'Facts by company', body: '<div data-tbl></div>' })}`;
  ui.table(el.querySelector('[data-tbl]'), {
    columns: [{ key: 'name', label: 'Company', fmt: v => `<b>${esc(v)}</b>` }, ...FIELDS.map(([k, f]) => ({ key: k, label: k, fmt: (v, c) => f(c) ? on : off, sort: () => 0 }))],
    rows: d.cos, pageSize: 20, rowKey: c => c.id, onRow: c => openCo(ctx, c),
  });
}

let cssDone = false;
function injectCss() {
  if (cssDone) return; cssDone = true;
  const s = document.createElement('style');
  s.textContent = `.fn-gap{margin-top:16px}
.fn-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:16px;margin-top:16px}
`;
  document.head.appendChild(s);
}

export default {
  id: 'fin', name: 'Fundamentals', tag: 'Fundamentals', color: 'var(--sys-brand)',
  tagline: 'The portfolio from reported facts',
  views: [
    { id: 'overview', name: 'Portfolio picture', icon: '◇', render: portfolio },
    { id: 'coverage', name: 'What is on file', icon: '▦', render: coverage },
  ],
};
