/* Marketing engine: the audiences each company's tool already holds (who it sells to, in sample data), how each one
   splits, and the ad platforms that would carry campaigns. No campaign, spend or result is on file and no ad platform
   is linked, so those show as "Not on file" and "Not linked". Aero's tool lists acquisition targets, not customers,
   so Aero has no audience on file. */
import { SAMPLE } from './copy.js?v=20261209f';

const TOOLS_AS_OF = 'Apr 2026';
const title = s => String(s || '').split('.')[0].toLowerCase().replace(/\b([a-z])/g, m => m.toUpperCase()).replace(/\b(Of|And|The|For)\b/g, w => w.toLowerCase());
const agency = a => /^[A-Z]{2,5}$|^[A-Z][a-z]/.test(a) ? a : title(a);
const groups = (rows, f) => Object.entries(rows.reduce((m, r) => { const k = f(r) || 'Other'; m[k] = (m[k] || 0) + 1; return m; }, {})).sort((a, b) => b[1] - a[1]);
const AUD = [
  { co: 'aa', name: 'Aero Accessories', audience: null, why: 'The tool lists acquisition targets, not customers' },
  { co: 'ar', name: 'Arrive Logistics', audience: 'Shipper accounts', unit: 'accounts', split: 'By vertical', by: r => r.vertical },
  { co: 'tr', name: 'Trident Solutions', audience: 'Federal buyers', unit: 'bids', split: 'By agency', by: r => agency(r.agency) },
  { co: 'sk', name: 'SkyMark + Rampmaster', audience: 'Airports', unit: 'airports', split: 'By electric-equipment stance', by: r => ({ None: 'No plans', Committed: 'Committed', Considering: 'Considering' })[r.egse] || r.egse },
  { co: 'sl', name: 'SKY Leasing', audience: 'Airlines', unit: 'airlines', split: 'By region', by: r => r.region },
];
const PLATFORMS = ['LinkedIn Ads', 'Google Ads', 'Microsoft Advertising', 'Meta Ads'];

async function overview(ctx) {
  const { el, ui, esc, data, charts, app } = ctx;
  el.innerHTML = ui.loading();
  const atl = await data.research('atl');
  if (!atl) { el.innerHTML = `${ui.pageHead({ title: 'Marketing engine' })}${ui.note('The tool data could not load.', 'warn')}`; return; }
  injectCss();
  const aud = AUD.map(a => {
    const rows = a.audience ? atl[a.co] || [] : [];
    const g = a.audience ? groups(rows, a.by) : [];
    return { ...a, id: a.co, size: a.audience ? rows.length : null, top: g[0] || null, g };
  });
  const have = aud.filter(a => a.audience && a.size);
  const NOT = '<span class="text-2">Not on file</span>';

  el.innerHTML = `${ui.pageHead({ title: 'Marketing engine', sub: `${have.length} companies have an audience in their tool. No campaign is on file and no ad platform is linked.` })}
    ${ui.kpis([
      { label: 'Audiences on file', value: String(have.length), sub: 'of 5 company tools' },
      { label: 'Records in them', value: `${have.reduce((s, a) => s + a.size, 0).toLocaleString('en-US')}${SAMPLE}`, sub: `Sample data, ${TOOLS_AS_OF}` },
      { label: 'Campaigns', value: '—', sub: 'Not on file' },
      { label: 'Ad platforms linked', value: '0', sub: `of ${PLATFORMS.length}` },
    ])}
    ${ui.panel({ title: 'Audiences by company', sub: 'Click a row for its segments', body: '<div data-tbl></div>', cls: 'mk-gap' })}
    <div class="sys-grid mk-grid">
      ${ui.panel({ title: 'Segments', actions: '<div data-seg></div>', body: '<div data-split></div>' })}
      ${ui.panel({ title: 'Ad platforms', sub: 'None linked', body: `<ul class="mk-plat">${PLATFORMS.map(p => `<li><span>${esc(p)}</span><span class="sys-chip sys-chip--soft">Not linked</span></li>`).join('')}</ul><p class="small text-2 mt-8">Linking a platform is set up in <a href="#/connect/overview">Connections</a>.</p>` })}
    </div>
    <p class="sys-src" data-method>An audience is the list a company's tool already holds of the people it sells to. Sizes and segments are the tools' sample data (${TOOLS_AS_OF}). Campaigns, spend and results are not on file because no ad platform is linked.</p>`;

  const $split = el.querySelector('[data-split]');
  let pick = have[0]?.co;
  const drawSplit = () => {
    const a = aud.find(x => x.co === pick);
    $split.innerHTML = a ? `<p class="small text-2 mb-12">${esc(a.name)} · ${esc(a.split)}</p>${charts.hbar(a.g.slice(0, 8).map(([label, value]) => ({ label, value })), { fmt: v => String(v), labelW: 170, color: `var(--co-${a.co})` })}<p class="small text-2 mt-8">Counts of ${esc(a.unit)}, sample data</p>` : ui.empty('No audience on file');
  };
  const seg = el.querySelector('[data-seg]');
  const segs = () => ui.seg(seg, have.map(a => ({ value: a.co, label: a.name.split(' ')[0] })), pick, v => { pick = v; drawSplit(); });
  segs(); drawSplit();

  ui.table(el.querySelector('[data-tbl]'), {
    columns: [
      { key: 'name', label: 'Company', fmt: (v, a) => `<span class="mk-co"><span class="sys-dot" style="--co:var(--co-${a.co})" aria-hidden="true"></span>${esc(v)}</span>` },
      { key: 'audience', label: 'Audience', fmt: (v, a) => v ? esc(v) : `${NOT}<div class="small text-2">${esc(a.why)}</div>` },
      { key: 'size', label: 'Size', num: true, fmt: v => v == null ? NOT : `<span class="sys-num">${v.toLocaleString('en-US')}</span>${SAMPLE}` },
      { key: 'top', label: 'Largest segment', fmt: v => v ? `${esc(v[0])} · <span class="sys-num">${v[1]}</span>` : NOT, sort: (a, b) => (a.top?.[1] || 0) - (b.top?.[1] || 0) },
      { key: 'campaigns', label: 'Campaigns', fmt: () => NOT, sort: () => 0 },
      { key: 'spend', label: 'Spend', fmt: () => NOT, sort: () => 0 },
    ],
    rows: aud, pageSize: 10, rowKey: a => a.id,
    onRow: a => { if (a.audience) { pick = a.co; segs(); drawSplit(); el.querySelector('[data-split]').scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } },
  });

  ui.setAsOf(`${TOOLS_AS_OF} · sample`);
  ui.addSource(`<p><b>Company tools</b></p><p class="sys-src">Carrier accounts, federal opportunities, airport fueling territory and airline placements. Sample data, ${TOOLS_AS_OF}.</p>`);
  app.index(have.map(a => ({ label: `${a.name} audience`, sub: `${a.audience} · Marketing engine`, href: '#/mkt/overview', kind: 'Audience', color: `var(--co-${a.co})` })));
}

let cssDone = false;
function injectCss() {
  if (cssDone) return; cssDone = true;
  const s = document.createElement('style');
  s.textContent = `.mk-gap{margin-top:16px}
.mk-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));gap:16px;margin-top:16px}
.mk-co{display:inline-flex;align-items:center;gap:8px;white-space:nowrap}
.mk-plat{list-style:none;margin:0;padding:0}
.mk-plat li{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:40px;border-top:1px solid var(--sys-line)}
.mk-plat li:first-child{border-top:0}
@media (max-width:640px){.mk-gap .sys-table th:nth-child(n+5),.mk-gap .sys-table td:nth-child(n+5){display:none}}`;
  document.head.appendChild(s);
}

export default {
  id: 'mkt', name: 'Marketing engine', tag: 'Marketing', color: 'var(--sys-brand)',
  tagline: 'The audiences each company already holds',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
