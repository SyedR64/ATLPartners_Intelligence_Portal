/* Home: the first screen for every level (firm, company, role) and the agent inside the shell. The same shape as Broad Sky
   OS's home: a dark band (headline, ask box, three figures, the flagged list and the approvals line), the companies as tiles
   or a table, the day's list, and the agent docked at the right. Every figure is read from data/firm.json (reported, with a
   date and a source) or the role catalogue (data/agent/catalog.json, built from the same file and the tools); tool figures
   carry the sample chip. Where Broad Sky shows fund marks, revenue or EBITDA, ATL has none on file, so the home shows what
   ATL has (regulatory AUM, companies, deals). The 'agent' view is the shell worker's, unchanged. */
import { embedView } from './embed.js?v=20261210b';
import { Session } from '../assets/session.js?v=20261210b';
import { SAMPLE, EST } from './copy.js?v=20261210b';

const injectCss = () => { if (!document.getElementById('css-home')) { const l = document.createElement('link'); l.id = 'css-home'; l.rel = 'stylesheet'; l.href = 'modules/home.css?v=20261210b'; document.head.appendChild(l); } };

const APPROVALS_KEY = 'atl-os-approvals';   // drafts the agent made that wait for the person's OK (assets/agent.js writes it)
const AGENT = '#/home/agent';
const COS_KEY = 'atl-home-cos';             // this visitor's choice of tiles or table for the companies
const DOCK_KEY = 'atl-os-dock';
const FUND_ONLY = new Set(['atl-investor-relations']);   // firm team, but the fund and documents only
const homeKind = r => FUND_ONLY.has(r.id) ? 'company' : r.level === 'firm_leadership' || r.level === 'firm_team' ? 'firm' : r.level === 'co_leadership' ? 'company' : 'role';

/* The five companies with a module of their own; the other portfolio companies open on the Private equity page. */
const MOD = { 'Aero Accessories': 'aa', 'Arrive Logistics': 'ar', 'Trident Solutions': 'tr', 'SkyMark + Rampmaster': 'sk', 'SKY Leasing': 'sl' };
const CO_IDS = new Set(Object.values(MOD));
const coAttr = id => CO_IDS.has(id) ? `data-co="${id}"` : 'data-co="" style="--co:var(--sys-mute-2)"';
const STATUS = { current: ['Current', 'good'], 'partially exited': ['Partly exited', 'info'], exited: ['Realized', ''] };
const TYPE = { platform: ['New platform', 'good'], 'add-on': ['Add-on', 'info'], exit: ['Exit', 'warn'], 'partial exit': ['Partial exit', 'warn'] };
const HOLD_SCALE = 6;      // the hold bar's scale in years; the striped zone from 4 is the typical exit window (system.css)
const WINDOW_YRS = 4;
const RECENT_DAYS = 90;

const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const toDate = s => { const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?/.exec(String(s || '')); return m ? new Date(+m[1], m[2] ? m[2] - 1 : 6, m[3] ? +m[3] : 1) : null; };
const exact = s => /^\d{4}-\d{2}-\d{2}/.test(String(s || ''));
const dayTxt = s => { const d = toDate(s); return !d ? '' : exact(s) ? `${MON[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}` : /^\d{4}-\d{2}/.test(s) ? `${MON[d.getMonth()]} ${d.getFullYear()}` : String(d.getFullYear()); };
const monYr = s => { const d = toDate(s); return !d ? '' : /^\d{4}-\d{2}/.test(s) ? `${MON[d.getMonth()]} ${d.getFullYear()}` : String(d.getFullYear()); };
const yrsBetween = (a, b) => { const x = toDate(a), y = toDate(b); return x && y ? (y - x) / (365.25 * 864e5) : null; };
const daysBetween = (a, b) => { const x = toDate(a), y = toDate(b); return x && y ? Math.round((y - x) / 864e5) : null; };
const WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine'];
const numWord = n => WORDS[n] || String(n);
const plural = (n, one, many = `${one}s`) => (n === 1 ? one : many);
const greeting = () => { const hr = new Date().getHours(); return hr < 12 ? 'Good morning' : hr < 18 ? 'Good afternoon' : 'Good evening'; };
const firstSentence = t => { const s = String(t ?? '').trim(); const m = /^.*?[.!?](?=\s|$)/.exec(s); return m ? m[0] : s; };
const afterFirst = t => { const s = String(t ?? '').trim(); return s.slice(firstSentence(s).length).trim(); };
const stChip = (t, st) => `<span class="sys-chip${st ? ` sys-chip--${st}` : ''}">${h(t)}</span>`;
const aum$ = v => v >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : `$${Math.round(v / 1e6)}M`;
/** The first two words of a portfolio company's name, to find its deals in the record ("Global Critical Logistics (GCL)"). */
const dealsOf = (firm, name) => { const key = String(name).split(/\s+/).slice(0, 2).join(' ').toLowerCase(); return (firm?.deals || []).filter(d => String(d.company || '').toLowerCase().includes(key) || (name === 'Global Critical Logistics' && /\bGCL\b/.test(d.company || '')) || (name === 'SkyMark + Rampmaster' && /SkyMark/i.test(d.company || ''))); };
const exitOf = (firm, p) => dealsOf(firm, p.name).filter(d => d.type === 'exit').sort((a, b) => String(b.date).localeCompare(String(a.date)))[0] || null;
const coHref = p => MOD[p.name] ? `#/${MOD[p.name]}/overview` : `#/pe/overview?co=${encodeURIComponent(p.name)}`;

function waiting(role) {
  try { const v = JSON.parse(localStorage.getItem(APPROVALS_KEY) || '[]'); return (Array.isArray(v) ? v : []).filter(x => x && x.role === role.id && (!x.status || x.status === 'draft')).sort((a, b) => String(b.at || '').localeCompare(String(a.at || ''))); } catch { return []; }
}
const itemChip = t => `<span class="sys-chip ${/urgent|late|past due|at risk/i.test(t) ? 'sys-chip--warn' : 'sys-chip--info'}">${h(t)}</span>`;
const PHONE = '(max-width:560px)';
const phone = () => { try { return matchMedia(PHONE).matches; } catch { return false; } };
/** The ask box's placeholder; on a phone its first clause only. */
function placeholderOf(r, short = phone()) {
  const p = r.placeholder || 'Ask the agent';
  if (!short) return p;
  const i = p.indexOf(', '); return i > 0 ? `${p.slice(0, i)}${/\?$/.test(p) ? '?' : ''}` : p;
}
const SEND = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg>';
const ARROW = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8h10M9 4l4 4-4 4"/></svg>';
/* the constellation: one star per company with a module, in its accent (decoration) */
const MARK = `<svg class="sys-command-mark" viewBox="0 0 120 84" aria-hidden="true" focusable="false"><g fill="none" stroke="currentColor" stroke-opacity=".22" stroke-width=".8" stroke-linecap="round"><path d="M14 58 34 20l26 18 22-24 24 30-30 30-28-6z"/></g>
  <g><circle cx="34" cy="20" r="3.4" fill="var(--co-aa)"/><circle cx="60" cy="38" r="2.6" fill="var(--co-ar)"/><circle cx="82" cy="14" r="2.8" fill="var(--co-tr)"/><circle cx="106" cy="44" r="3.8" fill="var(--co-sk)"/><circle cx="76" cy="74" r="3" fill="var(--co-sl)"/></g>
  <g fill="currentColor" fill-opacity=".55"><circle cx="14" cy="58" r="1.2"/><circle cx="98" cy="70" r=".9"/><circle cx="20" cy="30" r=".8"/><circle cx="112" cy="20" r=".8"/></g></svg>`;
const displayNums = t => String(t).replace(/(&#?\w+;)|(\d(?:[\d.,:]*\d)?)/g, (m, ent) => ent ? m : `<span class="sys-display-num">${m}</span>`);
const bandHTML = ({ kicker, title, lead, body }) => `<section class="sys-command" data-sys-theme="dark" aria-labelledby="hm-cmd-h">${MARK}
  <div class="sys-command-head"><p class="sys-command-kicker"><span class="sys-dot" aria-hidden="true"></span>${kicker}</p>
  <h1 class="sys-display" id="hm-cmd-h">${displayNums(title)}</h1>${lead ? `<p class="sys-command-lead">${lead}</p>` : ''}</div>${body}</section>`;
function askBoxHTML(role) {
  const sig = role.signature?.question, chips = (role.chips || []).filter(c => c !== sig).slice(0, 2);
  return `<div class="sys-command-ask"><form class="sys-askbox" data-hm="askbox" aria-label="Ask the agent">
      <label class="sys-sr" for="hm-q">Ask the agent</label><input id="hm-q" name="q" type="text" autocomplete="off" spellcheck="false" enterkeyhint="send" maxlength="500" placeholder="${h(placeholderOf(role))}" data-ph="${h(placeholderOf(role, false))}" data-ph-short="${h(placeholderOf(role, true))}">
      <button type="submit" class="sys-send" data-hm="ask" aria-label="Ask the agent">${SEND}</button></form>
    ${sig || chips.length ? `<div class="sys-prompts" role="group" aria-label="Questions to ask">${sig ? `<button type="button" class="sys-chip sys-chip--sig" data-hm="sig">${h(sig)}${ARROW}</button>` : ''}${chips.map(c => `<button type="button" class="sys-chip" data-ask="${h(c)}">${h(c)}</button>`).join('')}</div>` : ''}</div>`;
}
const pillHTML = role => `<button type="button" class="sys-askbox sys-askbar" data-hm="ask"><span><span class="sys-sr">Ask the agent: </span><span data-ph="${h(placeholderOf(role, false))}" data-ph-short="${h(placeholderOf(role, true))}">${h(placeholderOf(role))}</span></span><span class="sys-send" aria-hidden="true">${SEND}</span></button>`;
const gridHTML = (...parts) => `<div class="sys-command-grid">${parts.join('')}</div>`;
const figsHTML = (figs, label, card) => figs.length ? `<div class="sys-figs${card ? ' sys-figs--card' : ''}" role="list" aria-label="${label}">${figs.map(f => `<div class="sys-fig" role="listitem"><span class="sys-fig-label">${f.label}</span><span class="sys-fig-value">${f.value}</span>${f.sub ? `<span class="sys-fig-sub">${f.sub}</span>` : ''}</div>`).join('')}</div>` : '';
/** A catalogue figure: tool figures carry the sample chip, modelled ones est. */
const kpiFig = t => ({ label: h(t.label), value: `${h(t.value)}${t.basis === 'sample' ? SAMPLE : t.modeled ? EST : ''}`, sub: h(t.sub) });
const attnRow = (x, i, max) => `<li class="sys-attn-row${i >= max ? ' is-more' : ''}"${x.id ? ` data-id="${h(x.id)}"` : ''}><span class="sys-attn-when${x.whenText ? ' sys-attn-when--text' : ''}"${x.st ? ` data-st="${x.st}"` : ''}>${x.when}</span>
  <div class="sys-attn-main">${x.open}${x.sub || x.acts || x.ask ? `<span class="sys-attn-meta">${x.sub ? `<span class="sys-attn-sub">${x.sub}</span>` : ''}${x.acts ? `<span class="sys-attn-acts">${x.acts}</span>` : ''}${x.ask ? '<span class="sys-attn-ask" aria-hidden="true">Ask →</span>' : ''}</span>` : ''}</div>${x.chip || ''}</li>`;
function attnHTML(title, items, quiet, max = 6) {
  return `<div class="sys-attn">${title ? `<h2 class="sys-attn-title" id="hm-attn-h">${title}</h2>` : ''}${items.length ? `<ol class="sys-attn-list"${title ? ' aria-labelledby="hm-attn-h"' : ''}>${items.map((x, i) => attnRow(x, i, max)).join('')}</ol>${items.length > max ? `<button type="button" class="sys-btn sys-btn--secondary sys-btn--sm" data-hm="all">All ${items.length}</button>` : ''}` : ''}
    ${quiet.filter(Boolean).length ? `<p class="sys-attn-quiet">${quiet.filter(Boolean).map(q => `<span>${q}</span>`).join('')}</p>` : ''}</div>`;
}
/** Drafts waiting for the role's OK as attention rows (they open the agent screen, where they are approved). */
const draftRows = role => waiting(role).slice(0, 5).map(x => ({ when: 'Draft', whenText: true, st: 'warn', open: `<a class="sys-attn-open" href="${AGENT}">${h(x.title || 'Draft')}</a>`, sub: h(x.app || ''), chip: '<span class="sys-chip">Not sent</span>' }));
const approvalLine = n => n ? '' : 'Nothing waiting for your approval.';
function whenOf(t) {
  const m = /^(\d{1,2}:\d{2})\s*(am|pm)$/i.exec(String(t || '').trim());
  return m ? { when: `${h(m[1])}<small>${h(m[2])}</small>` } : { when: h(t || '—'), whenText: true };
}
/** The role's own list from the catalogue as the day strip: each item asks the agent its own question. */
function dayHTML(role, { list = role.home?.list || [], title = role.home?.list_title || 'Today', id = 'hm-day-h' } = {}) {
  if (!list.length) return '';
  return `<section class="hm-sec" aria-labelledby="${id}"><div class="sys-sec-head"><h2 id="${id}">${h(title)}</h2><p>${list.length} ${plural(list.length, 'item')}</p></div>
    <ul class="sys-day">${list.map(x => `<li><button type="button" class="sys-day-item" data-ask="${h(x.prompt || x.title)}" aria-label="Ask about ${h(x.title)}"><time>${h(x.time)}</time><b>${h(x.title)}</b><span>${h(x.where)}</span>${x.chip ? itemChip(x.chip) : ''}<span class="sys-day-ask" aria-hidden="true">Ask →</span></button></li>`).join('')}</ul></section>`;
}

/* The film on the firm home: one player below the companies. Nothing loads until play is pressed (preload none, a poster
   still). The file is a 1080p web copy; every person in it is invented, which the line under it says. */
const FILM = `<section class="hm-sec hm-film" aria-labelledby="hm-film-h"><div class="sys-sec-head"><h2 id="hm-film-h">The film</h2><span class="hm-sub">1 min 13 s</span></div>
      <video class="hm-film-v" controls playsinline preload="none" poster="film/atl_birdie.jpg" aria-label="ATL Partners, one day with Birdie: a film of 1 minute 13 seconds"><source src="film/atl_birdie.mp4" type="video/mp4"></video>
      <p class="sys-src hm-src">Every person in the film is invented. Company logos belong to their owners.</p>
    </section>`;

/* ── the facts the firm home reads from data/firm.json ── */
function portfolio(firm) {
  const asOf = firm?.as_of;
  return (firm?.portcos || []).map(p => {
    const ex = p.status === 'exited' ? exitOf(firm, p) : null;
    const held = p.status === 'exited' ? null : yrsBetween(p.invested, asOf);
    return { p, id: MOD[p.name] || null, name: p.name, st: STATUS[p.status] || ['Not on file', ''], held, exact: exact(p.invested), ex, adds: (p.add_ons || []).length };
  });
}
/** Flagged: deals in the last 90 days, then current companies in (or within a year of) the typical exit window. */
function flaggedItems(firm, rows, { only } = {}) {
  const asOf = firm?.as_of, out = [];
  const recent = (firm?.deals || []).filter(d => { const n = daysBetween(d.date, asOf); return n != null && n >= 0 && n <= RECENT_DAYS; });
  for (const d of recent) {
    if (only && !dealsOf(firm, only).includes(d)) continue;
    const [t, st] = TYPE[d.type] || [d.type, ''];
    const fact = d.type === 'platform' ? `New platform: ${d.company}` : d.type === 'partial exit' ? `${d.company}: partial exit${d.counterparty ? ` to ${d.counterparty}` : ''}` : d.type === 'exit' ? `${d.company} sold${d.counterparty ? ` to ${d.counterparty}` : ''}` : d.company;
    const dt = toDate(d.date);
    out.push({ kind: 'deal', st: '', when: `${MON[dt.getMonth()]}<small>${dt.getDate()}</small>`, fact, sub: h(`Announced ${dayTxt(d.date)}`),
      open: `<a class="sys-attn-open" href="${h(d.source)}" target="_blank" rel="noopener">${h(fact)}</a>`,
      acts: `<a href="#/deal/overview">Deal record</a><button type="button" data-ask="${h(`Tell me about ${d.company} (${d.type}).`)}">Ask about it</button>`, chip: stChip(t, st) });
  }
  for (const r of rows) {
    if (r.p.status !== 'current' || r.held == null || (only && r.name !== only)) continue;
    const adds = `${r.adds} add-on${r.adds === 1 ? '' : 's'}`;
    if (r.held >= WINDOW_YRS) {
      const fact = `${r.name} is in the typical exit window`;
      out.push({ kind: 'window', id: r.name, st: 'warn', when: 'Now', whenText: true, fact, sub: h(`${r.held.toFixed(1)} yrs held · ${adds}`),
        open: `<a class="sys-attn-open" href="${coHref(r.p)}"><span class="sys-dot" ${coAttr(r.id)} aria-hidden="true"></span>${h(fact)}</a>`,
        acts: `<button type="button" data-ask="${h(`Brief me on this: ${fact}.`)}">Ask about it</button>`, chip: stChip('In exit window', 'warn') });
    } else if (r.held >= WINDOW_YRS - 1) {
      const d = toDate(r.p.invested), at = new Date(d.getFullYear() + WINDOW_YRS, d.getMonth(), d.getDate()), mo = Math.max(0, Math.round((WINDOW_YRS - r.held) * 12));
      const fact = `${r.name} reaches the typical exit window in ${MON[at.getMonth()]} ${at.getFullYear()}`;
      out.push({ kind: 'soon', id: r.name, st: 'info', when: `${mo}<small>mo</small>`, fact, sub: h(`${r.held.toFixed(1)} yrs held · ${adds}`),
        open: `<a class="sys-attn-open" href="${coHref(r.p)}"><span class="sys-dot" ${coAttr(r.id)} aria-hidden="true"></span>${h(fact)}</a>`,
        acts: `<button type="button" data-ask="${h(`Brief me on this: ${fact}.`)}">Ask about it</button>`, chip: stChip('Near exit window', 'info') });
    }
  }
  return out;
}
/** The headline: a count of what the list holds, read as facts ("Two deals in 90 days. Three companies in the exit window."). */
function headline(items, drafts) {
  const n = k => items.filter(x => k.includes(x.kind)).length, deals = n(['deal']), wins = n(['window']), soon = n(['soon']);
  const parts = [deals && `${numWord(deals)} ${plural(deals, 'deal')} in ${RECENT_DAYS} days`, wins && `${numWord(wins)} ${plural(wins, 'company', 'companies')} in the exit window`, !wins && soon && `${numWord(soon)} near the exit window`, drafts && `${numWord(drafts)} ${plural(drafts, 'draft')} waiting`].filter(Boolean);
  return parts.length ? `${parts.join('. ')}.` : `No deal in ${RECENT_DAYS} days and no exit window this year.`;
}
const addTxt = n => n ? `${n} add-on${n === 1 ? '' : 's'}` : 'No add-ons';
const heldTxt = r => r.held != null ? `${r.exact ? '' : 'About '}${r.held.toFixed(1)} yrs` : r.ex ? `Exited ${monYr(r.ex.date)}` : 'Exited';
const TILE_ORDER = ['Aero Accessories', 'Arrive Logistics', 'Trident Solutions', 'SkyMark + Rampmaster', 'SKY Leasing', 'Precise Aerospace & Defense', 'Valence Surface Technologies', 'Global Critical Logistics', 'Pilot Freight Services'];
const ord = r => { const i = TILE_ORDER.indexOf(r.name); return i < 0 ? 99 : i; };
const stRank = r => r.p.status === 'current' ? 0 : r.p.status === 'partially exited' ? 1 : 2;
function tilesHTML(rows) {
  const key = `<p class="sys-hold-key" aria-hidden="true"><span><i></i>Years with ATL, 0 to ${HOLD_SCALE}</span><span><i class="is-zone"></i>Typical exit window, ${WINDOW_YRS} and up</span></p>`;
  return `<div class="sys-tiles-box"><div class="sys-tiles">${rows.slice().sort((a, b) => stRank(a) - stRank(b) || ord(a) - ord(b)).map(r => {
    const v = r.held != null ? Math.min(r.held / HOLD_SCALE, 1) * 100 : 0;
    return `<a class="sys-tile" ${coAttr(r.id)} href="${coHref(r.p)}" aria-label="${h(`${r.name}: with ATL since ${monYr(r.p.invested) || 'a date not on file'}. ${heldTxt(r)}, ${addTxt(r.adds)}. ${r.st[0]}. Open ${r.name}`)}">
      <span class="sys-tile-name"><span class="sys-dot" aria-hidden="true"></span><span>${h(r.name)}</span></span>
      <span class="sys-tile-fig"><span class="sys-fig-label">With ATL since</span><span class="sys-fig-value">${h(monYr(r.p.invested) || '—')}</span></span>
      <span class="sys-hold"><span class="sys-hold-bar"><i style="--v:${v.toFixed(1)}%"></i></span><span class="sys-hold-meta"><span><b>${h(heldTxt(r))}</b>${r.held != null ? ' held' : ''}</span><span>${h(addTxt(r.adds))}</span></span></span>
      ${stChip(r.st[0], r.st[1])}</a>`;
  }).join('')}</div>${key}</div>`;
}
const SORTS = { company: r => ord(r), since: r => toDate(r.p.invested)?.getTime() ?? 0, held: r => r.held ?? -1, adds: r => r.adds, status: r => stRank(r) * 100 + ord(r) };
function tableHTML(rows, sort) {
  const by = SORTS[sort.key] || SORTS.status, dir = sort.dir;
  const list = rows.slice().sort((a, b) => (by(a) - by(b)) * dir || ord(a) - ord(b));
  const th = (key, label, cls = '') => `<th scope="col"${cls ? ` class="${cls}"` : ''} aria-sort="${sort.key === key ? (dir > 0 ? 'ascending' : 'descending') : 'none'}"><button type="button" class="sys-sort" data-sort="${key}">${label}</button></th>`;
  const row = r => `<tr tabindex="0" data-id="${h(r.name)}" aria-label="${h(r.name)}: open the details">
      <td><span class="hm-co" ${coAttr(r.id)}><span class="sys-dot" aria-hidden="true"></span><b>${h(r.name)}</b></span></td>
      <td class="sys-n hm-cell" data-label="With ATL since">${h(monYr(r.p.invested) || '—')}</td>
      <td class="sys-n hm-cell" data-label="Held">${h(heldTxt(r))}<span class="hm-sub"><span class="hm-nw">${h(addTxt(r.adds))}</span></span></td>
      <td class="hm-cell hm-wrap">${h(r.p.fund || 'Not on file')}</td>
      <td class="hm-st">${stChip(r.st[0], r.st[1])}</td></tr>`;
  return `<div class="sys-table-wrap"><table class="sys-table"><caption class="sys-sr">${rows.length} companies. Press a column head to sort.</caption>
    <thead><tr>${th('company', 'Company')}${th('since', 'With ATL since', 'sys-n')}${th('held', 'Held', 'sys-n')}<th scope="col" class="hm-wrap">Fund</th>${th('status', 'Status')}</tr></thead>
    <tbody>${list.map(row).join('')}</tbody></table></div>`;
}
/** The side panel for one company: reported facts, add-ons and deals, each with its announcement. */
function openCompany(ctx, firm, r) {
  const { ui, inspector } = ctx, p = r.p;
  const deals = dealsOf(firm, p.name).sort((a, b) => String(b.date).localeCompare(String(a.date)));
  inspector.open({ title: h(p.name), sub: h(p.what || ''), color: r.id ? `var(--co-${r.id})` : 'var(--sys-brand)', sections: [
    { label: 'At a glance', html: ui.kv({ Status: r.st[0], 'With ATL since': h(dayTxt(p.invested) || 'Not on file'), ...(p.announced ? { Announced: h(dayTxt(p.announced)) } : {}), Held: h(heldTxt(r)), Fund: h(p.fund || 'Not on file'), ...(p.co_investors?.length ? { 'Co-investors': h(p.co_investors.join(', ')) } : {}), Headquarters: h(p.hq || 'Not on file') }) + (p.note ? `<p class="small">${h(p.note)}</p>` : '') },
    { label: `Add-ons · ${r.adds}`, html: r.adds ? ui.timeline(p.add_ons.map(a => ({ date: dayTxt(a.date), html: `${h(a.name)}${a.source ? ` <a class="dim" href="${h(a.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` : ''}` }))) : '<div class="small dim">None on file</div>' },
    deals.length ? { label: `Deals on file · ${deals.length}`, html: ui.timeline(deals.map(d => ({ date: dayTxt(d.date), html: `${h((TYPE[d.type] || [d.type])[0])}: ${h(d.company)}${d.counterparty ? ` <span class="dim">· ${h(d.counterparty)}</span>` : ''} <a class="dim" href="${h(d.source)}" target="_blank" rel="noopener" aria-label="Source">↗</a>` }))) } : null,
    p.source ? { label: 'Sources', html: `<div class="small">${ui.source('ATL Partners announcement', p.source)}</div>` } : null,
  ].filter(Boolean), actions: [...(r.id ? [{ label: `Open ${h(p.name)}`, href: `#/${r.id}/overview` }] : []), { label: 'Deal record', href: '#/deal/overview' }] });
}

async function firmHome(ctx, role, live) {
  const { el, ui, data, app } = ctx;
  const firm = await data.research('firm');
  if (!live()) return;
  if (!firm) { el.innerHTML = `<div class="hm">${ui.note('The firm facts did not load. Reload the page to try again.', 'warn')}</div>`; return; }
  const rows = portfolio(firm);
  const items = flaggedItems(firm, rows), drafts = draftRows(role);
  const cur = rows.filter(r => r.p.status === 'current'), part = rows.filter(r => r.p.status === 'partially exited'), gone = rows.filter(r => r.p.status === 'exited');
  const deals = (firm.deals || []).slice().sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const aum = firm.aum;
  const figs = [
    aum?.value_usd ? { label: 'Regulatory AUM', value: h(aum$(aum.value_usd)), sub: h(`Form ADV · ${dayTxt(aum.as_of)}`) } : { label: 'Regulatory AUM', value: 'Not on file', sub: '' },
    { label: 'Current companies', value: String(cur.length), sub: h([part.length && `${part.length} partly exited`, gone.length && `${gone.length} realized`].filter(Boolean).join(' · ')) },
    { label: 'Deals on file', value: String(deals.length), sub: deals[0] ? h(`Latest ${dayTxt(deals[0].date)}`) : '' },
  ];
  const asOf = dayTxt(firm.as_of);
  const band = bandHTML({
    kicker: `${h(greeting())} · ${h(role.title)}`,
    title: h(headline(items, drafts.length)),
    lead: asOf ? `From ATL's announcements and SEC Form ADV, as of ${h(asOf)}.` : '',
    body: askBoxHTML(role) + gridHTML(figsHTML(figs, 'Firm figures, reported'),
      attnHTML(`Flagged · ${items.length + drafts.length}`, [...items, ...drafts], [approvalLine(drafts.length), `Results reported: 0 of ${cur.length} companies (none on file).`])),
  });
  let view = 'tiles'; try { if (localStorage.getItem(COS_KEY) === 'table') view = 'table'; } catch { /* tiles */ }
  const sort = { key: 'status', dir: 1 };
  el.innerHTML = `<div class="hm hm-firm">${band}
    <section class="hm-sec hm-cos" aria-labelledby="hm-cos-h"><div class="sys-sec-head"><h2 id="hm-cos-h">${h(numWord(rows.length))} companies</h2>
      <div class="sys-chips" role="group" aria-label="Show the companies as"><button type="button" class="sys-chip" data-cos="tiles">Tiles</button><button type="button" class="sys-chip" data-cos="table">Table</button></div></div>
      <div class="hm-cos-body"></div>
      ${asOf ? `<span data-asof>${h(asOf)}</span>` : ''}
      <p class="sys-src hm-src" data-src>${ui.source('ATL Partners portfolio and news pages', firm.firm?.website ? `${firm.firm.website}/portfolio/` : null, asOf)}; regulatory AUM from ${aum?.source ? `<a href="${h(aum.source)}" target="_blank" rel="noopener">SEC Form ADV</a>` : 'SEC Form ADV'}, filed ${h(dayTxt(aum?.filed))}. <a href="#/pe/overview">Private equity</a> · <a href="#/deal/overview">Deal record</a></p>
      <p class="sys-src hm-src" data-method>Flagged: deals announced in the last ${RECENT_DAYS} days, and current companies held ${WINDOW_YRS} years or more (the typical exit window) or within a year of it. Years held run from the announced investment date to the as-of date; a year-only date reads "about". No revenue, EBITDA or fund marks are on file for ATL, so none are shown. Results reported counts the monthly company results connected to this page: none yet.</p>
    </section>
    ${FILM}
    ${pillHTML(role)}</div>`;
  wire(el);
  const body = el.querySelector('.hm-cos-body');
  const paint = focusSort => {
    el.querySelectorAll('[data-cos]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.cos === view)));
    body.innerHTML = view === 'table' ? tableHTML(rows, sort) : tilesHTML(rows);
    body.querySelectorAll('tbody tr').forEach(tr => {
      const r = rows.find(x => x.name === tr.dataset.id);
      tr.onclick = () => r && openCompany(ctx, firm, r);
      tr.onkeydown = e => { if ((e.key === 'Enter' || e.key === ' ') && e.target === tr) { e.preventDefault(); openCompany(ctx, firm, r); } };
    });
    body.querySelectorAll('[data-sort]').forEach(b => { b.onclick = () => { const k = b.dataset.sort; sort.dir = sort.key === k ? -sort.dir : (k === 'company' || k === 'status' ? 1 : -1); sort.key = k; paint(k); }; });
    if (focusSort) body.querySelector(`[data-sort="${focusSort}"]`)?.focus();
  };
  el.querySelectorAll('[data-cos]').forEach(b => { b.onclick = () => { view = b.dataset.cos; try { localStorage.setItem(COS_KEY, view); } catch { /* this visit only */ } paint(); }; });
  paint();
  app.index(rows.map(r => ({ label: r.name, sub: `${r.st[0]} · ${r.p.what || ''}`, href: coHref(r.p), kind: 'Company', color: r.id ? `var(--co-${r.id})` : 'var(--sys-brand)' })));
}

/* Company leadership (and investor relations, for the fund): the band reads the company. Its headline is the role's own first
   line, its figures the role's three, its list that company's flagged items and the drafts waiting for this role. */
async function companyHome(ctx, role, live) {
  const { el, data } = ctx;
  const co = role.co, org = (Session.orgs() || []).find(o => o.id === role.org);
  const firm = await data.research('firm');
  if (!live()) return;
  const name = co ? (org?.name || co) : 'ATL Partners';
  const rows = portfolio(firm), row = co ? rows.find(r => r.id === co) : null;
  const items = co && row ? flaggedItems(firm, rows, { only: row.name }) : [], drafts = draftRows(role);
  const lead = role.home?.lead, n = items.length + drafts.length;
  const held = row && row.held != null ? `Held ${row.held.toFixed(1)} yrs · ${h(addTxt(row.adds))}` : '';
  const band = bandHTML({
    kicker: `${h(name)} · ${h(role.title)}`,
    title: h(firstSentence(lead) || name),
    lead: h(afterFirst(lead)),
    body: askBoxHTML(role) + gridHTML(figsHTML((role.home?.kpis || []).slice(0, 3).map(kpiFig), `${h(name)} figures`),
      attnHTML(n ? `Flagged · ${n}` : '', [...items, ...drafts], [n ? '' : `Nothing flagged for ${h(name)}.`, approvalLine(drafts.length), held])),
  });
  el.innerHTML = `<div class="hm hm-co-home"${co ? ` data-co="${h(co)}"` : ''}>${band}
    ${dayHTML(role)}
    <p class="sys-src hm-src" data-method>Dates, add-ons and deals are from ATL's announcements. Figures marked sample come from the company's tool (Apr 2026 build), not from company results.</p>
    ${pillHTML(role)}</div>`;
  wire(el);
}

/* Office and field: the band holds the role's figures and its list as attention rows. */
async function roleHome(ctx, role) {
  const { el } = ctx;
  const org = (Session.orgs() || []).find(o => o.id === role.org);
  const list = Array.isArray(role.home?.list) ? role.home.list : [];
  const lead = role.home?.lead;
  const drafts = draftRows(role);
  const rows = list.map(x => ({ ...whenOf(x.time), st: x.chip && /urgent|late|risk/i.test(x.chip) ? 'warn' : '', open: `<button type="button" class="sys-attn-open" data-ask="${h(x.prompt || x.title)}">${h(x.title)}</button>`, sub: h(x.where), ask: true, chip: x.chip ? itemChip(x.chip) : '' }));
  const sample = /sample/i.test(role.home?.list_title || '');
  const title = String(role.home?.list_title || 'Today').replace(/\s*·\s*sample data$/i, '');
  el.innerHTML = `<div class="hm hm-role"${role.co ? ` data-co="${h(role.co)}"` : ''}>${bandHTML({ kicker: `${h(org?.name || role.dept || '')} · ${h(role.title)}`, title: h(firstSentence(lead) || role.title), lead: h(afterFirst(lead)),
      body: askBoxHTML(role) + gridHTML(figsHTML((role.home?.kpis || []).slice(0, 3).map(kpiFig), 'Figures'),
        attnHTML(`${h(title)} · ${list.length + drafts.length}${sample ? ` ${SAMPLE}` : ''}`, [...drafts, ...rows], [approvalLine(drafts.length)], 5)) })}
    <p class="sys-src hm-src" data-method>Figures marked sample come from the company's tool (Apr 2026 build), not from company results.</p>
    ${pillHTML(role)}</div>`;
  wire(el);
}

function wire(el) {
  el.querySelectorAll('[data-hm="all"]').forEach(b => { b.onclick = () => { b.previousElementSibling?.classList.add('is-all'); b.hidden = true; b.previousElementSibling?.querySelector('.is-more .sys-attn-open')?.focus(); }; });
  // the ask box: a question opens the dock and is asked there; empty, it opens the dock
  el.querySelectorAll('form[data-hm="askbox"]').forEach(f => { f.onsubmit = e => { e.preventDefault(); const q = f.q.value.trim(); f.q.value = ''; if (dockCtl) dockCtl.ask(q ? { text: q } : null); else location.hash = AGENT; }; });
  el.querySelectorAll('[data-hm="sig"]').forEach(b => { b.onclick = () => dockCtl ? dockCtl.ask({ sig: true }) : (location.hash = AGENT); });
  el.querySelectorAll('[data-ask]').forEach(b => { b.onclick = () => dockCtl ? dockCtl.ask({ text: b.dataset.ask }) : (location.hash = AGENT); });
  el.querySelectorAll('button[data-hm="ask"]:not([type="submit"])').forEach(b => { b.onclick = () => dockCtl ? dockCtl.open() : (location.hash = AGENT); });
}

/* ── The agent docked at the right of the home: the role agent page in its dock form (agent.html?embed=1&dock=1), following
   the role in view. It starts closed; a question asked in the band, a prompt or a row's "Ask about it" opens it. At 1200px
   and wider it opens as a column (kept open across visits once opened with Ask); narrower it opens over the home. ── */
const X_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="m4 4 8 8M12 4l-8 8"/></svg>';
const dockHTML = () => `<aside class="hm-dock" id="hm-dock" aria-labelledby="hm-dock-h" hidden>
  <div class="hm-dock-head"><div class="hm-dock-title"><h2 class="sys-card-title" id="hm-dock-h">Agent</h2><button type="button" class="hm-dock-who" data-hm="who" aria-haspopup="dialog"></button></div>
    <button type="button" class="sys-btn sys-btn--ghost sys-btn--sm" data-hm="clear" hidden>Clear</button>
    <button type="button" class="sys-btn sys-btn--ghost sys-btn--sm sys-btn--icon" data-hm="close" aria-label="Close">${X_ICON}</button></div>
  <div class="hm-dock-body"></div></aside>`;
let dockCtl = null;

function mountDock(ctx, split) {
  const wide = matchMedia('(min-width:1200px)');
  const dock = split.querySelector('.hm-dock'), body = dock.querySelector('.hm-dock-body');
  const who = dock.querySelector('[data-hm="who"]'), clear = dock.querySelector('[data-hm="clear"]');
  const frame = ctx.app?.frame, askBtn = () => document.querySelector('[data-sys-ask]');
  const saved = () => { try { return localStorage.getItem(DOCK_KEY); } catch { return null; } };
  let open = false, unembed = null, iframe = null, thread = false, sendGen = 0;
  const syncClear = () => { clear.hidden = !thread; };
  const ensure = () => {
    if (unembed) return;
    unembed = embedView({ el: body }, 'agent.html', { title: 'Agent', params: { dock: '1' } });
    iframe = body.querySelector('iframe');
    iframe.addEventListener('load', () => {
      try {
        const w = iframe.contentWindow;
        w.addEventListener('keydown', e => { if (e.key === 'Escape' && open && !wide.matches && !w.document.querySelector('.ch-ac:not([hidden])')) { e.preventDefault(); e.stopPropagation(); set(false, { focus: true }); } }, true);
      } catch { /* not same origin */ }
    });
  };
  const composer = () => { try { return iframe?.contentDocument?.querySelector('#ca-chat textarea') || null; } catch { return null; } };
  const focusIn = (n = 0) => { if (!open) return; const ta = composer(); if (ta) ta.focus({ preventScroll: true }); else if (n < 50) setTimeout(() => focusIn(n + 1), 100); };
  const send = msg => {
    const my = ++sendGen;
    const go = (n = 0) => {
      if (my !== sendGen || !open) return;
      let ready = false;
      try { ready = !!(iframe?.contentWindow?.__agent && composer()); } catch { /* not yet */ }
      if (ready) { try { iframe.contentWindow.postMessage({ type: 'atl:dock-ask', ...msg }, location.origin); } catch { /* gone */ } }
      else if (n < 150) setTimeout(() => go(n + 1), 100);
    };
    go();
  };
  function set(on, { focus = false, keep = false, quiet = false } = {}) {
    const had = dock.contains(document.activeElement) || (!!iframe && document.activeElement === iframe);
    open = on;
    if (on) ensure();
    dock.hidden = !on;
    split.classList.toggle('is-docked', on);
    frame?.setAskState?.(on);
    if (keep && wide.matches) { try { localStorage.setItem(DOCK_KEY, on ? 'open' : 'closed'); } catch { /* this visit only */ } }
    if (on && focus) focusIn();
    else if (!on && !quiet && (focus || had)) askBtn()?.focus();
  }
  const toggle = () => set(!open, { focus: true, keep: true });
  frame?.setAsk?.(toggle);
  who.onclick = () => document.querySelector('[data-sys-viewas] .sys-viewas-btn')?.click();
  clear.onclick = () => {
    try { iframe?.contentWindow?.postMessage({ type: 'atl:dock-clear' }, location.origin); } catch { /* gone */ }
    if (iframe) focusIn(); else dock.querySelector('[data-hm="close"]').focus();
  };
  dock.querySelector('[data-hm="close"]').onclick = () => set(false, { focus: true, keep: true });
  dock.addEventListener('keydown', e => { if (e.key === 'Escape' && open && !wide.matches) { e.preventDefault(); set(false, { focus: true }); } });
  const onDown = e => { const t = e.target; if (open && !wide.matches && t instanceof Element && !dock.contains(t) && !askBtn()?.contains(t) && !t.closest('[data-sys-viewas]')) set(false); };
  document.addEventListener('pointerdown', onDown, true);
  const onWide = () => set(wide.matches && saved() === 'open');
  wide.addEventListener('change', onWide);
  // the agent page in the frame: whether its thread has a message (Clear), the Ask hotkey pressed inside it, and a typed street
  // address (ATL Partners OS has no address lookup, so the reply line says so)
  const onMsg = e => {
    if (e.origin !== location.origin || !iframe || e.source !== iframe.contentWindow || !e.data || typeof e.data !== 'object') return;
    if (e.data.type === 'atl:dock') { thread = !!e.data.thread; syncClear(); }
    else if (e.data.type === 'atl:dock-toggle') toggle();
    else if (e.data.type === 'atl:address') { try { iframe.contentWindow.postMessage({ type: 'atl:address-done', id: e.data.id, status: 'error', text: 'Address lookup is not part of ATL Partners OS yet.' }, location.origin); } catch { /* gone */ } }
  };
  addEventListener('message', onMsg);
  const update = role => { const org = role.org === 'atl' || !role.org ? { name: 'ATL Partners' } : (Session.orgs() || []).find(o => o.id === role.org); const t = `${role.title}${org ? ` · ${org.name}` : ''}`; who.textContent = t; who.setAttribute('aria-label', `Viewing as ${t}. Change`); };
  onWide();
  return {
    update, open: () => set(true, { focus: true, keep: true }),
    ask(msg) { set(true, { focus: true }); if (msg) send(msg); },
    destroy() { sendGen++; removeEventListener('message', onMsg); document.removeEventListener('pointerdown', onDown, true); wide.removeEventListener('change', onWide); frame?.setAskState?.(false); frame?.setAsk?.(null); unembed?.(); },
  };
}

async function overview(ctx) {
  injectCss();
  await Session.ready();
  let alive = true, gen = 0, io = null;
  const host = ctx.el;
  host.classList.add('hm-docked');
  host.innerHTML = `<div class="hm-split"><div class="hm-mainc"></div>${dockHTML()}</div>`;
  const split = host.firstElementChild, main = split.querySelector('.hm-mainc'), mctx = { ...ctx, el: main };
  document.documentElement.dataset.homeDock = '';
  const dock = dockCtl = mountDock(ctx, split);
  // the sticky pill shows only while the band's ask box is out of view
  const watchPill = () => {
    io?.disconnect(); io = null;
    const pill = main.querySelector('.sys-askbar'); if (!pill) return;
    const box = main.querySelector('form[data-hm="askbox"]');
    if (!box || typeof IntersectionObserver === 'undefined') { pill.toggleAttribute('data-show', true); return; }
    io = new IntersectionObserver(es => { for (const e of es) pill.toggleAttribute('data-show', !e.isIntersecting); }, { root: main, threshold: 0 });
    io.observe(box);
  };
  const draw = async ({ keepScroll = false } = {}) => {
    const my = ++gen, live = () => alive && my === gen && main.isConnected;
    const top = main.scrollTop;
    if (!keepScroll) ctx.inspector.close();
    const role = Session.role(), kind = homeKind(role);
    host.dataset.home = kind;
    dock.update(role);
    if (!keepScroll) main.scrollTop = 0;
    await (kind === 'firm' ? firmHome : kind === 'company' ? companyHome : roleHome)(mctx, role, live);
    if (live()) { watchPill(); if (keepScroll) main.scrollTop = top; }
  };
  const stop = Session.onChange((r, what) => { if (alive && what === 'role') draw(); });
  const narrow = matchMedia(PHONE), onNarrow = () => { for (const e of main.querySelectorAll('[data-ph-short]')) { const t = narrow.matches ? e.dataset.phShort : e.dataset.ph; if (e.tagName === 'INPUT') e.placeholder = t; else e.textContent = t; } };
  narrow.addEventListener('change', onNarrow);
  // a draft approved or made on the agent screen (same browser) changes the attention list: the home draws again in place
  const onStore = e => { if (alive && e.key === APPROVALS_KEY) draw({ keepScroll: true }); };
  addEventListener('storage', onStore);
  await draw();
  return () => {
    alive = false; stop(); removeEventListener('storage', onStore); narrow.removeEventListener('change', onNarrow); io?.disconnect();
    dock.destroy(); if (dockCtl === dock) dockCtl = null;
    delete host.dataset.home; host.classList.remove('hm-docked'); delete document.documentElement.dataset.homeDock;
  };
}

/* The agent inside the shell: agent.html in its embedded form, following the role in view. */
async function agentView(ctx) {
  await Session.ready();   // the role list must be in before the address is built, or the page opens as the default role
  return embedView(ctx, 'agent.html', { title: 'Agent' });
}

export default {
  id: 'home', name: 'Home', tag: 'ATL', color: 'var(--sys-brand)',
  tagline: 'Today, by role',
  views: [
    { id: 'overview', name: 'Overview', icon: '◉', render: overview },
    { id: 'agent', name: 'Agent', icon: '◍', flush: true, render: agentView },
  ],
};
