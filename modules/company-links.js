/* The five company modules share one shape: an Overview (reported facts from data/firm.json, the tool's own figures from
   data/atl.json marked "sample") and the company's tool shown full-bleed. Each modules/<co>.js passes its config to
   companyModule(); companyLinks() is the row of links on each Overview. */
import { embedView } from './embed.js?v=20261209m';
import { SAMPLE } from './copy.js?v=20261209m';

const TOOLS_AS_OF = 'Apr 2026';   // the five tools' data build (scripts/build_data.py TOOLS_AS_OF)
const STATUS = { current: ['Current', 'good'], 'partially exited': ['Partially exited', 'info'], exited: ['Realized', 'warn'] };
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** 2024-02-20 → Feb 20, 2024 (no time zone shift: the date is read as written). */
export const day = s => { const m = String(s || '').match(/^(\d{4})-(\d{2})(?:-(\d{2}))?/); return !m ? (s || '') : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : `${MON[m[2] - 1]} ${m[1]}`; };
const go = (href, label) => `<a class="sys-chip" href="${href}">${label} <span aria-hidden="true">→</span></a>`;

/** The link row for one company: its tool, and the firm's deal record. Returns '' for an unknown id. */
export function companyLinks(id, toolLabel = 'Tool') {
  if (!['aa', 'ar', 'tr', 'sk', 'sl'].includes(id)) return '';
  return `<nav class="sys-row mb-12" aria-label="More" data-company-links="${id}">${go(`#/${id}/tool`, toolLabel)}${go('#/deal/overview', 'Deal record')}</nav>`;
}

/** cfg: { id, name, tag, tool: { file, label, search, sources: [[name, what]], method }, kpis(rows) → [{label, value, sub}],
    flagged: { title, rows(rows) → rows, line(r) → { name, sub, value, tone } } } */
export function companyModule(cfg) {
  const color = `var(--co-${cfg.id})`;

  async function overview(ctx) {
    const { el, ui, esc, data, app } = ctx;
    el.innerHTML = ui.loading();
    const [firm, atl] = await Promise.all([data.research('firm'), data.research('atl')]);
    const p = (firm?.portcos || []).find(x => x.name === cfg.name) || null;
    const rows = atl?.[cfg.id] || [];
    const st = STATUS[p?.status] || null;
    const chips = [st ? `<span class="sys-chip sys-chip--${st[1]}">${st[0]}</span>` : '', p?.invested ? `<span class="sys-chip">With ATL since ${esc(day(p.invested))}</span>` : ''].join('');
    const kpis = rows.length ? cfg.kpis(rows).map(k => ({ label: k.label, value: `${esc(k.value)}${SAMPLE}`, sub: k.sub })) : [];
    const flagged = rows.length ? cfg.flagged.rows(rows).slice(0, 5).map(cfg.flagged.line) : [];
    const list = flagged.length ? `<ul class="co-flag">${flagged.map(f => `<li><span class="co-flag-name"><a href="#/${cfg.id}/tool?q=${encodeURIComponent(f.name)}"><b>${esc(f.name)}</b></a><span class="sys-src">${esc(f.sub)}</span></span>${f.tone ? `<span class="sys-chip sys-chip--${f.tone}">${esc(f.value)}</span>` : `<span class="sys-num">${esc(f.value)}</span>`}</li>`).join('')}</ul>` : `<p class="sys-src">Not on file.</p>`;
    const addOns = p?.add_ons?.length ? ui.timeline(p.add_ons.map(a => ({ date: day(a.date), html: a.source ? `<a href="${esc(a.source)}" target="_blank" rel="noopener">${esc(a.name)}</a>` : esc(a.name) }))) : 'None on file';
    const facts = p ? ui.kv({
      'What it does': esc(p.what || 'Not on file'),
      'Status': st ? st[0] : 'Not on file',
      'With ATL since': p.invested ? esc(day(p.invested)) : 'Not on file',
      ...(p.announced ? { 'Announced': esc(day(p.announced)) } : {}),
      'Fund': esc(p.fund || 'Not on file'),
      ...(p.co_investors?.length ? { 'Co-investors': esc(p.co_investors.join(', ')) } : {}),
      ...(p.note ? { 'Note': esc(p.note) } : {}),
      'Headquarters': esc(p.hq || 'Not on file'),
      'Add-ons': addOns,
    }) : '<p class="sys-src">The firm record for this company is not on file.</p>';
    el.innerHTML = `${ui.pageHead({ title: esc(cfg.name), sub: esc(p?.what || cfg.tagline || ''), chips })}
      ${companyLinks(cfg.id, cfg.tool.label)}
      ${kpis.length ? ui.kpis(kpis) : ''}
      <div class="sys-grid co-grid">
        ${ui.panel({ title: esc(cfg.flagged.title), sub: `From the ${esc(cfg.tool.label.toLowerCase())} tool`, body: list, actions: `<a class="${ui.btnCls('secondary', 'sm')}" href="#/${cfg.id}/tool">Open</a>` })}
        ${ui.panel({ title: 'Reported', sub: 'From ATL Partners announcements', body: facts })}
      </div>`;
    ui.setAsOf(day(firm?.as_of) || null);
    if (p?.source) ui.addSource(`<p>${ui.source('ATL Partners announcement', p.source)}</p><p class="sys-src">Status, dates, fund and add-ons. Reported.</p>`);
    for (const [n, what] of cfg.tool.sources) ui.addSource(`<p><b>${esc(n)}</b></p><p class="sys-src">${esc(what)} Sample data, ${TOOLS_AS_OF}.</p>`);
    ui.addMethod(`<p>${esc(cfg.tool.method)}</p><p class="sys-src">Figures marked sample come from the company's tool (${TOOLS_AS_OF} build); the Reported panel comes from the firm's own announcements.</p>`);
    app.index(flagged.map(f => ({ label: f.name, sub: `${cfg.name} · ${f.sub}`, href: `#/${cfg.id}/tool?q=${encodeURIComponent(f.name)}`, kind: cfg.tool.record || 'Record', color })));
    injectCss();
  }

  async function tool(ctx) {
    const { ui, params } = ctx;
    ui.setAsOf(`${TOOLS_AS_OF} · sample`);
    for (const [n, what] of cfg.tool.sources) ui.addSource(`<p><b>${ctx.esc(n)}</b></p><p class="sys-src">${ctx.esc(what)}</p>`);
    ui.addMethod(`<p>${ctx.esc(cfg.tool.method)}</p><p class="sys-src">Sample data. Every figure in this tool is illustrative.</p>`);
    const q = String(params?.q || '').slice(0, 120);
    return embedView(ctx, cfg.tool.file, {
      title: cfg.tool.label,
      // an old link (#aa?q=…) names a record: the tool's own search box takes it once the page has loaded
      onLoad: q && cfg.tool.search ? f => { try { const box = f.contentDocument?.querySelector(cfg.tool.search); if (box) { box.value = q; box.dispatchEvent(new Event('input', { bubbles: true })); } } catch { /* not ready */ } } : null,
    });
  }

  return {
    id: cfg.id, name: cfg.name, tag: cfg.tag, color,
    tagline: cfg.tagline || '',
    views: [
      { id: 'overview', name: 'Overview', icon: '◉', render: overview },
      { id: 'tool', name: cfg.tool.label, icon: '▦', flush: true, render: tool },
    ],
  };
}

let cssDone = false;
function injectCss() {
  if (cssDone) return; cssDone = true;
  const s = document.createElement('style');
  s.textContent = `.co-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:16px;margin-top:16px}
.co-flag{list-style:none;margin:0;padding:0}
.co-flag li{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid var(--sys-line)}
.co-flag li:first-child{border-top:0}
.co-flag-name{display:flex;flex-direction:column;min-width:0;flex:1 1 auto}
.co-flag-name b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.co-flag-name a{display:block;color:inherit;text-decoration:none;min-width:0}.co-flag-name a:hover b{text-decoration:underline}
.co-flag li>.sys-chip,.co-flag .sys-num{flex-shrink:0}.co-flag .sys-num{font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}`;
  document.head.appendChild(s);
}
