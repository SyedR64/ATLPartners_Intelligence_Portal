/* Deal record: ATL's announced deals (data/firm.json deals), each dated and linked to its announcement. A value shows only
   where ATL or the buyer disclosed one; every other deal reads "Not disclosed". Nothing is computed: counts, sort and filter. */
const injectCss = () => { if (!document.getElementById('css-deal')) { const l = document.createElement('link'); l.id = 'css-deal'; l.rel = 'stylesheet'; l.href = 'modules/deal.css?v=20261209m'; document.head.appendChild(l); } };

const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?/.exec(String(s || '')); return !m ? '' : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : m[2] ? `${MON[m[2] - 1]} ${m[1]}` : m[1]; };
const TYPE = { platform: ['New platform', 'good'], 'add-on': ['Add-on', 'info'], exit: ['Exit', 'warn'], 'partial exit': ['Partial exit', 'warn'] };
const typeChip = t => { const [l, st] = TYPE[t] || [t, '']; return `<span class="sys-chip${st ? ` sys-chip--${st}` : ''}">${h(l)}</span>`; };
const MOD = { 'Aero Accessories': 'aa', 'Arrive Logistics': 'ar', 'Trident Solutions': 'tr', 'SkyMark + Rampmaster': 'sk', 'SKY Leasing': 'sl' };
/** The portfolio company a deal belongs to, by name in the announcement's headline ("GCL acquires …", "Geost (… now Trident Solutions)"). */
function ownerOf(d, portcos) {
  const c = String(d.company || '');
  for (const p of portcos) {
    const key = p.name.split(/\s+/).slice(0, 2).join(' ').toLowerCase();
    if (c.toLowerCase().includes(key)) return p.name;
    if (p.name === 'Global Critical Logistics' && /\bGCL\b/.test(c)) return p.name;
    if (p.name === 'SkyMark + Rampmaster' && /SkyMark/i.test(c)) return p.name;
  }
  return '';
}

async function overview(ctx) {
  injectCss();
  const { el, ui, data, fmt, inspector, app } = ctx;
  el.innerHTML = ui.loading('Loading deals…');
  const firm = await data.research('firm');
  if (!el.isConnected) return;
  if (!firm) { el.innerHTML = ui.note('The deal record did not load. Reload the page to try again.', 'warn'); return; }
  const portcos = firm.portcos || [];
  const deals = (firm.deals || []).map((d, i) => ({ ...d, i, owner: ownerOf(d, portcos), label: (TYPE[d.type] || [d.type])[0] })).sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const n = t => deals.filter(d => d.type === t).length;
  const valued = deals.filter(d => typeof d.value_usd === 'number');
  const asOf = day(firm.as_of);

  const open = d => {
    const id = MOD[d.owner];
    inspector.open({ title: h(d.company), sub: h(`${d.label} · ${day(d.date)}`), color: id ? `var(--co-${id})` : 'var(--sys-brand)', sections: [
      { label: 'The deal', html: ui.kv({ Announced: h(day(d.date)), Type: typeChip(d.type), 'Other party': h(d.counterparty || 'Not on file'), Value: typeof d.value_usd === 'number' ? h(fmt.money(d.value_usd)) : '<span class="dim">Not disclosed</span>', 'Portfolio company': h(d.owner || 'Not on file') }) },
      { label: 'Sources', html: `<div class="small"><a href="${h(d.source)}" target="_blank" rel="noopener">ATL Partners announcement</a> · ${h(fmt.host(d.source))}</div>` },
    ], actions: [{ label: 'Read the announcement', href: d.source }, ...(id ? [{ label: `Open ${h(d.owner)}`, href: `#/${id}/overview` }] : [])] });
  };

  el.innerHTML = `<div class="dl">
    ${ui.pageHead({ title: 'Deal record', sub: "ATL's announced deals, each linked to its announcement." })}
    ${ui.kpis([
      { label: 'Deals on file', value: String(deals.length), sub: deals[0] ? `Latest ${h(day(deals[0].date))}` : '' },
      { label: 'New platforms', value: String(n('platform')), sub: 'Companies bought' },
      { label: 'Add-ons', value: String(n('add-on')), sub: 'By portfolio companies' },
      { label: 'Exits', value: String(n('exit') + n('partial exit')), sub: `${n('exit')} full · ${n('partial exit')} partial` },
    ])}
    <section class="dl-sec" aria-labelledby="dl-tl-h"><div class="sys-sec-head"><h2 id="dl-tl-h">Latest</h2><p>${valued.length} of ${deals.length} with a disclosed value</p></div>
      ${ui.timeline(deals.slice(0, 6).map(d => ({ date: day(d.date), html: `${typeChip(d.type)} <button type="button" class="dl-open" data-i="${d.i}">${h(d.company)}</button>${d.counterparty ? ` <span class="dim">· ${h(d.counterparty)}</span>` : ''}` })))}
    </section>
    ${ui.panel({ title: 'All deals', body: '<div class="dl-filters"></div><div class="dl-table"></div>', cls: 'dl-all' })}
    ${asOf ? `<span data-asof>${h(asOf)}</span>` : ''}
    <p class="sys-src" data-src>${ui.source('ATL Partners news releases', `${firm.firm?.website || 'https://www.atlpartners.com'}/news/`, asOf)}. Each deal links to its own announcement.</p>
    <div data-method>${(firm.notes || []).map(t => `<p class="sys-src">${h(t)}</p>`).join('')}</div>
  </div>`;

  el.querySelectorAll('.dl-open').forEach(b => { b.onclick = () => { const d = deals.find(x => String(x.i) === b.dataset.i); if (d) open(d); }; });
  const owners = [...new Set(deals.map(d => d.owner).filter(Boolean))].sort();
  const cols = [
    { key: 'date', label: 'Date', fmt: v => h(day(v)) },
    { key: 'type', label: 'Type', fmt: v => typeChip(v) },
    { key: 'company', label: 'Deal', fmt: v => `<b>${h(v)}</b>`, wrap: true },
    { key: 'counterparty', label: 'Other party', fmt: v => v ? h(v) : '<span class="dim">Not on file</span>', wrap: true },
    { key: 'value_usd', label: 'Value', num: true, fmt: v => typeof v === 'number' ? h(fmt.money(v)) : '<span class="dim">Not disclosed</span>' },
    { key: 'source', label: 'Source', fmt: v => `<a href="${h(v)}" target="_blank" rel="noopener">Announcement</a>` },
  ];
  let state = { q: '', type: '', owner: '' };
  const rows = () => { const q = state.q.trim().toLowerCase(); return deals.filter(d => (!q || `${d.company} ${d.counterparty}`.toLowerCase().includes(q)) && (!state.type || d.type === state.type) && (!state.owner || d.owner === state.owner)); };
  const t = ui.table(el.querySelector('.dl-table'), { columns: cols, rows: rows(), rowKey: d => d.i, sortKey: 'date', sortDir: -1, pageSize: 25, exportName: 'atl_deals', onRow: open });
  const f = ui.filters(el.querySelector('.dl-filters'), [
    { key: 'q', label: 'Search deals', type: 'search' },
    { key: 'type', label: 'Type', type: 'select', options: Object.keys(TYPE).filter(k => n(k)).map(k => ({ value: k, label: TYPE[k][0] })) },
    { key: 'owner', label: 'Company', type: 'select', options: owners },
  ], s => { state = { ...s }; const r = rows(); t.update(r); f.setCount(`${r.length} shown`); });
  f.setCount(`${deals.length} shown`);
  app.index(deals.map(d => ({ label: d.company, sub: `${d.label} · ${day(d.date)}`, href: '#/deal/overview', kind: 'Deal', color: MOD[d.owner] ? `var(--co-${MOD[d.owner]})` : 'var(--sys-brand)' })));
}

export default {
  id: 'deal', name: 'Deal record', tag: 'Deals', color: 'var(--sys-brand)',
  tagline: "ATL's announced deals",
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
