/* Private equity: ATL Partners as a fund manager. Regulatory AUM (SEC Form ADV, with its as-of date), the funds, the
   portfolio and the exits, all from data/firm.json, every line with its source. No fund marks, returns or company financials
   are on file for ATL, so none are shown. #/pe/overview?co=<company name> opens that company's panel. */
const injectCss = () => { if (!document.getElementById('css-deal')) { const l = document.createElement('link'); l.id = 'css-deal'; l.rel = 'stylesheet'; l.href = 'modules/deal.css?v=20261209k'; document.head.appendChild(l); } };

const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?/.exec(String(s || '')); return !m ? '' : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : m[2] ? `${MON[m[2] - 1]} ${m[1]}` : m[1]; };
const monYr = s => { const m = /^(\d{4})(?:-(\d{2}))?/.exec(String(s || '')); return !m ? '' : m[2] ? `${MON[m[2] - 1]} ${m[1]}` : m[1]; };
const STATUS = { current: ['Current', 'good'], 'partially exited': ['Partly exited', 'info'], exited: ['Realized', ''] };
const fund$ = v => v >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : `$${(v / 1e6).toFixed(1).replace(/\.0$/, '')}M`;
const KIND = { 'sold to date': 'Sold to date (Form D)', sold: 'Sold (Form D)', 'final close': 'Final close' };
const stChip = s => { const [l, st] = STATUS[s] || ['Not on file', '']; return `<span class="sys-chip${st ? ` sys-chip--${st}` : ''}">${h(l)}</span>`; };
const MOD = { 'Aero Accessories': 'aa', 'Arrive Logistics': 'ar', 'Trident Solutions': 'tr', 'SkyMark + Rampmaster': 'sk', 'SKY Leasing': 'sl' };
const aum$ = v => v >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : `$${Math.round(v / 1e6)}M`;
const dealsOf = (deals, name) => { const key = name.split(/\s+/).slice(0, 2).join(' ').toLowerCase(); return deals.filter(d => String(d.company || '').toLowerCase().includes(key) || (name === 'Global Critical Logistics' && /\bGCL\b/.test(d.company || '')) || (name === 'SkyMark + Rampmaster' && /SkyMark/i.test(d.company || ''))); };

async function overview(ctx) {
  injectCss();
  const { el, ui, data, fmt, inspector, params, app } = ctx;
  el.innerHTML = ui.loading('Loading the firm…');
  const firm = await data.research('firm');
  if (!el.isConnected) return;
  if (!firm) { el.innerHTML = ui.note('The firm facts did not load. Reload the page to try again.', 'warn'); return; }
  const f = firm.firm || {}, aum = firm.aum || {}, funds = firm.funds || [], cos = firm.portcos || [];
  const deals = (firm.deals || []).slice().sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const exits = deals.filter(d => d.type === 'exit' || d.type === 'partial exit');
  const count = s => cos.filter(p => p.status === s).length;
  const asOf = day(firm.as_of);

  const openCo = p => {
    const id = MOD[p.name], ds = dealsOf(deals, p.name), adds = p.add_ons || [];
    inspector.open({ title: h(p.name), sub: h(p.what || ''), color: id ? `var(--co-${id})` : 'var(--sys-brand)', sections: [
      { label: 'At a glance', html: ui.kv({ Status: stChip(p.status), 'With ATL since': h(day(p.invested) || 'Not on file'), ...(p.announced ? { Announced: h(day(p.announced)) } : {}), ...(p.exited ? { Realized: h(day(p.exited)) } : {}), Fund: h(p.fund || 'Not on file'), ...(p.co_investors?.length ? { 'Co-investors': h(p.co_investors.join(', ')) } : {}), Headquarters: h(p.hq || 'Not on file') }) + (p.note ? `<p class="small">${h(p.note)}</p>` : '') },
      { label: `Add-ons · ${adds.length}`, html: adds.length ? ui.timeline(adds.map(a => ({ date: day(a.date), html: `${h(a.name)}${a.source ? ` <a class="dim" href="${h(a.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` : ''}` }))) : '<div class="small dim">None on file</div>' },
      ds.length ? { label: `Deals on file · ${ds.length}`, html: ui.timeline(ds.map(d => ({ date: day(d.date), html: `${h(d.company)}${d.counterparty ? ` <span class="dim">· ${h(d.counterparty)}</span>` : ''} <a class="dim" href="${h(d.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` }))) } : null,
      p.source ? { label: 'Sources', html: `<div class="small"><a href="${h(p.source)}" target="_blank" rel="noopener">ATL Partners announcement</a></div>` } : null,
    ].filter(Boolean), actions: id ? [{ label: `Open ${h(p.name)}`, href: `#/${id}/overview` }] : [] });
  };

  el.innerHTML = `<div class="dl pe">
    ${ui.pageHead({ title: 'Private equity', sub: h(f.focus ? `${f.name || 'ATL Partners'}: ${f.focus.charAt(0).toLowerCase()}${f.focus.slice(1)}.` : 'ATL Partners as a fund manager.') })}
    ${ui.kpis([
      { label: 'Regulatory AUM', value: aum.value_usd ? h(aum$(aum.value_usd)) : 'Not on file', sub: aum.as_of ? `Form ADV · as of ${h(day(aum.as_of))}` : '' },
      { label: 'Funds', value: String(funds.length), sub: h(funds.filter(x => /investing/i.test(x.status || '')).map(x => `${x.name} investing`).join(' · ')) },
      { label: 'Portfolio companies', value: String(cos.length), sub: [`${count('current')} current`, count('partially exited') && `${count('partially exited')} partly exited`, `${count('exited')} realized`].filter(Boolean).join(' · ') },
      { label: 'Exits on file', value: String(exits.length), sub: `${exits.filter(d => d.type === 'exit').length} full · ${exits.filter(d => d.type === 'partial exit').length} partial` },
    ])}
    <section class="dl-sec" aria-labelledby="pe-funds-h"><div class="sys-sec-head"><h2 id="pe-funds-h">Funds</h2><p>Final close where announced, otherwise sold per SEC Form D</p></div>
      <div class="dl-funds">${funds.map(x => `<div class="dl-fund"><b>${h(x.name)}</b><span class="dim small">Vintage ${h(x.vintage ?? 'not on file')}</span><span class="v${typeof x.size_usd === 'number' ? '' : ' dim'}">${typeof x.size_usd === 'number' ? h(fund$(x.size_usd)) : 'Not disclosed'}</span>${KIND[x.size_kind] ? `<span class="dim small">${KIND[x.size_kind]}</span>` : ''}<span class="small">${h(x.status ? x.status.charAt(0).toUpperCase() + x.status.slice(1) : '')}</span>${x.note ? `<span class="dim small">${h(x.note)}</span>` : ''}${x.source ? `<a class="small" href="${h(x.source)}" target="_blank" rel="noopener">Source</a>` : ''}</div>`).join('')}</div>
    </section>
    ${f.track_record?.items?.length ? `<section class="dl-sec" aria-labelledby="pe-tr-h"><div class="sys-sec-head"><h2 id="pe-tr-h">Track record</h2><p>As ATL reports it, ${h(f.track_record.as_of || '')}</p></div>${ui.kpis(f.track_record.items.map(x => ({ label: h(x.label), value: h(x.value), sub: 'ATL website' })))}<p class="sys-src">${ui.source('ATL Partners home page', f.track_record.source, f.track_record.as_of)}</p></section>` : ''}
    <div class="grid-main">
      ${ui.panel({ title: 'Portfolio', sub: 'Every company ATL has announced', body: '<div class="pe-table"></div>' })}
      ${ui.panel({ title: 'Exits', sub: exits.length ? `Latest ${h(day(exits[0].date))}` : '', body: exits.length ? ui.timeline(exits.map(d => ({ date: day(d.date), html: `<b>${h(d.company)}</b> <span class="dim">· ${d.type === 'exit' ? 'sold' : 'partial exit'}${d.counterparty ? ` to ${h(d.counterparty)}` : ''}${typeof d.value_usd === 'number' ? ` · ${h(fmt.money(d.value_usd))}${d.value_note ? ` ${h(d.value_note)}` : ''}` : ''}${d.note ? ` · ${h(d.note)}` : ''}</span> <a class="dim" href="${h(d.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` }))) : '<p class="small dim">None on file</p>' })}
    </div>
    ${ui.panel({ title: 'The firm', body: ui.kv({ Adviser: h(f.adviser || 'Not on file'), Headquarters: h(f.hq || 'Not on file'), Founded: h(f.founded ?? 'Not on file'), ...(f.first_fund ? { 'First fund': h(f.first_fund) } : {}), Focus: h(f.focus || 'Not on file'), 'Form ADV filed': h(day(aum.filed) || 'Not on file') }) })}
    ${asOf ? `<span data-asof>${h(asOf)}</span>` : ''}
    <p class="sys-src" data-src>Regulatory AUM: ${aum.source ? `<a href="${h(aum.source)}" target="_blank" rel="noopener">SEC Form ADV</a>` : 'SEC Form ADV'}, as of ${h(day(aum.as_of))}, filed ${h(day(aum.filed))}.</p>
    <p class="sys-src" data-src>Funds, portfolio and exits: ${ui.source('ATL Partners portfolio and news pages', f.website ? `${f.website}/portfolio/` : null, asOf)}; each line links to its own announcement.</p>
    <p class="sys-src" data-method>Regulatory AUM is the gross figure an adviser reports on Form ADV; it is not fund size or value. No fund marks, returns or company financials are on file for ATL, so none are shown. ${(firm.notes || []).map(h).join(' ')}</p>
  </div>`;

  const cols = [
    { key: 'name', label: 'Company', fmt: (v, p) => `<b>${h(v)}</b><div class="dim small">${h(p.what || '')}</div>`, wrap: true },
    { key: 'status', label: 'Status', fmt: v => stChip(v), sort: (a, b) => ['current', 'partially exited', 'exited'].indexOf(a.status) - ['current', 'partially exited', 'exited'].indexOf(b.status) },
    { key: 'invested', label: 'Since', fmt: v => h(monYr(v) || '—') },
    { key: 'fund', label: 'Fund', fmt: v => v ? h(v) : '<span class="dim">Not on file</span>' },
    { key: 'adds', label: 'Add-ons', num: true, fmt: v => String(v) },
  ];
  const rows = cos.map(p => ({ ...p, id: p.name, adds: (p.add_ons || []).length }));
  ui.table(el.querySelector('.pe-table'), { columns: cols, rows, rowKey: p => p.name, sortKey: 'invested', sortDir: -1, pageSize: 20, onRow: openCo });
  const want = params.co && cos.find(p => p.name === params.co);
  if (want) openCo(want);
  app.index(cos.map(p => ({ label: p.name, sub: `${(STATUS[p.status] || ['—'])[0]} · ${p.what || ''}`, href: `#/pe/overview?co=${encodeURIComponent(p.name)}`, kind: 'Company', color: MOD[p.name] ? `var(--co-${MOD[p.name]})` : 'var(--sys-brand)' })));
}

export default {
  id: 'pe', name: 'Private equity', tag: 'Funds', color: 'var(--sys-brand)',
  tagline: 'Funds, AUM and portfolio, as reported',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
