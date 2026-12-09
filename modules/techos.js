/* Tech enablement: the technology the portal itself puts in front of each company (the five tools and their sample
   data), and what is not on file: each company's systems, programs under way and technology spend. Short on purpose:
   ATL has published no technology programs, so this page lists what exists and names the gaps. */
import { SAMPLE } from './copy.js?v=20261209l';

const TOOLS_AS_OF = 'Apr 2026';
const TOOLS = [
  { co: 'aa', name: 'Aero Accessories', tool: 'Repair-station targets', unit: 'targets', what: 'Ranks independent repair stations as add-on targets' },
  { co: 'ar', name: 'Arrive Logistics', tool: 'Carrier accounts', unit: 'accounts', what: 'Ranks shipper accounts by freight spend and tier' },
  { co: 'tr', name: 'Trident Solutions', tool: 'Federal opportunities', unit: 'bids', what: 'Screens federal bids for fit and a go or team call' },
  { co: 'sk', name: 'SkyMark + Rampmaster', tool: 'Airport fueling territory', unit: 'airports', what: 'Scores airports for refueler and electric equipment sales' },
  { co: 'sl', name: 'SKY Leasing', tool: 'Airline placements', unit: 'airlines', what: 'Tracks lessee credit drift and lease expiries' },
];

async function overview(ctx) {
  const { el, ui, esc, data, app } = ctx;
  el.innerHTML = ui.loading();
  const [atl, firm] = await Promise.all([data.research('atl'), data.research('firm')]);
  injectCss();
  const n = t => (atl?.[t.co] || []).length;
  const records = TOOLS.reduce((s, t) => s + n(t), 0);
  const withTool = new Set(TOOLS.map(t => t.name));
  const noTool = (firm?.portcos || []).filter(p => p.status === 'current' && !withTool.has(p.name)).map(p => p.name);

  el.innerHTML = `${ui.pageHead({ title: 'Tech enablement', sub: 'The tools the portal gives each company. Systems, programs and spend are not on file.' })}
    ${ui.kpis([
      { label: 'Company tools', value: String(TOOLS.length), sub: 'In the portal today' },
      { label: 'Records in the tools', value: `${esc(records.toLocaleString('en-US'))}${SAMPLE}`, sub: `Sample data, ${TOOLS_AS_OF}` },
      { label: 'Current companies without a tool', value: String(noTool.length), sub: esc(noTool.join(', ') || 'None') },
      { label: 'Technology programs', value: '—', sub: 'Not on file' },
    ])}
    <div class="sys-grid te-grid">${TOOLS.map(t => `<section class="sys-card te-card" data-co="${t.co}">
      <div class="te-head"><span class="sys-dot" style="--co:var(--co-${t.co})" aria-hidden="true"></span><span class="sys-card-label">${esc(t.name)}</span></div>
      <h3 class="sys-card-title">${esc(t.tool)}</h3>
      <p class="text-2 small">${esc(t.what)}</p>
      <div class="te-n"><span class="sys-num">${n(t).toLocaleString('en-US')}</span> ${esc(t.unit)}${SAMPLE}</div>
      <dl class="kv te-kv"><dt>Systems</dt><dd class="text-2">Not on file</dd><dt>Programs</dt><dd class="text-2">Not on file</dd><dt>Tech spend</dt><dd class="text-2">Not on file</dd></dl>
      <a class="${ui.btnCls('secondary', 'sm')}" href="#/${t.co}/tool">Open tool</a>
    </section>`).join('')}</div>
    ${noTool.length ? ui.note(`${esc(noTool.join(' and '))} ${noTool.length > 1 ? 'have' : 'has'} no tool in the portal yet. <a href="#/connect/overview">Connections</a> lists the systems each company could link.`) : ''}
    <p class="sys-src" data-method>A tool counts when the portal carries it for that company. Record counts are the tools' sample data (${TOOLS_AS_OF}). Systems, programs under way and technology spend have not been published by ATL or its companies.</p>`;

  ui.setAsOf(`${TOOLS_AS_OF} · sample`);
  ui.addSource(`<p><b>Company tools</b></p><p class="sys-src">The five tools in the portal. Sample data, ${TOOLS_AS_OF}.</p>`);
  app.index(TOOLS.map(t => ({ label: t.tool, sub: `${t.name} · Tech enablement`, href: `#/${t.co}/tool`, kind: 'Tool', color: `var(--co-${t.co})` })));
}

let cssDone = false;
function injectCss() {
  if (cssDone) return; cssDone = true;
  const s = document.createElement('style');
  s.textContent = `.te-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:16px;margin:16px 0}
.te-card{display:flex;flex-direction:column;gap:8px}
.te-card .sys-btn{align-self:flex-start;margin-top:auto}
.te-head{display:flex;align-items:center;gap:8px}
.te-card .sys-card-title{margin:0}
.te-card p{margin:0}
.te-n{font-size:var(--sys-fs-sm)}
.te-n .sys-num{font-size:20px;font-weight:600}
.te-kv{margin:4px 0 6px}`;
  document.head.appendChild(s);
}

export default {
  id: 'techos', name: 'Tech enablement', tag: 'Tech', color: 'var(--sys-brand)',
  tagline: 'The tools each company has in the portal',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
