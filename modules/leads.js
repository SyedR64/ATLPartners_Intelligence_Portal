/* Buyer leads: for each portfolio company, ACCOUNTS (organisations that could buy from it, with what sizes them) and
   TRIGGERS (a dated public event that says an account may need something now). Built from public records by
   data/public/fetch/build_leads.py into data/public/web/leads_<co>.json; every row names its source and as-of date.
   No contact people: export the rows and enrich the names in a contact tool. A lead is a public record, not a customer.
   Diligence records (firm only): flagged compliance and case tables matched to acquisition targets
   (data/public/web/diligence_records.json); never shown in lead rows or other page copy. */
const WEB = 'data/public/web/';
const CO = {
  aa: { name: 'Aero Accessories', file: 'leads_aa.json' },
  pv: { name: 'Precise Aerospace & Defense', file: 'leads_pv.json' },
  vl: { name: 'Valence Surface Technologies', file: 'leads_vl.json' },
  tr: { name: 'Trident Solutions', file: 'leads_tr.json' },
  sk: { name: 'SkyMark + Rampmaster', file: 'leads_sk.json' },
  ar: { name: 'Arrive Logistics', file: 'leads_ar.json' },
  rk: { name: 'Global Critical Logistics (Rock-It)', file: 'leads_rk.json' },
};
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(String(s || '')); return !m ? (s ? String(s) : '') : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : `${MON[m[2] - 1]} ${m[1]}`; };
const cache = {};
async function getJSON(url) {
  if (cache[url]) return cache[url];
  try { const r = await fetch(url, { cache: 'no-cache' }); cache[url] = r.ok ? await r.json() : null; } catch { cache[url] = null; }
  return cache[url];
}
const rowsOf = d => (d && Array.isArray(d.rows) && Array.isArray(d.cols)) ? d.rows.map(a => Object.fromEntries(d.cols.map((c, i) => [c, a[i]]))) : [];

async function leadsView(ctx) {
  const { el, ui, esc, params, inspector } = ctx;
  let co = CO[params?.co] ? params.co : 'aa', kind = 'all';
  el.innerHTML = ui.loading();
  const head = () => `${ui.pageHead({ title: 'Buyer leads', sub: 'Organisations that could buy from each company, and dated public events that say one may need something now. Public records only; a lead is not a customer.' })}
    <div data-co-seg></div>
    ${ui.panel({ title: '<span data-title></span>', sub: '<span data-sub></span>', actions: '<div data-kind></div><button type="button" class="sys-chip" data-csv>⇩ CSV of shown rows</button>', body: '<div data-fil></div><div data-tbl></div>' })}
    <p class="sys-src" data-lnote></p>`;
  el.innerHTML = head();
  let t = null, f = null, shown = [];
  // the CSV carries the lead fields themselves (not the display columns): no internal keys
  const EXPORT = ['name', 'individual', 'kind', 'why', 'size', 'trigger_date', 'trigger', 'city', 'state', 'source', 'as_of'].map(key => ({ key }));
  const columns = [
    { key: 'name', label: 'Organisation', wrap: true, fmt: (v, r) => `<b>${esc(v || '')}</b>${r.individual ? ' <span class="sys-chip" title="Registered under a person\'s name, as published">Individual</span>' : ''}` },
    { key: 'why', label: 'Why it is listed', wrap: true, fmt: v => esc(v || '') },
    { key: 'size', label: 'Size signal', wrap: true, fmt: v => v ? esc(v) : '<span class="text-2">—</span>', sort: (a, b) => a._i - b._i },
    { key: 'trigger_date', label: 'Trigger', wrap: true, fmt: (v, r) => v ? `<span class="sys-num">${esc(day(v))}</span><br><span class="sys-src">${esc(r.trigger || '')}</span>` : '<span class="text-2">—</span>' },
    { key: 'place', label: 'Where', fmt: (v, r) => esc([r.city, r.state].filter(Boolean).join(', ')) },
    { key: 'source', label: 'Source, as of', wrap: true, fmt: (v, r) => `<span class="sys-src">${esc(v || '')}${r.as_of ? ` · ${esc(day(r.as_of))}` : ''}</span>` },
  ];
  const open = r => inspector.open({
    title: esc(r.name), sub: esc(CO[co].name),
    sections: [
      { label: 'Lead', html: ui.kv({ 'Why it is listed': esc(r.why || ''), 'Size signal': esc(r.size || '—'), Trigger: r.trigger_date ? `${esc(day(r.trigger_date))} · ${esc(r.trigger || '')}` : '—', Where: esc([r.city, r.state].filter(Boolean).join(', ') || '—') }) },
      { label: 'Source', html: `<p class="sys-src">${esc(r.source || '')}${r.as_of ? `, as of ${esc(day(r.as_of))}` : ''}. A public record, not a customer or a relationship. Look up contacts in your own contact tool.</p>` },
    ],
  });
  async function draw() {
    const d = await getJSON(WEB + CO[co].file);
    // _i keeps the file's order (largest first): sorting the size column restores it
    const all = rowsOf(d).map((r, i) => ({ ...r, _i: i, place: [r.city, r.state].filter(Boolean).join(', ') }));
    const acc = all.filter(r => r.kind === 'account').length, trg = all.filter(r => r.kind === 'trigger').length;
    el.querySelector('[data-title]').textContent = CO[co].name;
    el.querySelector('[data-sub]').textContent = d ? `${acc} accounts · ${trg} dated triggers` : 'Not published yet';
    el.querySelector('[data-lnote]').textContent = d ? (d.note || '') : '';
    const states = [...new Set(all.map(r => r.state).filter(Boolean))].sort();
    const filt = st => all.filter(r => (kind === 'all' || r.kind === kind) && (!st.state || r.state === st.state) && (!st.org || !r.individual)
      && (!st.q || `${r.name} ${r.why} ${r.trigger || ''} ${r.city || ''}`.toLowerCase().includes(st.q.toLowerCase())));
    const $f = el.querySelector('[data-fil]'); $f.innerHTML = ''; t = null;
    f = ui.filters($f, [{ key: 'q', label: 'Search leads…', type: 'search' }, { key: 'state', label: 'State', options: states }, { key: 'org', label: 'Organisations only', type: 'toggle' }], st => {
      const rows = filt(st); shown = rows; f.setCount(`${rows.length} / ${all.length}`);
      t ? t.update(rows) : (t = ui.table(el.querySelector('[data-tbl]'), { columns, rows, pageSize: 40, onRow: open }));
    });
    const rows = filt({}); shown = rows; f.setCount(`${rows.length} / ${all.length}`);
    el.querySelector('[data-tbl]').innerHTML = '';
    t = ui.table(el.querySelector('[data-tbl]'), { columns, rows, pageSize: 40, onRow: open });
    if (d) ui.setAsOf(`${day(d.source_as_of)} · newest source`);
  }
  el.querySelector('[data-csv]').onclick = () => ui.exportCSV(shown, EXPORT, `leads_${co}`);
  ui.seg(el.querySelector('[data-co-seg]'), Object.entries(CO).map(([k, c]) => ({ value: k, label: c.name.split(' ')[0] })), co, v => { co = v; draw(); });
  ui.seg(el.querySelector('[data-kind]'), [{ value: 'all', label: 'All' }, { value: 'account', label: 'Accounts' }, { value: 'trigger', label: 'Triggers' }], kind, v => { kind = v; draw(); });
  ui.addSource('<p class="sys-src">Built from public records (USAspending, SAM.gov, DLA Energy, FAA, EPA, Federal Register, USDA, IRS, FMCSA and others). Each row names its source and as-of date; sources.json lists gaps.</p>');
  await draw();
}

async function diligenceView(ctx) {
  const { el, ui, esc, inspector } = ctx;
  el.innerHTML = ui.loading();
  const d = await getJSON(WEB + 'diligence_records.json');
  const rows = rowsOf(d);
  el.innerHTML = `${ui.pageHead({ title: 'Diligence records', sub: 'Public compliance and case records matched to acquisition targets. For diligence only; not shown in lead lists.' })}
    ${ui.panel({ title: 'Matched records', sub: d ? `${rows.length} records on ${new Set(rows.map(r => r.target)).size} targets` : 'Not published yet', body: '<div data-fil></div><div data-tbl></div>' })}
    <p class="sys-src">${esc(d?.note || '')}</p>`;
  const columns = [
    { key: 'target', label: 'Target', wrap: true, fmt: v => `<b>${esc(v || '')}</b>` },
    { key: 'record', label: 'Record', wrap: true, fmt: v => esc(v || '') },
    { key: 'detail', label: 'Detail', wrap: true, fmt: v => esc(v || '') },
    { key: 'last_date', label: 'Latest', fmt: v => `<span class="sys-num">${esc(day(v))}</span>` },
    { key: 'source', label: 'Source, as of', wrap: true, fmt: (v, r) => `<span class="sys-src">${esc(v || '')}${r.as_of ? ` · ${esc(day(r.as_of))}` : ''}</span>` },
  ];
  const open = r => inspector.open({ title: esc(r.target), sub: esc(r.record), sections: [{ label: 'Record', html: ui.kv({ Detail: esc(r.detail || ''), Latest: esc(day(r.last_date)), Match: esc(r.match || ''), Source: esc(r.source || '') }) }] });
  let t = null;
  const f = ui.filters(el.querySelector('[data-fil]'), [{ key: 'q', label: 'Search targets…', type: 'search' }, { key: 'record', label: 'Record type', options: [...new Set(rows.map(r => r.record))].sort() }], st => {
    const shown = rows.filter(r => (!st.record || r.record === st.record) && (!st.q || `${r.target} ${r.detail}`.toLowerCase().includes(st.q.toLowerCase())));
    f.setCount(`${shown.length} / ${rows.length}`);
    t ? t.update(shown) : (t = ui.table(el.querySelector('[data-tbl]'), { columns, rows: shown, pageSize: 40, exportName: 'diligence_records', onRow: open }));
  });
  f.setCount(`${rows.length} / ${rows.length}`);
  t = ui.table(el.querySelector('[data-tbl]'), { columns, rows, pageSize: 40, exportName: 'diligence_records', onRow: open });
  if (d) ui.setAsOf(`${day(d.source_as_of)} · newest source`);
}

export default {
  id: 'leads', name: 'Buyer leads', tag: 'Sales', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Buyer leads', icon: '◎', render: leadsView }, { id: 'diligence', name: 'Diligence records', icon: '◇', render: diligenceView }],
};
