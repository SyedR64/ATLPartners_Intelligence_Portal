/* ═══════════════════════════════════════════════════════════════════════════
   ATL Partners OS chat — grounded assistant for the portal.
   • Deterministic intents answer from the portal's own datasets (no backend, no key).
   • Retrieval fallback searches an index built from research metadata.
   • Hosted backend (assets/backend.js, discovered on first use): precomputed Claude deep
     dives, hosted Claude for open questions, "Expand with Claude" on grounded answers,
     feedback and saved threads. Everything degrades to the grounded engine when it is off.
   • A docked assistant (mode 'floating') sends the hosted assistant what is on screen behind it (viewContext); questions about the
     view ("what does this mean", "what am I looking at") go to the hosted assistant first.
   • Visitors see plain labels ("From the portfolio data", "Deep research", "Prepared answer") and an
     "About this assistant" note. The key/model dialog (bring-your-own Anthropic key, stored
     only in this browser) opens only with ?dev=1, or from About when no hosted backend is live.
   Usage:  import { Chat } from '/assets/chat.js';
           Chat.mount(document.querySelector('#hero-chat'), { persona: 'portal', mode: 'inline' });
           Chat.mount(null, { persona: 'portal', mode: 'floating' });
   ═══════════════════════════════════════════════════════════════════════════ */
import { Data, Fmt, Live, esc } from './core.js?v=20261209j';
import { Session } from './session.js?v=20261209j';
import * as GI from './globe-intents.js?v=20261209j';

const ROOT = new URL('../', import.meta.url).href;              // repo root, works from any page depth
const APP = ROOT + 'app.html';
const LOGO = new URL('../atl_logo.png', import.meta.url).href;  // the ATL Partners mark, used as the assistant's avatar and launcher
const LOGOS = {};
const logoOf = id => LOGOS[id] || LOGO;
const SITE = 'https://syedr64.github.io/ATLPartners_Intelligence_Portal/';   // the site's first public address
const SITE_NOW = ['https://atlpartners-agent.vercel.app/', 'https://atlpartners-desk.vercel.app/'];   // the site's own address (and its earlier one)
const ownPath = u => { for (const p of [SITE, ...SITE_NOW]) if (u.startsWith(p)) return u.slice(p.length); return null; };   // a link into this site → its path, else null
const MODEL_DEFAULT = 'claude-opus-5-5';
const KEY_LS = 'atl-anthropic-key', MODEL_LS = 'atl-anthropic-model', MODE_LS = 'atl-chat-llm';
/** Owner tools (key/model dialog, slash-command menu, key hints) appear only with ?dev=1 in the page URL. */
const DEV = (() => { try { return new URLSearchParams(location.search).get('dev') === '1'; } catch { return false; } })();
const $ = (s, r = document) => r.querySelector(s);
const link = (href, label) => `<a class="ch-link" href="${esc(href)}"><span class="t">${esc(label)}</span> →</a>`;   // the label is its own box, so a long one ends in an ellipsis inside the pill
const app = (hash, label) => link(APP + hash, label);
const n = (v, d = 0) => `<span class="ch-num">${Fmt.num(v, d)}</span>`;
const money = v => `<span class="ch-num">${Fmt.money(v)}</span>`;
/* lever baseline / target: thousands separators for numbers (9,355 not 9355), dash when missing */
const bt = v => v == null || v === '' ? '—' : typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: 2 }) : String(v);
/** Shorten prose on a word boundary and mark the cut, so no answer ends mid-word. */
const clip = (v, n) => { const t = String(v ?? '').replace(/\s+/g, ' ').trim(); if (t.length <= n) return t; const c = t.slice(0, n); const sp = c.lastIndexOf(' '); return (sp > n * 0.6 ? c.slice(0, sp) : c).replace(/[\s,;:.(–—-]+$/, '') + '…'; };
const sentences = (v, k = 3) => { const t = (Array.isArray(v) ? v.slice(0, k).join(' ') : String(v || '').split('. ').slice(0, k).join('. ')).trim(); return t.charAt(0).toUpperCase() + t.slice(1); };
/** Phase title and month span across plan schemas: {phase:'Phase 1 – X', months:'0-12'} or {phase:1, name:'X', months:{start,end} | [a,b]}. */
const phaseName = p => { const t = String(p.name || (typeof p.phase === 'string' ? p.phase : '') || ''); const m = t.match(/^Phase\s*\d+\s*(?:\(([^)]*)\))?\s*[-–—·:]\s*(.+)$/i); return m ? `${m[2]}${m[1] ? ` (${m[1]})` : ''}` : t; };
const phaseMonths = p => { const m = p.months; if (m == null) return ''; if (Array.isArray(m)) return m.length >= 2 ? `${m[0]}–${m[1]} mo` : String(m[0] ?? ''); if (typeof m === 'object') return m.start != null && m.end != null ? `${m.start}–${m.end} mo` : ''; const t = String(m).trim(); return /^\d+\s*[-–]\s*\d+\+?$/.test(t) ? `${t.replace(/\s*[-–]\s*/, '–')} mo` : t; };
/** A dataset named in prose: its readable name now, an inline [n] reference once the answer is polished. */
const cite = k => `<span data-cite="${esc(k)}">${esc(srcLabel(k))}</span>`;
const tbl = (head, rows) => `<table><thead><tr>${head.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, i) => `<td class="${typeof c === 'number' ? 'n' : ''}">${typeof c === 'number' ? Fmt.num(c) : c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
/** Short company names for answer headings (six words or fewer). */
const COS_S = { aa: 'Aero Accessories', ar: 'Arrive', tr: 'Trident', sk: 'SkyMark', sl: 'SKY Leasing' };
const COS = { aa: 'Aero Accessories', ar: 'Arrive Logistics', tr: 'Trident Solutions', sk: 'SkyMark + Rampmaster', sl: 'SKY Leasing' };
const CO_RX = { aa: /aero accessories|repair stations?|\bmro\b|part 145/i, ar: /\barrive\b|carriers?|freight|brokerage|truckload/i, tr: /trident|federal|govcon|contracts? (?:bid|opportunit)|\bdod\b/i, sk: /skymark|rampmaster|ground support|\bgse\b|airports?/i, sl: /sky leasing|lessees?|aircraft leas|airlines?/i };
const coOf = q => Object.keys(CO_RX).find(k => CO_RX[k].test(q));
/** Live progress from inside an intent ("Computing from 248 core zips"); a no-op when no answer is in flight. */
let ACTIVE = null;
const progress = t => { try { ACTIVE?.progress?.(t); } catch { /* status only */ } };

/* ── Hosted backend: imported and discovered on first use; every path degrades to the grounded engine ── */
const BACKEND_JS = './backend.js?v=20261209j';
let BE = null, BE_P = null, BE_RETRY = 0;
function backend() {
  // The check on page load can land on a cold start and miss: when the backend looked offline, check again (at most every 15 s).
  if (BE_P && BE && !BE.endpoint && Date.now() - BE_RETRY > 15000) {
    BE_RETRY = Date.now();
    BE_P = BE.discover().catch(() => null).then(() => { WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } }); return BE; });
  }
  // Live answers were reported off (a rejected key, a billing problem): ask the backend to check again, so the page recovers once it is fixed.
  // Backend.verify() does this at most once per ten minutes, and the backend limits the check itself.
  if (BE && BE.endpoint && BE.llm === false) BE.verify?.().then(changed => { if (changed) WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } }); }).catch(() => {});
  if (!BE_P) BE_P = import(BACKEND_JS).then(async m => {
    const B = m.Backend || m.default; if (!B) return null; BE = B;
    try { await B.discover(); } catch { /* offline: grounded only */ }
    WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } });
    // After a cold start the backend has not used its model yet, and an instance that saw a failure keeps reporting it: ask it to check,
    // and update the header if the answer changes whether live answers work.
    B.verify?.().then(changed => { if (changed) WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } }); }).catch(() => {});
    return B;
  }).catch(e => { console.debug('assistant backend unavailable', e?.message || e); return null; });
  return BE_P;
}
/** Hosted Claude is live (endpoint answered /health with a model key the provider accepts). */
const hosted = () => !!(BE?.endpoint && BE.llm);
/** The backend answered, but its research assistant cannot answer right now: the header says so instead of "Online". */
const limited = () => !!(BE?.endpoint && BE.llm === false);
const LIMITED_TIP = 'Live answers are unavailable right now. Answers come from the portfolio data.';
const stateText = busy => busy ? 'Working' : limited() ? 'Limited' : 'Online';
const GENERATIVE_RX = /^(write|draft|compose|summari[sz]e|explain|compare|rewrite|translate|brainstorm|outline|pitch|prepare|suggest|recommend|critique|review|assess)\b|\b(note|memo|email|letter|script|talking points|bullet points|one-pager|agenda|pros and cons|trade-?offs)\b|\b(what do you think|should (we|atl|the firm)|how would you|in your view)\b/i;
/* ── Questions about what is on screen, and what the screen says ──────────── */
const SCREEN_NOUN = '(?:maps?|charts?|graphs?|views?|pages?|screens?|scenes?|pictures?|tables?|panels?|cards?|dashboards?|legends?|layers?|numbers?|figures?|kpis?|tiles?|columns?|hex(?:es|agons?)?|dots?|discs?|rings?|arcs?|lines?|bars?|colou?rs?|heights?|shading|badges?|chips?|alerts?|polygons?|shapes?)';
const MAP_NOUN = '(?:maps?|charts?|graphs?|views?|pages?|screens?|scenes?|legends?|layers?|columns?|hex(?:es|agons?)?|dots?|discs?|rings?|arcs?|colou?rs?|heights?|shading|polygons?|shapes?)';
/** "What does this mean", "what am I looking at", "explain this map", "why is Lancaster highlighted": the visitor is asking about the view
    in front of them. These go to the research assistant with the view's own text; a grounded intent is only the fallback. */
const ON_SCREEN = `(?:here|on (?:the|this|my) ${SCREEN_NOUN}|in (?:the|this) ${SCREEN_NOUN})`;
const VIEW_RX = new RegExp([
  // "what does this mean" must end there or point at the screen: "what does this mean for add-on targets in NJ" is a follow-up, not a view question
  `\\bwhat (?:does|do|did|is|are|might|could) (?:this|that|it|these|those|all (?:of )?(?:this|that))(?: all)? (?:mean|show|tell|say|represent|imply|signify|indicate)(?: me| us)?(?:\\s*[?.!]*$| ${ON_SCREEN}\\b)`,
  `\\bwhat (?:does|do|is|are) (?:this|that|these|those) ${SCREEN_NOUN}\\b.{0,40}\\b(?:mean|means|show|shows|showing|tell|telling|say|saying|represent|represents)\\b`,
  `\\bwhat (?:does|do|is|are) the ${MAP_NOUN}\\b.{0,30}\\b(?:mean|means|show|shows|showing|represent|represents)\\b`,
  "\\bwhat (?:am i|are we|i'?m|we'?re) (?:seeing|looking at|viewing|watching)\\b",
  "\\b(?:that|what|which) (?:i'?m|i am|we'?re|we are) (?:seeing|looking at|viewing|watching)\\b",
  `\\b(?:explain|interpret|decode|describe|unpack|walk me through|talk me through|make sense of|help me (?:read|understand)|how (?:do|should) (?:i|we) read) (?:this|that|these|those) ${SCREEN_NOUN}\\b`,
  `\\b(?:explain|interpret|decode|walk me through|make sense of|help me (?:read|understand)|how (?:do|should) (?:i|we) read) the ${MAP_NOUN}\\b`,
  "\\b(?:explain|interpret|unpack|make sense of) (?:this|that|what i'?m seeing|what'?s on (?:the |my )?screen)(?: to me| for me| please)?\\s*[?.!]*$",
  // the colour or state must end the question: "why are add-on targets in red states cheaper" is not about the screen
  `\\bwhy (?:is|are) .{1,60}\\b(?:highlighted|flagged|flashing|pulsing|glowing|shaded|lit up|colou?red(?: [a-z]+)?|red|orange|amber|yellow|green|blue|purple|taller)(?: ${ON_SCREEN})?\\s*[?.!]*$`,
  `\\bwhat'?s on (?:this|the|my) (?:screen|page|map|view)\\b`,
  `\\bwhat'?s (?:this|that)(?: ${SCREEN_NOUN})?(?: showing| telling me| about| for| here)?\\s*[?.!]*$`,
].join('|'), 'i');
const VIEW_CHARS = 3600;   // about 900 tokens: the view's own words and figures, never its tables
/** What the visitor has on screen behind a docked assistant: view title, headline, lead, status chips, KPI tiles, notes, section titles
    and whatever the view reports about itself (window.ATLView.describe, e.g. the 3D map's scene and live alerts). Read from the DOM at
    ask time, so it is always the view as shown: nothing inside a closed section (a <details> that is not open; its summary line is on
    screen and still counts). Plain text; no table rows, form values or query strings. Returns null off a page. */
function viewContext() {
  try {
    const root = document.getElementById('content') || document.querySelector('main') || document.body; if (!root) return null;
    const txt = el => String(el?.innerText ?? el?.textContent ?? '').replace(/\s+/g, ' ').trim();
    const all = (sel, k) => [...root.querySelectorAll(sel)].filter(e => !e.closest('.ch, [hidden], .leaflet-container, details:not([open]) > :not(summary)')).slice(0, k);
    const page = String(document.title || '').replace(/\s*·\s*(?:ATL Partners OS|ATL Partners Desk)\s*$/, '').trim();
    let own = null; try { own = (window.ATLView || window.BSPView)?.describe?.() || null; } catch { own = null; }
    const h1 = txt(all('h1', 1)[0]);
    const headline = clip(own?.headline || h1 || page, 160);
    const lead = clip(own?.lead || txt(all('.sys-lead', 1)[0]) || document.querySelector('meta[name="description"]')?.content || '', 520);
    const chips = uniq(all('.page-head .sys-chip', 6).map(txt).filter(Boolean)).map(c => clip(c, 60));
    const figures = all('.sys-kpi', 10).map(k => { const l = txt(k.querySelector('.sys-kpi-label')), v = txt(k.querySelector('.sys-kpi-value')), sub = txt(k.querySelector('.sys-kpi-sub')); return l && v ? `${clip(l, 60)}: ${clip(v, 40)}${sub ? ` (${clip(sub, 90)})` : ''}` : ''; }).filter(Boolean);
    const notes = uniq(all('.sys-note', 3).map(txt).filter(Boolean)).map(t => clip(t, 220));
    const sections = uniq(all('.sys-card-title, .sys-h2', 12).map(txt).filter(Boolean)).map(t => clip(t, 70));
    const where = (() => { try { const base = new URL(ROOT).pathname, path = location.pathname; return (path.startsWith(base) ? path.slice(base.length) : '') + location.hash.split('?')[0]; } catch { return ''; } })();   // path from the site root, so the link names the same page from anywhere
    const lines = [`The visitor is looking at: ${page || headline}${own?.kicker ? ` (${own.kicker})` : ''}.`];
    if (headline) lines.push(`Headline on screen: ${headline}`);
    if (lead) lines.push(`Text under it: ${lead}`);
    if (chips.length) lines.push(`Status: ${chips.join(' · ')}`);
    if (figures.length) lines.push(`Figures on screen: ${figures.join('; ')}`);
    if (notes.length) lines.push(`Notes on screen: ${notes.join(' | ')}`);
    for (const l of own?.lines || []) lines.push(clip(l, 420));
    if (own?.source) lines.push(`Source line on screen: ${clip(own.source, 200)}`);
    if (sections.length && !own) lines.push(`Sections on the page: ${sections.join('; ')}`);
    let text = lines.map(l => (/[.!?…:;]$/.test(l) ? l : l + '.')).join('\n'); if (text.length > VIEW_CHARS) text = text.slice(0, VIEW_CHARS - 2).replace(/\s+\S*$/, '') + ' …';
    if (!headline && !lead && !figures.length) return null;
    return { title: clip(`This view: ${headline && headline !== page && page ? `${page} · ${headline}` : headline || page}`, 190), text, href: /^(?:[\w-]+\/)*[\w-]+\.html/.test(where) ? (where.split('#')[0].includes('/') ? './' : '') + where.slice(0, 300) : '', headline, lead, figures, notes };
  } catch (e) { console.debug('view context unavailable', e?.message || e); return null; }
}
/** The offline stand-in when nobody can interpret the view: what the view itself says, word for word. */
function viewSummary(v) {
  return { html: `<h4>On this view</h4><p><b>${esc(v.headline)}</b>${v.lead ? `<br>${esc(v.lead)}` : ''}</p>${v.figures?.length ? `<ul>${v.figures.slice(0, 6).map(f => `<li>${esc(f)}</li>`).join('')}</ul>` : ''}${v.notes?.length ? `<p>${esc(v.notes[0])}</p>` : ''}`, links: [], followups: [] };
}
/** Backend storage (feedback, threads) is live. */
const stored = () => !!(BE?.endpoint && BE.db);

/* ── House terminology (scripts/term_map.json), applied to every answer's visible text ── */
const TECH_BEFORE = /\b(ctv|tv|voice|ai|software|tech|technology|e-?commerce|ads?|advertising|media|streaming|reference|data|cloud|digital|booking|marketing|dispatch|crm|saas|servicetitan|online|self-serve|analytics|payments?|video|social|hosting|delivery|learning|training|review|telematics|fintech|ordering|procurement|punchout|scheduling|messaging|phone|telephony|contact-center|field-service|fsm|erp|web|mobile|app|api|developer|integration)[\s-]*$/i;
const capLike = (src, out) => /^[A-Z]/.test(src) ? out[0].toUpperCase() + out.slice(1) : out;
function terms(v) {
  const t = String(v ?? ''); if (!/playbook|platform/i.test(t)) return t;
  return t
    .replace(/\bvalue[- ]creation playbooks?\b/gi, m => capLike(m, 'growth plan'))
    .replace(/\bplaybooks\b/gi, m => capLike(m, 'plans')).replace(/\bplaybook\b/gi, m => capLike(m, 'plan'))
    .replace(/\bplatform (compan(?:y|ies))\b/gi, (m, c) => capLike(m, `portfolio ${c.toLowerCase()}`))
    .replace(/\bplatform (theses|thesis)\b/gi, (m, x) => capLike(m, `company ${x}`))
    .replace(/\bplatform (release|announcement)(s?)\b/gi, (m, x, pl) => capLike(m, `deal announcement${pl}`))
    .replace(/\bplatforms?\b/gi, (m, off, str) => TECH_BEFORE.test(str.slice(Math.max(0, off - 28), off)) ? m : capLike(m, /s$/i.test(m) ? 'companies' : 'company'));
}

/* ── Intents (portal persona): every figure comes from data/firm.json (reported, each fact with its source)
   or data/atl.json (the five tools' sample data, marked "sample"). Nothing here estimates. ── */
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** 2024-02-20 → Feb 20, 2024; 2024-02 → Feb 2024; anything else as written. */
const when = s => { const m = String(s ?? '').match(/^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?/); if (!m) return String(s ?? '—') || '—'; return m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : m[2] ? `${MON[m[2] - 1]} ${m[1]}` : m[1]; };
const US_STATES = { alabama: 'AL', alaska: 'AK', arizona: 'AZ', arkansas: 'AR', california: 'CA', colorado: 'CO', connecticut: 'CT', delaware: 'DE', 'district of columbia': 'DC', florida: 'FL', georgia: 'GA', hawaii: 'HI', idaho: 'ID', illinois: 'IL', indiana: 'IN', iowa: 'IA', kansas: 'KS', kentucky: 'KY', louisiana: 'LA', maine: 'ME', maryland: 'MD', massachusetts: 'MA', michigan: 'MI', minnesota: 'MN', mississippi: 'MS', missouri: 'MO', montana: 'MT', nebraska: 'NE', nevada: 'NV', 'new hampshire': 'NH', 'new jersey': 'NJ', 'new mexico': 'NM', 'new york': 'NY', 'north carolina': 'NC', 'north dakota': 'ND', ohio: 'OH', oklahoma: 'OK', oregon: 'OR', pennsylvania: 'PA', 'rhode island': 'RI', 'south carolina': 'SC', 'south dakota': 'SD', tennessee: 'TN', texas: 'TX', utah: 'UT', vermont: 'VT', virginia: 'VA', washington: 'WA', 'west virginia': 'WV', wisconsin: 'WI', wyoming: 'WY' };
const ST_NAME = Object.fromEntries(Object.entries(US_STATES).map(([k, v]) => [v, k.replace(/\b[a-z]/g, c => c.toUpperCase())]));
/** A US state named in full anywhere in the question, as its two-letter code. */
const stateAny = q => { const s = String(q); const full = Object.keys(US_STATES).sort((a, b) => b.length - a.length).find(k => new RegExp(`\\b${k}\\b`, 'i').test(s)); return full ? US_STATES[full] : null; };
const NE_ST = new Set();   // kept for the follow-up resolver; ATL has no regional intents
const SAMPLE = '<span class="ch-badge ch-est">sample</span>';
const NOT_ON_FILE = 'not on file';
/** The firm record (reported) and the tool data (sample). Both tolerate a missing file. */
const firmData = () => Data.research('firm');
const toolData = () => Data.research('atl');
const portcoOf = (f, co) => (f?.portcos || []).find(p => p.name === COS[co]) || null;
const srcLink = (u, label = 'Source') => u ? link(u, label) : '';
const usd = v => v == null ? NOT_ON_FILE : `<span class="ch-num">${Fmt.money(v)}</span>`;
/** Each tool: what one record is, how the list is ranked and the line shown for a record. */
const TOOL = {
  aa: { label: 'Repair-station targets', unit: 'fit', rank: r => -(r.fit || 0), line: r => [esc(r.name), `${esc(r.city)}, ${esc(r.state)}`, r.fit] },
  ar: { label: 'Carrier accounts', unit: 'est. revenue', rank: r => -(r.rev_m || 0), line: r => [esc(r.name), `${esc(r.tier)} · ${esc(r.state)}`, `$${Fmt.num(r.rev_m)}M est.`] },
  tr: { label: 'Federal opportunities', unit: 'fit', rank: r => (r.rec === 'Team' ? 0 : 1000) - (r.fit || 0), line: r => [esc(r.name), `${esc(r.agency)} · due ${esc(when(r.due))}`, r.fit] },
  sk: { label: 'Airport fueling territory', unit: 'score', rank: r => -(r.score || 0), line: r => [esc(r.name), `${esc(r.code)} · ${esc(r.state)}`, r.score] },
  sl: { label: 'Airline placements', unit: 'score', rank: r => -(r.score || 0), line: r => [esc(r.name), `${esc(r.country)} · ${esc(r.status)}`, r.score] },
};
const toolHash = co => `#/${co}/tool`;
const coHash = co => `#/${co}/overview`;
const STATUS = { current: 'Current', 'partially exited': 'Partially exited', exited: 'Realized' };
const fundUsd = v => `<span class="ch-num">${v >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : `$${(v / 1e6).toFixed(1).replace(/\.0$/, '')}M`}</span>`;
const FUND_KIND = { 'sold to date': ' sold to date (Form D)', sold: ' sold (Form D)', 'final close': ' at final close' };

async function portfolio() {
  const f = await firmData(); if (!f?.portcos) return { html: `<p>The firm record is ${NOT_ON_FILE}.</p>` };
  const own = Object.fromEntries(Object.entries(COS).map(([k, v]) => [v, k]));
  const rows = f.portcos.map(p => [own[p.name] ? `<a href="${esc(APP + coHash(own[p.name]))}">${esc(p.name)}</a>` : esc(p.name), esc(p.what || ''), esc(STATUS[p.status] || p.status || '—'), esc(p.invested ? when(p.invested) : NOT_ON_FILE)]);
  const cur = f.portcos.filter(p => p.status === 'current').length;
  return { html: `<h4>ATL Partners portfolio</h4><p><b>${f.portcos.length}</b> companies on the firm's site, <b>${cur}</b> current. As of ${esc(when(f.as_of))}.</p>${tbl(['Company', 'What it does', 'Status', 'Since'], rows)}`,
    links: [srcLink((f.firm?.sources || [])[0], 'ATL Partners portfolio page'), app('#/home/overview', 'Home')].filter(Boolean), followups: ['Tell me about Aero Accessories', 'What are the latest deals?', 'How big is the firm?'] };
}
async function profile(q) {
  const co = coOf(q); if (!co) return portfolio();
  const [f, t] = await Promise.all([firmData(), toolData()]); const p = portcoOf(f, co);
  const facts = p ? `<ul><li><b>What it does:</b> ${esc(p.what || NOT_ON_FILE)}</li><li><b>Status:</b> ${esc(STATUS[p.status] || p.status || NOT_ON_FILE)}</li><li><b>With ATL since:</b> ${esc(p.invested ? when(p.invested) : NOT_ON_FILE)}</li><li><b>Fund:</b> ${esc(p.fund || NOT_ON_FILE)}</li>${p.co_investors?.length ? `<li><b>Co-investors:</b> ${esc(p.co_investors.join(', '))}</li>` : ''}${p.note ? `<li><b>Note:</b> ${esc(p.note)}</li>` : ''}<li><b>Headquarters:</b> ${esc(p.hq || NOT_ON_FILE)}</li><li><b>Add-ons:</b> ${p.add_ons?.length ? p.add_ons.map(a => `${esc(a.name)} (${esc(when(a.date))})`).join('; ') : 'none on file'}</li></ul>` : `<p>The firm record for ${esc(COS[co])} is ${NOT_ON_FILE}.</p>`;
  const rows = (t?.[co] || []).slice().sort((a, b) => TOOL[co].rank(a) - TOOL[co].rank(b)).slice(0, 3);
  const top = rows.length ? `<h4>${esc(TOOL[co].label)} ${SAMPLE}</h4>${tbl(['Name', 'Detail', TOOL[co].unit], rows.map(TOOL[co].line))}<p class="ch-muted">Sample data from the company's tool, built Apr 2026.</p>` : '';
  return { html: `<h4>${esc(COS_S[co])}</h4>${facts}${top}`, links: [srcLink(p?.source, 'Firm announcement'), app(coHash(co), `${COS_S[co]} overview`), app(toolHash(co), TOOL[co].label)].filter(Boolean), followups: [`Top ${TOOL[co].label.toLowerCase()} for ${COS_S[co]}`, 'What are the latest deals?'] };
}
async function firmSize() {
  const f = await firmData(); if (!f) return { html: `<p>The firm record is ${NOT_ON_FILE}.</p>` };
  const a = f.aum || {};
  const funds = (f.funds || []).map(x => [esc(x.name), esc(String(x.vintage ?? '—')), x.size_usd ? fundUsd(x.size_usd) + (FUND_KIND[x.size_kind] || '') : NOT_ON_FILE, esc([x.status, x.note].filter(Boolean).join('. '))]);
  return { html: `<h4>ATL Partners at a glance</h4><p>Regulatory assets under management: <b>${usd(a.value_usd)}</b>, as of ${esc(when(a.as_of))} (Form ADV).</p>${funds.length ? tbl(['Fund', 'Vintage', 'Size', 'Status'], funds) : ''}<p>${esc(f.firm?.focus || '')}. Headquarters: ${esc(f.firm?.hq || NOT_ON_FILE)}.</p>`,
    links: [srcLink(a.source, 'Form ADV'), srcLink((f.funds || []).find(x => x.source)?.source, 'Fund announcement')].filter(Boolean), followups: ['Which companies does ATL own?', 'What are the latest deals?'] };
}
async function deals(q) {
  const f = await firmData(); if (!f?.deals) return { html: `<p>The deal record is ${NOT_ON_FILE}.</p>` };
  const co = coOf(q); const list = f.deals.filter(d => !co || d.company === COS[co]).slice().sort((a, b) => String(b.date).localeCompare(String(a.date))).slice(0, 8);
  if (!list.length) return { html: `<p>No deals for ${esc(COS_S[co])} are on file.</p>`, links: [app(coHash(co), `${COS_S[co]} overview`)] };
  const rows = list.map(d => [esc(when(d.date)), esc(d.type || ''), esc(d.company || ''), esc(d.counterparty || '—'), d.value_usd ? usd(d.value_usd) + (d.value_note ? ` ${esc(d.value_note)}` : '') : 'not disclosed']);
  return { html: `<h4>${co ? `${esc(COS_S[co])} deals` : 'Latest ATL Partners deals'}</h4>${tbl(['Date', 'Type', 'Company', 'Counterparty', 'Value'], rows)}<p class="ch-muted">${f.deals.length} deals on file, from the firm's announcements.</p>`,
    links: [srcLink(list[0].source, 'Latest announcement'), app('#/deal/overview', 'Deals')].filter(Boolean), followups: co ? [`Tell me about ${COS_S[co]}`] : ['Which companies does ATL own?', 'How big is the firm?'] };
}
async function targets(q) {
  const co = coOf(q); if (!co) return null;
  const t = await toolData(); const rows = (t?.[co] || []).slice().sort((a, b) => TOOL[co].rank(a) - TOOL[co].rank(b));
  if (!rows.length) return { html: `<p>${esc(TOOL[co].label)} for ${esc(COS_S[co])}: ${NOT_ON_FILE}.</p>` };
  const k = Math.min(10, Number((String(q).match(/\btop (\d{1,2})\b/i) || [])[1]) || 5);
  return { html: `<h4>Top ${k} ${esc(TOOL[co].label.toLowerCase())} ${SAMPLE}</h4>${tbl(['Name', 'Detail', TOOL[co].unit], rows.slice(0, k).map(TOOL[co].line))}<p class="ch-muted">${rows.length} records in ${esc(COS_S[co])}'s tool. Sample data, built Apr 2026.</p>`,
    links: [app(toolHash(co), `Open ${TOOL[co].label}`)], followups: [`Tell me about ${COS_S[co]}`] };
}
const NAV = [[/home|overview|dashboard/i, '#/home/overview', 'Home'], [/agent/i, '#/home/agent', 'Agent'], [/deal|m&a|add-?on/i, '#/deal/overview', 'Deals'], [/globe|map/i, '#/globe/view', 'Globe']];
function navigate(q) {
  const co = coOf(q); if (co) { const tool = /tool|target|account|list/i.test(q); const h = tool ? toolHash(co) : coHash(co); const l = tool ? TOOL[co].label : `${COS_S[co]} overview`; return { html: `<p>Opening <b>${esc(l)}</b>.</p>`, links: [app(h, l)], go: APP + h }; }
  const hit = NAV.find(([rx]) => rx.test(q)); if (!hit) return null; return { html: `<p>Opening <b>${esc(hit[2])}</b>.</p>`, links: [app(hit[1], hit[2])], go: APP + hit[1] };
}
const CO_NAME_RX = 'aero accessories|arrive(?: logistics)?|trident(?: solutions)?|skymark(?: \\+ rampmaster)?|rampmaster|sky leasing';
const PROFILE_RX = new RegExp(`^(?:what (?:does|do|is) (?:${CO_NAME_RX})(?: actually| really)?(?: do)?|who (?:is|are) (?:${CO_NAME_RX})|tell me (?:more )?about (?:${CO_NAME_RX})|(?:give me |show me )?(?:a |an )?(?:profile|overview|summary) (?:of|for) (?:${CO_NAME_RX}))`, 'i');
const PORTFOLIO_RX = /\b(?:portfolio|which compan(?:y|ies)|what compan(?:y|ies)|how many compan(?:y|ies))\b.*\b(?:atl|own|hold|firm|portfolio)\b|^\s*(?:the |atl'?s )?portfolio\s*[?.!]*$|\bwho (?:is|are) atl(?: partners)?\b|\bwhat (?:is|does) atl(?: partners)?(?: do| own)?\s*[?.!]*$/i;
/* Typed commands with no model call (assets/globe-intents.js); both are off for ATL until the globe worker adds tours (GI.ENABLED). */
const GLOBE_MAP_JS = './mapcmd.js?v=20261209j';
const framed = () => { try { return window.parent && window.parent !== window; } catch { return true; } };
/** Send one map command: the shell's bus when this page is the shell, postMessage to the shell when the agent sits in its frame. */
async function sendMap(widget, detail) {
  if (widget.mode === 'floating') { try { await import(GLOBE_MAP_JS); } catch (e) { console.debug('map bus unavailable', e?.message || e); } window.dispatchEvent(new CustomEvent('atl:map', { detail })); }
  if (framed()) { try { window.parent.postMessage({ type: 'atl:map', cmd: detail }, location.origin); } catch { /* no shell around */ } }
}
const roleCo = () => { try { return Session.co() || null; } catch { return null; } };
async function globeBest3(widget, g) {
  const tours = (await Data.research('globe_tours'))?.tours || [];
  await sendMap(widget, { tour: g.tour });
  const hash = '#/globe/view?tour=' + g.tour;
  return { local: true, html: `<p>${esc(GI.bestReply(g, tours))}</p>`, links: [app(hash, 'Open the globe')], followups: [], ...(widget.mode === 'inline' && !widget.opts?.hostedOnly ? { go: APP + hash } : {}) };
}
async function siteAddress(widget, g) {
  const text = g.addr.text, site = window.ATLSite;
  let found = false;
  if (site && typeof site.lookup === 'function') { try { const r = site.lookup(text); found = true; if (r && typeof r.catch === 'function') r.catch(e => console.debug('address lookup failed', e?.message || e)); } catch (e) { console.debug('address lookup failed', e?.message || e); } }
  const hash = GI.addressHash(text);
  if (!found && widget.mode === 'floating') setTimeout(() => { location.hash = hash; }, 300);
  return { local: true, html: `<p>${esc(GI.addressReply(g.addr, found))}</p>`, links: found ? [] : [app(hash, 'Open the address lookup')], followups: [], ...(!found && widget.mode === 'inline' && !widget.opts?.hostedOnly ? { go: APP + hash } : {}) };
}
const PORTAL_INTENTS = [
  { id: 'profile', rx: [PROFILE_RX], run: profile },
  { id: 'firm', rx: [/\b(?:aum|assets under management|how big is (?:atl|the firm)|funds?\b(?! (?:the|a) )|fund (?:i|ii|iii|size)|vintage)\b/i], run: firmSize },
  { id: 'deals', rx: [/\b(?:deals?|exits?|exited|sold|add-?ons?|acquisitions?|acquired|transactions?|invested in)\b/i, /\b(?:what(?:'s| is| has)? (?:new|happened)|(?:did|has) (?:atl|the firm)(?: done| do)?\b.*\b(?:recent(?:ly)?|lately|last)|(?:most )?recent(?:ly)?\s*\??$)/i], run: deals },
  { id: 'targets', rx: [{ test: s => !!coOf(s) && /\b(?:targets?|accounts?|carriers?|opportunit(?:y|ies)|stations?|airports?|airlines?|lessees?|pipeline|top \d*|best|rank(?:ed|ing)?)\b/i.test(s) }], run: targets },
  { id: 'portfolio', rx: [PORTFOLIO_RX], run: portfolio },
  { id: 'profile', rx: [{ test: s => !!coOf(s) && String(s).split(/\s+/).length <= 4 }], run: profile },
  { id: 'nav', rx: [/^(open|show|go to|take me to|navigate)\b/i], run: navigate },
];

/* ── Retrieval index (fallback) ───────────────────────────────────────────── */
const STATIC_DOCS = [
  { t: 'Home', s: 'the firm at a glance: portfolio companies, assets under management, funds, latest deals', h: '#/home/overview' },
  { t: 'Agent', s: 'role-based agent: prepared answers, approvals and connected apps for each role', h: '#/home/agent' },
  { t: 'Aero Accessories', s: 'independent repair stations, Part 145 targets, add-ons, fit score', h: '#/aa/overview' },
  { t: 'Arrive Logistics', s: 'carrier accounts, fleet size, estimated fleet revenue, tiers', h: '#/ar/overview' },
  { t: 'Trident Solutions', s: 'federal opportunities, agencies, contract vehicles, due dates, bid or no-go', h: '#/tr/overview' },
  { t: 'SkyMark + Rampmaster', s: 'airport fueling territory, airports scored for fuel demand and ground equipment', h: '#/sk/overview' },
  { t: 'SKY Leasing', s: 'airlines scored for aircraft placement, lessees, credit watch', h: '#/sl/overview' },
];
let _index = null;
async function buildIndex(persona) {
  if (_index) return _index;
  const docs = STATIC_DOCS.map(d => ({ ...d, href: APP + d.h }));
  const f = await Data.research('firm');
  const own = Object.fromEntries(Object.entries(COS).map(([k, v]) => [v, k]));
  for (const p of f?.portcos || []) docs.push({ t: p.name, s: [p.what, p.hq, p.status, ...(p.add_ons || []).map(a => a.name)].filter(Boolean).join(' · '), href: own[p.name] ? APP + `#/${own[p.name]}/overview` : p.source || null });
  for (const d of f?.deals || []) docs.push({ t: `${d.company} · ${d.type}`, s: `${d.date} ${d.counterparty || ''}`, href: d.source || null });
  for (const x of (persona.faq || [])) docs.push({ t: x.q, s: x.a.replace(/<[^>]+>/g, ''), href: x.href || null, faq: true, html: x.a });
  _index = docs; return docs;
}
const tok = s => String(s || '').toLowerCase().replace(/[^a-z0-9$% ]+/g, ' ').split(/\s+/).filter(w => w.length > 2 && !STOP.has(w));
const STOP = new Set(['the', 'and', 'for', 'with', 'what', 'how', 'show', 'me', 'does', 'this', 'that', 'are', 'can', 'you', 'your', 'about', 'tell', 'which', 'who', 'where', 'when', 'from', 'into', 'our', 'their', 'have', 'has']);
async function retrieve(q, persona, k = 3) {
  const docs = await buildIndex(persona); const qt = tok(q); if (!qt.length) return [];
  const co = coOf(q); const own = co ? new RegExp(`${NAMES[co]}|${COS[co].replace(/[()]/g, '')}|#/${co}/`, 'i') : null; const other = co ? new RegExp(Object.keys(COS).filter(k => k !== co).map(k => `#/${k}/|${NAMES[k]}`).join('|'), 'i') : null;
  return docs.map(d => { const dt = tok(d.t + ' ' + d.s); const set = new Set(dt); let score = 0; for (const w of qt) { if (set.has(w)) score += 2; else if (dt.some(x => x.startsWith(w) || w.startsWith(x))) score += 0.6; } if (d.faq) score *= 1.3; if (own && score > 0) { const head = `${d.t} ${d.href || ''}`; if (own.test(head)) score *= 1.6; else if (other.test(head)) score *= 0.5; } return { d, score }; }).filter(x => x.score > 0).sort((a, b) => b.score - a.score).slice(0, k).map(x => x.d);
}

/* ── Claude (bring your own key) ──────────────────────────────────────────── */
const LLM = {
  key: () => { try { return localStorage.getItem(KEY_LS) || ''; } catch { return ''; } },
  model: () => { try { return localStorage.getItem(MODEL_LS) || MODEL_DEFAULT; } catch { return MODEL_DEFAULT; } },
  always: () => { try { return localStorage.getItem(MODE_LS) === 'always'; } catch { return false; } },
  _sdk: null,
  async client() { if (!LLM._sdk) LLM._sdk = (await import('https://cdn.jsdelivr.net/npm/@anthropic-ai/sdk/+esm')).default; return new LLM._sdk({ apiKey: LLM.key(), dangerouslyAllowBrowser: true }); },
  async *stream(system, history, question) {
    const client = await LLM.client(); const messages = [...history.slice(-8), { role: 'user', content: question }];
    const base = { model: LLM.model(), max_tokens: 2000, system, messages };
    let stream;
    try { stream = client.beta.messages.stream({ ...base, betas: ['server-side-fallback-2026-07-01'], fallbacks: 'default' }); }   // policy-decline fallback, per Anthropic guidance
    catch { stream = client.messages.stream(base); }
    try {
      for await (const ev of stream) if (ev.type === 'content_block_delta' && ev.delta?.type === 'text_delta') yield ev.delta.text;
    } catch (e) {
      if (/fallback|beta|invalid/i.test(String(e?.message || ''))) { const s2 = client.messages.stream(base); for await (const ev of s2) if (ev.type === 'content_block_delta' && ev.delta?.type === 'text_delta') yield ev.delta.text; }
      else throw e;
    }
  },
};
/** Minimal markdown → HTML for streamed Claude text; `refOf(n)` maps an inline [n] to a source index (or null to drop it). */
const mdLite = (s, refOf) => mdBase(s).replace(/ ?\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g, (m, list) => { if (!refOf) return m; const out = list.split(/\s*,\s*/).map(Number).map(refOf).filter(k => k != null); return out.length ? uniq(out).map(k => `<span class="ch-ref" data-src="${k}">${k + 1}</span>`).join('') : ''; });
/** [text](https://…) links in answers: links into this site open in place, others in a new tab (http and https only). */
const mdLink = s => s.replace(/\[([^\]\n]{1,200})\]\((https?:\/\/[^\s()<>"]+)\)/g, (m, t, u) => { const p = ownPath(u), own = p !== null; const href = own ? ROOT + p : u; return `<a href="${href}"${own ? '' : ' target="_blank" rel="noopener"'}>${t}</a>`; });
const mdBase = s => mdTables(mdLink(esc(s)).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/^#{2,4} (.+)$/gm, '<h4>$1</h4>').replace(/^\s*[-•*] (.+)$/gm, '<li>$1</li>').replace(/(<li>.*<\/li>\n?)+/g, m => `<ul>${m.replace(/\n/g, '')}</ul>\n\n`).replace(/(<\/h4>)\n*/g, '$1\n\n'))
  .split(/\n{2,}/).map(b => b.trim()).filter(Boolean).map(b => /^<(h4|ul|table)>[\s\S]*<\/(h4|ul|table)>$/.test(b) ? b : `<p>${b.replace(/\n/g, '<br>')}</p>`).join('');
/** GFM pipe tables (a header row, a |---| row, then body rows) become <table>; columns of numbers get class "n" (right-aligned). */
const TBL_ROW = /^\s*\|/, TBL_SEP = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const TBL_NUM = /^\(?[-+−–]?[$€£]?\d[\d,.]*\s?(%|[kKMB]|bn|pts?|x)?\)?(\s*est\.?)?$/, TBL_NIL = /^(—|–|-|n\/a)?$/i;
const tblCells = l => { let t = l.trim(); if (t.startsWith('|')) t = t.slice(1); if (t.endsWith('|') && !t.endsWith('\\|')) t = t.slice(0, -1); return t.split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|')); };
function mdTables(s) {
  if (!s.includes('|')) return s;
  const L = s.split('\n'), out = [];
  for (let i = 0; i < L.length; i++) {
    const head = TBL_ROW.test(L[i]) && i + 1 < L.length && TBL_SEP.test(L[i + 1]) ? tblCells(L[i]) : null;
    if (!head || head.length < 2) { out.push(L[i]); continue; }
    const rows = []; let j = i + 2;
    for (; j < L.length && TBL_ROW.test(L[j]); j++) rows.push(tblCells(L[j]));
    const txt = c => String(c || '').replace(/<[^>]+>/g, '').trim();
    const num = head.map((_, c) => { const v = rows.map(r => txt(r[c])).filter(x => !TBL_NIL.test(x)); return v.length > 0 && v.every(x => TBL_NUM.test(x)); });
    const cell = (tag, v, c) => `<${tag}${num[c] ? ' class="n"' : ''}>${v ?? ''}</${tag}>`;
    out.push('', `<table><thead><tr>${head.map((h, c) => cell('th', h, c)).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${head.map((_, c) => cell('td', r[c], c)).join('')}</tr>`).join('')}</tbody></table>`, '');
    i = j - 1;
  }
  return out.join('\n');
}

/* ── Personas ─────────────────────────────────────────────────────────────── */
export const PERSONAS = {
  portal: { name: 'ATL Partners OS', short: '', initials: 'ATL', logo: true, greeting: 'Ask about the five companies, the funds or a deal.', placeholder: 'Ask anything, e.g. "Tell me about Aero Accessories"', color: '#2b5ea7',
    suggestions: ['Which companies does ATL own?', 'How big is the firm?', 'What are the latest deals?', 'Tell me about Aero Accessories', 'Top carrier accounts for Arrive', 'Which federal opportunities should Trident pursue?'],
    intents: PORTAL_INTENTS, faq: [] },
};
/** ATL has no customer-facing site assistants; a page may still pass its own faq/suggestions/intents via mount options. */
const SITE_BASE = {};
async function siteIntents() { return []; }

/* ── Sources: every dataset an answer reads becomes a numbered, humanized citation ── */
const RESEARCH_FILES = 0, DEED_FILES = 0;   // ATL's datasets all come from data/manifest.json
let DATASETS = 2;   // refined from the manifest below
const WIDGETS = new Set();
fetch(ROOT + 'data/manifest.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(m => {
  const core = Array.isArray(m?.datasets) ? m.datasets.length : 0; if (!core) return;
  const old = DATASETS; DATASETS = core + RESEARCH_FILES + DEED_FILES; if (old !== DATASETS) WIDGETS.forEach(w => w.syncCount(old));
}).catch(() => { /* keep the default count */ });
const AS_OF_DEFAULT = '2026-12-08';
const FRESH = new Set();
/** key → [readable name, one-line description, where to open it (portal hash, site path or URL)] */
const SRC = {
  firm: ['ATL firm facts', 'Portfolio, funds, add-ons and deals from the firm\'s announcements and Form ADV', '#/home/overview'],
  atl: ['ATL tool data (sample)', 'The five tools\' illustrative data, built Apr 2026', '#/home/overview'],
  manifest: ['Data manifest', 'What the site reads, with each dataset\'s date', '#/home/overview'],
};
const ASOF = new Map([['atl', '2026-04']]);
const srcHref = h => !h ? null : /^https?:/.test(h) ? h : h[0] === '#' ? APP + h : ROOT + h;
const PREFIX = { aa: 'Aero Accessories', ar: 'Arrive', tr: 'Trident', sk: 'SkyMark', sl: 'SKY Leasing', atl: 'ATL', ma: 'M&A', pe: 'PE' };
const UPPER = new Set(['ai', 'os', 'pa', 'nj', 'ct', 'ri', 'ne', 'nyc', 'dc', 'nws', 'hvac', 'ev', 'kpi', 'rfp', 'rfps', 'lsa', 'ctv', 'sms', 'seo', 'crm', 'cpa', 'cpm', 'roi', 'api', 'iaq', 'ppc']);
const SPECIAL = { pmax: 'PMax', ebitda: 'EBITDA', usd: 'USD' };
const srcKey = k => String(k || '').replace(/^\.\//, '').replace(/^sales\//, '').replace(/\.json$/, '');
function srcLabel(key) { key = srcKey(key); if (SRC[key]) return SRC[key][0]; const w = key.split('_').filter(Boolean).map((b, i) => i === 0 && PREFIX[b] ? PREFIX[b] : UPPER.has(b) ? b.toUpperCase() : SPECIAL[b] || b).join(' '); return w.charAt(0).toUpperCase() + w.slice(1); }
function srcOf(key) { key = srcKey(key); const r = SRC[key] || []; const live = key.startsWith('live:'); return { key, label: srcLabel(key), desc: r[1] || '', href: srcHref(r[2]), kind: live ? 'live' : 'dataset', asOf: live ? 'live' : ASOF.get(key) || (FRESH.has(key) ? '2026-10-06' : AS_OF_DEFAULT), at: Date.now() }; }
const KIND_TEXT = { live: 'Live feed', page: 'Page', insight: 'Dataset insight', firm: 'ATL website', press: 'Press release', filing: 'SEC filing', news: 'News', company: 'Company website', web: 'Public source', model: 'Acquisition model', records: 'Public records', sandbox: 'Sandbox app', rules: 'Rule of thumb' };
const DATED = new Set(['firm', 'press', 'filing', 'news', 'company', 'web', 'records']);
const asOfText = s => s.kind === 'live' ? `Live · fetched ${new Date(s.at || Date.now()).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}` : s.kind === 'page' ? 'Portal view' : s.kind === 'model' ? 'Run for this answer' : s.kind === 'sandbox' ? 'Sandbox data' : s.kind === 'rules' ? 'Not a record' : DATED.has(s.kind) ? (s.asOf ? `Dated ${Fmt.date(s.asOf)}` : 'Public page') : `As of ${Fmt.date(s.asOf || AS_OF_DEFAULT)}`;
const kindText = s => KIND_TEXT[s.kind] || 'Dataset';
/* A source from the hosted knowledge base, in the shape the source list and popovers use. */
const HOSTED_FIRST = new Set();   // intents the hosted assistant answers better (it has the deal-model and home-records tools); the intent stays the offline answer
const LIVE_ONLY = new Set();   // answered from live records only: never from a prepared answer or the closest dataset
const SRV_KIND = { page: 'page', 'portal-view': 'page', 'site-page': 'page', answer: 'page', research: 'dataset', model: 'model', firm: 'firm', 'firm-team': 'firm', 'firm-investment': 'firm', 'press-release': 'press', filing: 'filing', company: 'company', article: 'news', headline: 'news', reference: 'web', web: 'web', data: 'records', sandbox: 'sandbox', rules: 'rules' };
function srvSource(s) {
  const url = String(s?.url || ''), p = ownPath(url) ?? (/^(?:\.\/)?(?:[\w-]+\/)*[\w-]+\.html/.test(url) ? url.replace(/^\.\//, '') : null), href = p !== null ? ROOT + p : url;   // a page of this site, named from the site root, opens from any page depth
  const kind = SRV_KIND[s?.kind] || 'web';
  let desc = kind === 'page' || kind === 'dataset' ? '' : String(s?.publisher || '');
  // A document with no title of its own arrives titled with its address: show who published it instead of a raw URL.
  let title = String(s?.title || 'Source').trim();
  if (/^https?:\/\//i.test(title)) { const pub = String(s?.publisher || '').trim(); let host = ''; try { host = new URL(title).hostname.replace(/^www\./, ''); } catch { /* not a URL after all */ } title = `${pub && !/^https?:/i.test(pub) ? pub : host || 'Public source'}${/\.pdf(?:[?#]|$)/i.test(title) ? ' (PDF)' : ''}`; desc = ''; }
  return { key: null, label: terms(title), desc, href: href || null, kind, asOf: s?.date ? String(s.date).slice(0, 10) : null, at: Date.now() };
}

/** Record which datasets and live feeds an answer actually reads (wraps Data.load / Live once, transparently). */
let TRACK = null;
(function instrument() {
  if (Data.__chTracked) return; Data.__chTracked = true;
  const load = Data.load;
  Data.load = function (name) { const p = load.apply(this, arguments); try { TRACK?.dataset(String(name), p); } catch { /* tracking is best-effort */ } return p; };
  for (const [k, id] of [['nwsAlerts', 'live:nws'], ['forecast', 'live:forecast']]) { const f = Live[k]; if (typeof f === 'function') Live[k] = function () { try { TRACK?.live(id); } catch { /* best-effort */ } return f.apply(this, arguments); }; }
})();
class Tracker {
  constructor(onStep) { this.map = new Map(); this.onStep = onStep; }
  dataset(name, p) {
    const key = srcKey(name); if (key === 'manifest' || this.map.has(key)) return;
    this.map.set(key, srcOf(key)); this.onStep(`Reading ${srcLabel(key)}`);
    Promise.resolve(p).then(j => { const m = j && !Array.isArray(j) ? j.meta : null; const g = m && (m.as_of || m.generated); if (g) { const d = String(g).slice(0, 10); ASOF.set(key, d); const s = this.map.get(key); if (s) s.asOf = d; } }).catch(() => this.map.delete(key));
  }
  live(id) { if (this.map.has(id)) return; this.map.set(id, srcOf(id)); this.onStep(id === 'live:nws' ? 'Checking live National Weather Service alerts' : 'Pulling the seven-day forecast'); }
  list() { return [...this.map.values()]; }
}
const ID_RX = /(?<![\w/.#=@-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?:\.json)?(?![\w/-])/g;
/** Wrap tables, turn raw dataset identifiers into readable names and add inline [n] references. Mutates `sources`. */
function polishAnswer(root, sources) {
  // estimate badges read lowercase "est.", apart from the uppercase status badges (any source: intents, deep dives, page intents)
  root.querySelectorAll('.ch-badge, .sys-est').forEach(b => { if (/^\s*est\.?\s*$/i.test(b.textContent)) { b.classList.add('ch-est'); b.textContent = 'est.'; } });
  root.querySelectorAll('table').forEach(t => {
    if (!t.parentElement?.classList.contains('ch-tbl')) { const w = document.createElement('div'); w.className = 'ch-tbl'; t.replaceWith(w); w.appendChild(t); }
    const cols = t.querySelectorAll('thead th').length; if (cols >= 4 && !t.style.minWidth) t.style.minWidth = `${Math.min(720, cols * 112)}px`;
    const rows = [...t.querySelectorAll('tbody tr')]; if (rows.length) t.querySelectorAll('thead th').forEach((th, c) => { if (rows.every(r => r.children[c]?.classList.contains('n'))) th.classList.add('n'); });
  });
  const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);   // house terminology on every visible string
  for (let t = tw.nextNode(); t; t = tw.nextNode()) { if (/playbook|platform/i.test(t.nodeValue)) t.nodeValue = terms(t.nodeValue); if (/\bzips\b/.test(t.nodeValue)) t.nodeValue = t.nodeValue.replace(/\bzips\b/g, 'ZIP codes'); if (/[.…]\./.test(t.nodeValue)) t.nodeValue = t.nodeValue.replace(/(?<!\.)\.\.(?!\.)/g, '.').replace(/…\./g, '…'); if (/\b(?:19|20)\d\d-[01]\d-[0-3]\d\b/.test(t.nodeValue) && !t.parentElement?.closest('a, code')) t.nodeValue = t.nodeValue.replace(/(?<![\w/.-])((?:19|20)\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![\w/-])/g, (m, y, mo, d) => `${MON[+mo - 1]} ${+d}, ${y}`); if (/\d\/\d{1,2}\/(?:19|20)\d\d/.test(t.nodeValue)) t.nodeValue = t.nodeValue.replace(/(?<![\w/.-])(1[0-2]|0?[1-9])\/(3[01]|[12]\d|0?[1-9])\/((?:19|20)\d\d)(?![\w/-])/g, (m, mo, d, y) => `${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+mo - 1]} ${+d}, ${y}`); }
  const idx = new Map(sources.map((s, i) => [s.key, i]));
  root.querySelectorAll('[data-cite]').forEach(el => { const key = srcKey(el.dataset.cite); el.removeAttribute('data-cite'); if (!SRC[key]) return; let i = idx.get(key); if (i == null) { sources.push(srcOf(key)); i = sources.length - 1; idx.set(key, i); } el.after(refEl(i, sources[i])); });
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); const nodes = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) if (/[a-z0-9]_[a-z0-9]/.test(n.nodeValue)) nodes.push(n);
  for (const n of nodes) {
    const v = n.nodeValue; const hits = [...v.matchAll(ID_RX)]; if (!hits.length) continue;
    const frag = document.createDocumentFragment(); let last = 0;
    for (const m of hits) {
      frag.append(v.slice(last, m.index)); const key = m[1]; frag.append(srcLabel(key));
      if (SRC[key]) { let i = idx.get(key); if (i == null) { sources.push(srcOf(key)); i = sources.length - 1; idx.set(key, i); } frag.append(refEl(i, sources[i])); }
      last = m.index + m[0].length;
    }
    frag.append(v.slice(last)); n.replaceWith(frag);
  }
}
function refEl(i, s) { const a = document.createElement(s.href ? 'a' : 'span'); a.className = 'ch-ref'; a.dataset.src = i; if (s.href) a.href = s.href; a.setAttribute('aria-label', `Source ${i + 1}: ${s.label}`); a.textContent = i + 1; return a; }
const linksOf = html => { const d = document.createElement('div'); d.innerHTML = (html || []).join(''); return [...d.querySelectorAll('a[href]')].map(a => ({ href: a.href, label: a.textContent.replace(/\s*→\s*$/, '').trim() })); };

/* ── Conversation memory: resolve short follow-ups against the last grounded answer ── */
const NAMES = { ...COS_S };
const ST_FULL = { pennsylvania: 'PA', 'new jersey': 'NJ', connecticut: 'CT', massachusetts: 'MA', maryland: 'MD', delaware: 'DE', 'rhode island': 'RI', 'new hampshire': 'NH', vermont: 'VT', 'new york': 'NY' };
const stateOf = q => { const m = String(q).match(/\b(PA|NJ|MD|DE|NY|CT|MA|RI|NH|VT)\b/) || String(q).match(/\b(pennsylvania|new jersey|connecticut|massachusetts|maryland|delaware|rhode island|new hampshire|vermont|new york)\b/i); return m ? (ST_FULL[m[1].toLowerCase()] || m[1].toUpperCase()) : null; };
const FOLLOW_RX = /^(and|but|also|ok(ay)?|so|now|then|what about|how about|same (for|in)|which of|of (those|these)|for|in|only|just)\b|\b(those|these|them|that list|the same|instead)\b/i;
const CO_DEFAULT = {};
function resolveFollowUp(q, ctx) {
  if (!ctx?.q) return null;
  const s = q.trim(); const words = s.split(/\s+/).length; if (words > 14) return null;
  const co = coOf(s), st = stateOf(s) || (ctx.intent === 'national' ? stateAny(s) : null);
  if (!(FOLLOW_RX.test(s) || ((co || st) && words <= 4))) return null;
  const tco = co || ctx.co; if (!tco) return null; const N = NAMES[tco] || COS[tco];
  const T = {
    profile: () => `Tell me about ${N}`,
    targets: () => `Top ${TOOL[tco]?.label.toLowerCase() || 'records'} for ${N}`,
    deals: () => `What deals has ${N} done?`,
  };
  let rq = T[ctx.intent]?.();
  if (!rq) {
    rq = ctx.q.replace(/[?.!\s]+$/, '');
    if (co && co !== ctx.co) { const old = [COS[ctx.co], NAMES[ctx.co]].filter(Boolean).find(x => rq.includes(x)); rq = old ? rq.replace(old, N) : `${rq} for ${N}`; }
    if (st && !rq.includes(st)) rq = `${rq} in ${st}`;
    rq += '?';
  }
  return rq.toLowerCase() === s.toLowerCase() ? null : { q: rq, from: ctx.q };
}

/* ── Presentation helpers ─────────────────────────────────────────────────── */
const MODEL_NAMES = { 'claude-opus-5-5': 'Claude Opus 5.5', 'claude-sonnet-5-5': 'Claude Sonnet 5.5', 'claude-haiku-4-5': 'Claude Haiku 4.5' };
const modelName = id => MODEL_NAMES[id] || String(id || '').replace(/^claude-/, 'Claude ').replace(/-(\d+)-(\d+)$/, ' $1.$2').replace(/\b[a-z]/g, c => c.toUpperCase());
/* Engine labels are plain words for visitors; the detail (model, dataset count, date) lives in the tooltip. */
const GROUNDED = () => 'From the portfolio data';
const CLAUDE = 'Deep research', PREPARED = 'Prepared answer';   // the research assistant's label: ATL Partners OS's own, no vendor name
const hostedLabel = () => CLAUDE;
const keyLabel = () => CLAUDE;
const groundedTip = () => `Answered directly from ${DATASETS} portfolio datasets`;
const claudeTip = () => 'Researched across the ATL Partners OS library, with the sources it read and the models it ran';
/** Label, tooltip and style for an answer's engine chip; also reads labels saved by older versions. */
function engineInfo(e, tip) {
  const t = String(e || '');
  if (/^(deep dive|prepared)/i.test(t)) return { label: PREPARED, tip: tip || 'Prepared in advance from the portfolio data', llm: true };
  if (/hosted|your key|^claude|^deep research/i.test(t)) return { label: CLAUDE, tip: claudeTip(), llm: true };
  return { label: GROUNDED(), tip: tip || groundedTip(), llm: false };
}
/** Header engine: deep research when the hosted backend (or, in dev, your key) is live, else the portfolio data. */
const engineLabel = () => hosted() || LLM.key() ? CLAUDE : GROUNDED();
const engineTip = () => hosted() ? 'Searches a library of ATL Partners\' announcements, filings and the portal\'s data' : LLM.key() ? 'Portfolio questions are answered from the data; open questions get a research pass' : groundedTip();
const reduced = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const now = () => performance.now();
const svg = (d, w = 18) => `<svg viewBox="0 0 24 24" width="${w}" height="${w}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${d}</svg>`;
const I = {
  send: svg('<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>'),
  stop: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false"><rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor"/></svg>',
  mic: svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/>'),
  clip: svg('<path d="m21.4 11.1-8.5 8.5a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"/>'),
  compose: svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>'),
  expand: svg('<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/>'),
  gear: svg('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>', 16),
  x: svg('<path d="M18 6 6 18"/><path d="m6 6 12 12"/>'),
  copy: svg('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>', 16),
  check: svg('<path d="M20 6 9 17l-5-5"/>', 16),
  regen: svg('<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>', 16),
  speak: svg('<path d="M11 5 6 9H3v6h3l5 4Z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/>', 16),
  mute: svg('<path d="M11 5 6 9H3v6h3l5 4Z"/><path d="m16 9.5 5 5"/><path d="m21 9.5-5 5"/>', 15),
  open: svg('<path d="M7 17 17 7"/><path d="M8 7h9v9"/>', 16),
  up: svg('<path d="M7 10v11"/><path d="M15 5.9 14 10h5.8a2 2 0 0 1 2 2.3l-1.4 7A2 2 0 0 1 18.4 21H7V10l4-8a3 3 0 0 1 4 3.9Z"/>', 16),
  down: svg('<path d="M17 14V3"/><path d="M9 18.1 10 14H4.2a2 2 0 0 1-2-2.3l1.4-7A2 2 0 0 1 5.6 3H17v11l-4 8a3 3 0 0 1-4-3.9Z"/>', 16),
  chev: svg('<path d="m6 9 6 6 6-6"/>', 14),
  arrowDown: svg('<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>', 16),
  plus: svg('<path d="M12 5v14"/><path d="M5 12h14"/>', 15),
  lock: svg('<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>', 13),
  db: svg('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>', 13),
  spark: svg('<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/><path d="M8 10.5h5M10.5 8v5"/>', 13),   // deep research: a magnifier, not a starburst
  menu: svg('<path d="M4 6h16"/><path d="M4 12h16"/><path d="M4 18h16"/>'),
  sun: svg('<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>', 16),
  moon: svg('<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>', 16),
  trash: svg('<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/>', 14),
  slash: svg('<path d="m15 4-6 16"/>', 14),
  search: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>', 14),
};
/** Task groups for the empty state; every persona suggestion lands in exactly one. */
const GROUPS = [
  ['acquire', 'Deals', svg('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>', 16), /add-?on|acqui|deals?\b|exit|sold|\bbuy\b|fund|aum/i],
  ['expand', 'Growth', svg('<path d="M3 17 9 11l4 4 8-8"/><path d="M14 7h7v7"/>', 16), /target|account|carrier|opportunit|airport|airline|lessee|pipeline|grow/i],
  ['operate', 'Portfolio', svg('<path d="M13 2 3 14h9l-1 8 10-12h-9Z"/>', 16), /./],
];
const groupOf = s => (GROUPS.find(g => g[3].test(s)) || GROUPS[2])[0];
const COMMANDS = [['/portal', 'ATL Partners OS', 'portal'], ['/new', 'Start a new chat'], ['/clear', 'Clear this conversation'], ['/key', 'Model key and settings']];
const FB_LS = 'atl-chat-feedback', TH_LS = 'atl-assistant-threads', THEME_KEY = 'atl-theme';
const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch { return false; } };
const hash = s => { let h = 2166136261; for (const c of String(s)) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } return (h >>> 0).toString(36); };
/** Answer text for the chat log: paragraphs and list items on their own lines, citations kept as [n]. */
const logText = html => { const d = document.createElement('div'); d.innerHTML = String(html || '').replace(/<li\b[^>]*>/gi, m => m + '- ').replace(/<\/(p|li|h\d|tr|div|ul|ol|table)>|<br\s*\/?>/gi, m => m + '\n'); d.querySelectorAll('.ch-ref').forEach(r => r.replaceWith(`[${r.textContent.trim()}]`)); return (d.textContent || '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim(); };
/** Answer text for Copy, Read aloud and the history sent back: paragraphs, headings and lists keep their breaks (a detached div has
 *  no layout, so innerText would run them together), table cells are split by tabs, citation marks are dropped. */
const plain = html => { const d = document.createElement('div'); d.innerHTML = String(html || '').replace(/<li\b[^>]*>/gi, m => m + '- ').replace(/<\/(p|h\d|ul|ol|table)>/gi, m => m + '\n\n').replace(/<\/(li|tr|div)>|<br\s*\/?>/gi, m => m + '\n').replace(/<\/t[dh]>(?=\s*<t[dh][\s>])/gi, m => m + '\t'); d.querySelectorAll('.ch-ref').forEach(r => r.remove()); return (d.textContent || '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim(); };
const ago = t => { const s = (Date.now() - t) / 1000; return s < 60 ? 'now' : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`; };
/* ── Voice: push-to-talk in, one short spoken answer out. Browser speech only (Web Speech API); no audio is handled by this site. ── */
const MUTE_LS = 'atl-voice-muted';
const NO_VOICE = 'Voice questions need Chrome, Edge or Safari. Typed questions work in every browser.';
const NOVELTY_VOICE = /albert|bad news|bahh|bells|boing|bubbles|cellos|good news|jester|organ|superstar|trinoids|whisper|wobble|zarvox|deranged|hysterical|eloquence/i;
const ABBREV_END = /\b(?:est|approx|vs|inc|co|corp|ltd|no|mr|mrs|ms|dr|st|e\.g|i\.e)\.$/i;
/** Text fit to be read aloud: no citation markers, links, markdown or table symbols. */
const speakable = s => String(s || '').replace(/\[\d+(?:\s*[,–-]\s*\d+)*\]/g, '').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/\bhttps?:\/\/\S+|\bwww\.\S+/gi, '')
  .replace(/#(?=\d)/g, 'number ').replace(/~\s*(?=[$€£]?\d)/g, 'about ').replace(/\best\.(?=\s|$)/gi, 'estimated').replace(/[*_#`|~]+/g, ' ')
  .replace(/\s*→\s*/g, ' to ').replace(/\s*×\s*/g, ' times ').replace(/≈\s*/g, 'about ').replace(/\s*[·•]\s*/g, ', ').replace(/\s+[—–]\s+/g, ', ').replace(/\/yr\b/g, ' a year').replace(/\/mo\b/g, ' a month')
  .replace(/\s+/g, ' ').replace(/\s+([,.;:!?])/g, '$1').replace(/,\s*,/g, ',').trim();
/** A short spoken version of a full on-screen answer: its first two or three sentences, without tables, badges or notes. */
function spokenShort(html) {
  const d = document.createElement('div'); d.innerHTML = String(html || '');
  const tables = d.querySelectorAll('table').length;
  const top = speakable((d.querySelector('table tbody tr b') || d.querySelector('table tbody tr td'))?.textContent || '');   // the first row of a ranked table
  d.querySelectorAll('.ch-ref,.ch-badge,.ch-warn,.ch-hint,.ch-src,.ch-stopped,table,style,script').forEach(n => n.remove());
  const parts = [...d.querySelectorAll('p,li')].filter(n => !(n.tagName === 'P' && n.closest('li'))).map(n => speakable(n.textContent)).filter(t => t.length > 1).map(t => /[.!?:]$/.test(t) ? t.replace(/:$/, '.') : t + '.');
  const sents = parts.join(' ').split(/(?<=[.!?])\s+(?=[A-Z0-9"“$])/).filter(Boolean);
  const out = []; let len = 0;
  for (const x of sents) { if (out.length && (out.length >= 3 || len + x.length > 300)) break; out.push(x); len += x.length; }
  const head = speakable(d.querySelector('h2,h3,h4')?.textContent || '');
  const lead = out.join(' ') || (head ? head + '.' + (top ? ` First on the list: ${top}.` : '') : '');
  if (!lead) return 'The answer is on screen.';
  return lead + (out.length < sents.length || tables ? ' The rest is on screen.' : '');
}
const Voice = {
  owner: null, live: false, pending: 0, buf: '', token: 0, unlocked: false, keep: [], _muted: null, _voices: null,
  Rec: () => window.SpeechRecognition || window.webkitSpeechRecognition || null,
  canListen() { return !!this.Rec(); },
  canSpeak() { return 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window; },
  /** The page language (html lang), as a speech locale. */
  lang() { const l = String(document.documentElement.lang || '').trim(); return !l || /^en$/i.test(l) ? 'en-US' : l; },
  muted() { if (this._muted == null) this._muted = lsGet(MUTE_LS, false) === true; return this._muted; },
  setMuted(v) { this._muted = !!v; lsSet(MUTE_LS, this._muted); if (v) this.cancel(); WIDGETS.forEach(w => { try { w.voiceUI(); } catch { /* widget gone */ } }); },
  /** Voices arrive late on most browsers (and never as a full list on some phones): read them again whenever the browser says they changed. */
  voices() {
    if (!this.canSpeak()) return [];
    if (this._voices == null) { this._voices = []; try { speechSynthesis.addEventListener?.('voiceschanged', () => { try { this._voices = speechSynthesis.getVoices() || []; } catch { /* keep the old list */ } }); } catch { /* no event */ } }
    if (!this._voices.length) { try { this._voices = speechSynthesis.getVoices() || []; } catch { this._voices = []; } }
    return this._voices;
  },
  /** A natural-sounding voice for the page language, or null to let the browser choose by language. */
  pick() {
    const want = this.lang().toLowerCase(), base = want.split('-')[0]; let best = null, top = 0;
    for (const v of this.voices()) {
      const l = String(v.lang || '').replace('_', '-').toLowerCase(); let n = l === want ? 6 : l.split('-')[0] === base ? 3 : 0; if (!n) continue;
      const name = String(v.name || '');
      if (NOVELTY_VOICE.test(name)) n -= 8;
      if (/natural|neural|enhanced|premium|siri/i.test(name)) n += 4;
      if (/samantha|ava|allison|aria|jenny|google us english|google uk english female/i.test(name)) n += 2;
      if (v.default) n += 1;
      if (n > top) { top = n; best = v; }
    }
    return best;
  },
  /** Phones only let a page speak after a tap: a silent utterance from inside the tap opens the way for the answer that arrives later. */
  unlock() {
    if (this.unlocked || this.muted() || !this.canSpeak()) return;
    try {
      const ss = speechSynthesis; this.voices();
      if (ss.speaking || ss.pending) return;
      const u = new SpeechSynthesisUtterance(''); u.volume = 0; u.lang = this.lang(); u.onend = () => { this.unlocked = true; };
      ss.speak(u);
    } catch { /* speech blocked */ }
  },
  active() { return this.live || this.pending > 0; },
  begin(owner) { this.cancel(); this.owner = owner; this.live = true; this.buf = ''; this.sync(); },
  /** Streamed text in; whole sentences out, so speech starts on the first sentence instead of waiting for the answer to end. */
  feed(t) {
    if (!this.live) return; this.buf += String(t || '');
    let cut = -1; const rx = /[.!?]["”’)]?\s+/g;
    for (let m; (m = rx.exec(this.buf));) { if (!ABBREV_END.test(this.buf.slice(0, m.index + 1))) cut = m.index + m[0].length; }   // "est. at closing" is not the end of a sentence
    if (cut >= 40) { const head = this.buf.slice(0, cut); this.buf = this.buf.slice(cut); this.utter(head); }
  },
  end() { if (!this.live) return; const rest = this.buf; this.buf = ''; this.live = false; this.utter(rest); if (!this.pending) this.done(); else this.sync(); },
  say(owner, text) { this.begin(owner); this.buf = String(text || ''); this.end(); },
  utter(text) {
    const t = speakable(text); if (!t || this.muted() || !this.canSpeak()) return;
    try {
      const ss = speechSynthesis, u = new SpeechSynthesisUtterance(t), tok = this.token, v = this.pick();
      u.lang = v?.lang || this.lang(); if (v) u.voice = v; u.rate = 1;
      const fin = () => { if (tok !== this.token) return; this.pending = Math.max(0, this.pending - 1); this.keep = this.keep.filter(x => x !== u); if (!this.pending && !this.live) this.done(); };
      u.onend = fin; u.onerror = fin;
      this.pending++; this.keep.push(u);   // held so the browser does not drop the utterance (and its end event) mid-speech
      try { ss.resume(); } catch { /* not paused */ }
      ss.speak(u); this.sync();
    } catch { /* speech blocked: the answer is on screen */ }
  },
  done() { const o = this.owner; this.owner = null; this.live = false; this.pending = 0; this.keep = []; try { o?.voiceUI(); } catch { /* widget gone */ } },
  /** Stops speech this module started. Speech started elsewhere on the page (the portal briefing) is left alone. */
  cancel() {
    const was = this.active(); const o = this.owner;
    this.token++; this.live = false; this.buf = ''; this.pending = 0; this.keep = []; this.owner = null;
    if (was) { try { speechSynthesis.cancel(); } catch { /* no speech */ } }
    try { o?.voiceUI(); } catch { /* widget gone */ }
  },
  sync() { try { this.owner?.voiceUI(); } catch { /* widget gone */ } },
  /** Closes every open microphone without sending what was heard. */
  hush() { WIDGETS.forEach(w => { try { w.listenStop(false); } catch { /* widget gone */ } }); },
};
// Leaving the page or the view ends speech and closes the microphone; a hidden tab never keeps listening.
if (typeof addEventListener === 'function') {
  const leave = () => { Voice.hush(); Voice.cancel(); WIDGETS.forEach(w => { try { w.stopSpeech(); } catch { /* widget gone */ } }); };
  addEventListener('pagehide', leave); addEventListener('hashchange', leave);
  document.addEventListener('visibilitychange', () => { if (document.hidden) Voice.hush(); });
}
function resolvePersona(id, opts = {}) {
  const base = PERSONAS[id] || SITE_BASE[id] || PERSONAS.portal;
  // a page that still passes the old short name ("the desk") gets the plain "Ask" of ATL Partners OS
  let short = opts.short_name || opts.short || base.short;
  if (/^the desk$/i.test(String(short || '').trim())) short = '';
  return { ...base, ...opts, short, faq: [...(base.faq || []), ...(opts.faq || [])], suggestions: opts.suggestions ? [...opts.suggestions, ...(base.suggestions || [])] : (base.suggestions || []), intents: [...(opts.intents || []), ...(base.intents || [])] };
}

/** The working-status row: cycles through real steps, then collapses to "Answered in 1.3 s · 5 sources". */
class Status {
  constructor(el) { this.el = el; this.t0 = now(); this.steps = []; this.q = []; this.timer = 0; this.done = false; el.hidden = false; el.innerHTML = '<span class="ch-spin" aria-hidden="true"></span><span class="ch-st-t"></span>'; }
  push(t) { if (this.done || !t) return; if (this.steps.at(-1)?.t === t) return; this.steps.push({ t, at: now() - this.t0 }); this.q.push(t); if (!this.timer) this.tick(); }
  tick() {
    if (!this.q.length || this.done) { this.timer = 0; return; }
    if (this.q.length > 2) this.q.splice(0, this.q.length - 2);
    const s = this.el.querySelector('.ch-st-t'); if (s) { s.textContent = this.q.shift(); s.classList.remove('in'); void s.offsetWidth; s.classList.add('in'); }
    this.timer = setTimeout(() => this.tick(), 240);
  }
  async settle(max = 650) { const end = now() + max; while (this.timer && now() < end) await sleep(30); }
  finish(n, label = 'Answered', engine = '', tip = '') { clearTimeout(this.timer); this.timer = 0; this.done = true; this.meta = { label, elapsed: (now() - this.t0) / 1000, n, engine: engine || undefined, tip: tip || undefined, steps: this.steps.map(s => ({ t: s.t, at: Math.round(s.at) })) }; Status.render(this.el, this.meta); return this.meta; }
  static render(el, m) {
    if (!m) { el.hidden = true; return; }
    const secs = m.elapsed < 10 ? m.elapsed.toFixed(1) : Math.round(m.elapsed);
    el.hidden = false;
    el.innerHTML = `<button type="button" class="ch-st-done" data-a="steps" aria-expanded="false">${m.label === 'Stopped' ? I.stop : I.check}<span>${esc(m.label)} in ${secs} s · ${m.n ? `${m.n} source${m.n === 1 ? '' : 's'}` : 'no sources'}</span>${I.chev}</button>${m.engine ? (e => `<span class="ch-eng${e.llm ? ' llm' : ''}" title="${esc(e.tip)}">${e.llm ? I.spark : I.db}<span>${esc(e.label)}</span></span>`)(engineInfo(m.engine, m.tip)) : ''}<ol class="ch-steps" hidden>${(m.steps || []).map(s => `<li><span class="ch-num">${s.at < 1000 ? `${s.at} ms` : `${(s.at / 1000).toFixed(1)} s`}</span>${esc(s.t)}</li>`).join('')}</ol>`;
  }
}

/** Claude's working panel: its summarized reasoning and each step it took (searches, sources read, model runs), streamed
    live above the answer, then folded to "Thought for 12 s" once the answer starts. Saved with the turn. */
class Think {
  constructor(turn) { this.turn = turn; this.el = null; this.parts = []; this.t0 = now(); this.secs = 0; this.closed = false; }
  open() {
    if (this.el) return this.el;
    const d = document.createElement('details'); d.className = 'ch-think'; d.open = true;
    d.innerHTML = '<summary><span class="ch-think-h">Thinking</span><span class="ch-think-dots" aria-hidden="true"></span></summary><div class="ch-think-b" aria-live="off"></div>';
    this.turn.querySelector('.ch-answer').before(d); this.el = d; this.t0 = now(); return d;
  }
  text(t) { if (this.closed || !t) return; const last = this.parts.at(-1); if (last?.k === 't') last.v += t; else this.parts.push({ k: 't', v: t }); this.paint(); }
  step(t) { if (this.closed || !t || /^Thinking it through$/.test(t)) return; if (this.parts.at(-1)?.v === t) return; this.parts.push({ k: 's', v: t }); this.paint(); }
  paint() { const b = this.open().querySelector('.ch-think-b'); b.innerHTML = Think.html(this.parts); b.scrollTop = b.scrollHeight; }
  close() {
    if (!this.el || this.closed) return; this.closed = true;
    this.secs = Math.max(1, Math.round((now() - this.t0) / 1000)); this.el.open = false;
    this.el.querySelector('summary').innerHTML = Think.head(this.secs, this.parts);
  }
  record() { return this.el ? { parts: this.parts, secs: this.secs } : undefined; }
  static html(parts) { return parts.map(p => p.k === 's' ? `<p class="ch-think-step">${esc(p.v)}</p>` : `<div class="ch-think-t">${mdLite(terms(p.v), null)}</div>`).join(''); }
  static head(secs, parts) { const n = parts.filter(p => p.k === 's').length; return `<span class="ch-think-h">Thought for ${secs} s${n ? ` · ${n} step${n === 1 ? '' : 's'}` : ''}</span>${I.chev}`; }
  static render(turn, th) {
    if (!th?.parts?.length) return;
    const d = document.createElement('details'); d.className = 'ch-think';
    d.innerHTML = `<summary>${Think.head(th.secs, th.parts)}</summary><div class="ch-think-b">${Think.html(th.parts)}</div>`;
    turn.querySelector('.ch-answer').before(d);
  }
}

/** Progressive reveal of finished HTML: text nodes fill at ~1,200–1,800 chars/s behind a caret. */
function reveal(root, ctl) {
  if (reduced()) return Promise.resolve();
  const els = [...root.querySelectorAll('*')]; const texts = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) texts.push({ node: n, full: n.nodeValue });
  const total = texts.reduce((a, t) => a + t.full.length, 0); if (total < 40) return Promise.resolve();
  const rate = Math.max(1200, Math.min(1800, total / 4));
  els.forEach(e => e.setAttribute('data-pend', '')); texts.forEach(t => { t.node.nodeValue = ''; });
  const caret = document.createElement('span'); caret.className = 'ch-caret'; caret.setAttribute('aria-hidden', 'true');
  root.classList.add('ch-revealing');
  let i = 0, off = 0, p = 0, budget = 0, last = now();
  const finish = () => { texts.forEach(t => { t.node.nodeValue = t.full; }); els.forEach(e => e.removeAttribute('data-pend')); caret.remove(); root.classList.remove('ch-revealing'); };
  return new Promise(resolve => {
    const step = () => {
      if (ctl?.stopped && root.isConnected) { root.querySelectorAll('[data-pend]').forEach(e => e.remove()); caret.remove(); root.classList.remove('ch-revealing'); resolve(true); return; }
      if (!root.isConnected || document.hidden) { finish(); resolve(false); return; }
      const t1 = now(); budget += rate * Math.min(250, t1 - last) / 1000; last = t1;
      while (budget >= 1 && i < texts.length) {
        const t = texts[i];
        if (off === 0) while (p < els.length && (els[p].compareDocumentPosition(t.node) & Node.DOCUMENT_POSITION_FOLLOWING)) els[p++].removeAttribute('data-pend');
        let take = Math.min(t.full.length - off, Math.floor(budget));
        const sp = t.full.indexOf(' ', off + take); if (sp > 0 && sp - off - take < 12) take = sp - off;   // end on a word
        off += take; budget -= Math.max(1, take); t.node.nodeValue = t.full.slice(0, off);
        if (off >= t.full.length) { i++; off = 0; }
      }
      const cur = (off === 0 && i > 0 ? texts[i - 1] : texts[Math.min(i, texts.length - 1)]).node; if (cur.parentNode) cur.parentNode.insertBefore(caret, cur.nextSibling);
      if (i >= texts.length) { finish(); resolve(false); return; }
      setTimeout(step, 16);
    };
    setTimeout(step, 16);
  });
}

/* ── Widget ───────────────────────────────────────────────────────────────── */
export const Chat = {
  /** mode: 'inline' (hero), 'floating' (launcher + panel) or 'full' (assistant.html). Options are unchanged from v1, plus
      short_name: the short label for the launcher ("Ask {short_name}"); defaults to the persona's own short name. */
  /** Where a question would go, without asking it: { intent, to: 'hosted' | 'grounded' | 'open', why }. `hosted` says whether the research
      assistant is live (default true). 'open' means no grounded intent: a prepared answer, then the research assistant, then the closest data. */
  route(q, { persona = 'portal', hosted: on = true, ctx = null, view = true } = {}) {
    const r = routeOf(String(q || ''), (PERSONAS[persona] || PERSONAS.portal).intents || [], ctx, view);
    const why = r.aboutView ? 'view' : r.hostedFirst ? 'tool' : r.generative ? 'writing' : r.hit ? 'intent' : 'none';
    return { intent: r.hit?.id || null, to: r.toHosted && on ? 'hosted' : r.hit ? 'grounded' : 'open', why };
  },
  /** The text a docked assistant sends about the page behind it ({title, text, href} or null). */
  viewContext,
  mount(el, opts = {}) {
    let personaId = opts.persona || 'portal';
    if (opts.mode === 'full' && !(PERSONAS[personaId] || SITE_BASE[personaId])) personaId = 'portal';
    const persona = resolvePersona(personaId, opts);
    if (!document.getElementById('atl-chat-css')) { const l = document.createElement('link'); l.id = 'atl-chat-css'; l.rel = 'stylesheet'; l.href = ROOT + 'assets/chat.css?v=20261209j'; document.head.appendChild(l); }
    return new Widget(el, persona, personaId, opts);
  },
};
const IS_MAC = /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent);
const MOD = IS_MAC ? '⌘' : 'Ctrl ';
const PERSONA_ORDER = ['portal'];
const uniq = a => [...new Set(a)];
const normQ = s => String(s || '').toLowerCase().replace(/[^a-z0-9 ]+/g, ' ').replace(/\s+/g, ' ').trim();
const sameQ = (a, b) => !!a && !!b && normQ(a) === normQ(b);

/** One routing decision for a question: the grounded intent it matches (after follow-up resolution) and whether it belongs to the
    research assistant first (writing requests, deal maths and home records, questions about the view on screen). */
function routeOf(q, intents, ctx, hasView = true) {
  const match = s => intents.find(i => (i.rx || []).some(rx => rx.test(s)));
  const aboutView = hasView && VIEW_RX.test(q);   // only a docked assistant has a view to be asked about; elsewhere the question takes its usual route
  let hit = match(q), eq = q, fu = null;
  if (!hit && !aboutView) { fu = resolveFollowUp(q, ctx); if (fu) { eq = fu.q; hit = match(eq); } }
  // Writing-style requests (notes, memos, comparisons, opinions) go to hosted Claude with retrieved context, even when a data keyword matches.
  const generative = GENERATIVE_RX.test(q) && !/^(open|show|which|how many|list|where|when|who)\b/i.test(q.trim());
  // Deal maths goes to the hosted assistant when it is live: it runs the same acquisition model with each target's own estimates.
  const hostedFirst = !!hit && HOSTED_FIRST.has(hit.id);
  return { hit, eq, fu, aboutView, generative, hostedFirst, toHosted: generative || hostedFirst || aboutView };
}

class Widget {
  constructor(el, persona, personaId, opts) {
    this.opts = opts; this.baseId = personaId; this.basePersona = persona; this.persona = persona; this.id = personaId;
    this.mode = opts.mode === 'full' ? 'full' : opts.mode === 'inline' || opts.mode === 'floating' ? opts.mode : (el ? 'inline' : 'floating');
    this.theme = 'auto';   // every widget follows the page: one site-wide theme (html[data-sys-theme], localStorage 'atl-theme', set from the frame's top bar)
    this.history = []; this.open = false; this.extra = null; this.ctx = null; this.busy = false; this.ctl = null; this.prompts = []; this.lastQ = ''; this.thread = null;
    this.root = document.createElement('div'); this.root.className = `ch ch-${this.mode}`;
    this.setAccent(); this.applyTheme();
    this.msgs = document.createElement('div'); this.msgs.className = 'ch-msgs';
    Object.entries({ role: 'log', 'aria-live': 'polite', 'aria-label': 'Conversation', 'aria-busy': 'false' }).forEach(([k, v]) => this.msgs.setAttribute(k, v));
    this.msgs.addEventListener('scroll', () => this.updateJump(), { passive: true });
    this.root.addEventListener('click', e => this.onClick(e));
    this.root.addEventListener('keydown', e => this.onKey(e));
    this.bindPopover();
    if (this.mode === 'inline') { el.appendChild(this.root); this.renderInline(); }
    else if (this.mode === 'full') { el.appendChild(this.root); this.renderFull(); }
    else { document.body.appendChild(this.root); this.renderLauncher(); this.watchTuck(); if (opts.openOnLoad) this.togglePanel(true); }
    this.loadExtra(); this.watchTheme(); WIDGETS.add(this);
    if (opts.autoAsk) setTimeout(() => { this.ask(opts.autoAsk); if (this.mode === 'full') { try { const u = new URL(location.href); u.searchParams.delete('q'); history.replaceState(null, '', u); } catch { /* keep URL */ } } }, 600);
  }

  /* ── theme & chrome ── */
  isDark() {
    if (this.theme === 'dark') return true; if (this.theme === 'light') return false;
    const h = document.documentElement;
    if (h.dataset.theme === 'light' || h.dataset.sysTheme === 'light') return false;
    if (h.dataset.sysTheme === 'dark' || document.body.classList.contains('dark')) return true;
    const c = (getComputedStyle(document.body).backgroundColor.match(/[\d.]+/g) || []).map(Number);
    if (c.length < 3 || c[3] === 0) return false;
    return c[0] + c[1] + c[2] < 300;
  }
  applyTheme() {
    const d = this.isDark(); this.root.classList.toggle('ch-dark', d); this.pop?.classList.toggle('ch-dark', d);
    const t = this.root.querySelector('[data-a="theme"]'); if (t) { t.innerHTML = d ? I.sun : I.moon; t.setAttribute('aria-label', d ? 'Switch to light theme' : 'Switch to dark theme'); } }
  watchTheme() {
    if (this.theme !== 'auto' || !('MutationObserver' in window)) return;
    const mo = new MutationObserver(() => this.applyTheme());
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-sys-theme', 'class'] });
    mo.observe(document.body, { attributes: true, attributeFilter: ['class', 'style'] });
  }
  setAccent() { this.root.style.setProperty('--ch-accent', this.persona.color || '#2b5ea7'); }
  loadExtra() { const id = this.id; siteIntents(id).then(x => { if (this.id === id) this.extra = x; }).catch(() => { }); }
  fullHref() { return `${ROOT}assistant.html?persona=${encodeURIComponent(this.id)}${this.lastQ ? `&q=${encodeURIComponent(this.lastQ)}` : ''}`; }
  avatar(cls = '') { return `<span class="ch-avatar ch-avatar--logo ${cls}" aria-hidden="true"><img src="${logoOf(this.id)}" alt="" width="44" height="44" decoding="async"></span>`; }
  engineHTML() { if (this.opts?.engine === false) return ''; return `<button type="button" class="ch-engine" data-a="settings" title="${esc(engineTip())}" aria-label="${esc(engineLabel())}. About this assistant">${hosted() || LLM.key() ? I.spark : I.db}<span class="ch-engine-t">${esc(engineLabel())}</span>${I.gear}</button>`; }
  /** One short line: where answers come from. */
  privacy() {
    if (this.opts?.privacy) return String(this.opts.privacy);
    return hosted() || LLM.key() ? 'Every answer shows its sources.' : 'Answers come from the portfolio data.';
  }
  footHTML() { return `${esc(this.privacy())}${DEV && !hosted() && !LLM.key() ? ' <a href="#" data-a="settings" data-adv="1">Add a model key</a>' : ''}`; }
  /** Backend discovery finished (or settings changed): update engine chips, privacy lines and synthesis actions in place. */
  refreshEngine() {
    const r = this.root;
    r.classList.toggle('ch-limited', limited());
    const stt = r.querySelector('.ch-state'); if (stt) { stt.textContent = stateText(this.busy); if (limited()) stt.title = LIMITED_TIP; else stt.removeAttribute('title'); }
    r.querySelectorAll('.ch-engine').forEach(b => b.replaceWith(Object.assign(document.createElement('div'), { innerHTML: this.engineHTML() }).firstElementChild));
    const ft = r.querySelector('.ch-compose .ch-foot span'); if (ft) ft.innerHTML = this.footHTML();
    const foot = r.querySelector('.ch-dock .ch-foot span'); if (foot) foot.textContent = this.privacy();
    const pv = r.querySelector('.ch-privacy span'); if (pv) pv.textContent = this.privacy();
    this.msgs.querySelectorAll('.ch-turn.bot').forEach(t => { const bar = t.querySelector('.ch-actions'); if (t._rec && bar && this.canSynth(t._rec) && !bar.querySelector('[data-act="synth"]')) bar.insertAdjacentHTML('beforeend', this.synthBtnHTML()); });
  }
  threadNote() { return stored() ? 'They are saved so you can come back to them.' : 'They stay in this browser.'; }
  canSynth(rec) { return hosted() && rec?.kind === 'grounded' && !rec.synth; }
  synthBtnHTML() { return `<button type="button" class="ch-synth-btn" data-act="synth" aria-label="Go deeper on this answer">${I.spark}<span>Go deeper</span></button>`; }

  headHTML() {
    return `<div class="ch-head">${this.avatar()}<div class="ch-head-t"><div class="ch-title">${esc(this.persona.name)}</div><div class="ch-sub"><span class="ch-dot" aria-hidden="true"></span><span class="ch-state"${limited() ? ` title="${esc(LIMITED_TIP)}"` : ''}>${stateText(this.busy)}</span>${this.engineHTML()}</div></div><div class="ch-ib"><button type="button" data-a="new" aria-label="New chat" data-tip="New chat">${I.compose}</button>${this.opts?.expand === false ? '' : `<a data-a="expand" href="${esc(this.fullHref())}" aria-label="Open full assistant" data-tip="Open full assistant">${I.expand}</a>`}<button type="button" data-a="close" aria-label="Close assistant" data-tip="Close">${I.x}</button></div></div>`;
  }
  tbarHTML() { return `<div class="ch-tbar">${this.avatar('sm')}<b class="ch-tbar-n">${esc(this.persona.name)}</b>${this.engineHTML()}<span class="ch-sp"></span><button type="button" class="ch-ib-b" data-a="new" aria-label="New chat" data-tip="New chat">${I.compose}</button>${this.opts?.expand === false ? '' : `<a class="ch-ib-b" data-a="expand" href="${esc(this.fullHref())}" aria-label="Open full assistant" data-tip="Open full assistant">${I.expand}</a>`}</div>`; }
  /** The page's own suggestion list (Chat.mount opts.suggestions), shown in full and in order; null when the page passed none. */
  ownSuggestions() { const o = this.opts?.suggestions; return this.id === this.baseId && Array.isArray(o) && o.length ? uniq(o.filter(Boolean)) : null; }
  /** The company agent's request field (opts.workspace: an object, or a function evaluated at ask time); null on every other page. */
  workspaceOf() { try { const f = this.opts?.workspace; const v = typeof f === 'function' ? f() : f; return v && typeof v === 'object' ? v : null; } catch { return null; } }
  /** Puts a card event (opts.renderCard's element) in the turn's block area, replacing an earlier card with the same id. */
  paintCard(turn, ev) {
    const f = this.opts?.renderCard, box = turn?.querySelector('.ch-blocks');
    if (!box || typeof f !== 'function' || !ev?.id) return;
    let el = null; try { el = f(ev, { turn, widget: this }); } catch (e) { console.warn('card failed', e); }
    if (!(el instanceof Element)) return;
    el.dataset.cardId = ev.id;
    const old = [...box.children].find(c => c.dataset.cardId === ev.id);
    if (old) old.replaceWith(el); else box.appendChild(el);
    box.hidden = false;
  }
  chipsHTML() { const own = this.ownSuggestions(); return `<div class="ch-chips">${(own || uniq(this.persona.suggestions).slice(0, 5)).map(s => `<button type="button" class="ch-chip" data-prompt="${esc(s)}">${esc(s)}</button>`).join('')}</div>`; }
  composeHTML() {
    // Voice: one microphone button. Where the browser cannot listen it stays visible, marked unavailable, and says why when pressed.
    const can = Voice.canListen(), coarse = (() => { try { return matchMedia('(pointer:coarse)').matches; } catch { return false; } })();
    const mic = can ? `<button type="button" class="ch-btn mic" aria-pressed="false" aria-label="Ask by voice" data-tip="${coarse ? 'Hold to talk' : 'Ask by voice'}">${I.mic}</button>`
      : `<button type="button" class="ch-btn mic off" aria-disabled="true" aria-label="Ask by voice (not available in this browser)" data-tip="Voice unavailable">${I.mic}</button>`;
    const bar = `<div class="ch-voice" hidden><span class="ch-voice-ic" aria-hidden="true"><i></i><i></i><i></i></span><span class="ch-voice-t" role="status" aria-live="polite"></span><button type="button" class="ch-voice-b" data-a="voice-stop" aria-label="Stop speaking" hidden>${I.stop}<span>Stop</span></button>${Voice.canSpeak() ? `<button type="button" class="ch-voice-b" data-a="voice-mute" aria-pressed="false">${I.speak}<span>Mute</span></button>` : ''}</div>`;
    return `<div class="ch-compose"><div class="ch-ac" role="listbox" aria-label="Suggestions" hidden></div>${this.mode === 'inline' ? '' : bar}<div class="ch-box"><textarea rows="1" placeholder="${esc(this.persona.placeholder || 'Ask anything…')}" aria-label="Message ${esc(this.persona.name)}" enterkeyhint="send"></textarea><div class="ch-tools"><span class="ch-sp"></span>${mic}<button type="button" class="ch-btn send" aria-label="Send" disabled><span class="i-send">${I.send}</span><span class="i-stop">${I.stop}</span></button></div></div>${this.mode === 'inline' ? `${bar}<div class="ch-foot">${I.lock}<span>${this.footHTML()}</span></div>` : ''}</div>`;
  }
  emptyHTML() {
    const full = this.mode === 'full'; const by = {};
    for (const s of uniq(this.persona.suggestions)) (by[groupOf(s)] ||= []).push(s);
    const groups = GROUPS.filter(g => by[g[0]]?.length);
    const per = full ? 1 : groups.length > 3 ? 1 : 2;
    const card = (s, g) => `<button type="button" class="ch-pc" data-prompt="${esc(s)}"><span class="ch-pc-k">${g[2]}<span>${g[1]}</span></span><span class="ch-pc-t">${esc(s)}</span></button>`;
    // A page that passes its own suggestions gets every one, in its order; the persona defaults only fill empty slots.
    const own = this.ownSuggestions(), slots = full ? 3 : 6;   // the full page opens on the question box and three chips
    const list = own ? uniq([...own, ...uniq(this.persona.suggestions)]).slice(0, Math.max(own.length, slots)) : null;
    const body = list ? `<div class="ch-cards ch-cards-own">${list.map(s => card(s, GROUPS.find(g => g[0] === groupOf(s)))).join('')}</div>`
      : `<div class="ch-cards">${groups.flatMap(g => by[g[0]].slice(0, per).map(s => card(s, g))).slice(0, slots).join('')}</div>`;
    return `<div class="ch-empty">${full ? '' : ''}<div class="ch-hello">${this.avatar('lg')}<h2>${esc(full ? this.persona.name : 'How can I help?')}</h2><p>${esc(this.persona.greeting || '')}</p></div><div class="ch-groups${full ? '' : ' compact'}${list ? ' own' : ''}">${body}</div>${full ? '' : `<p class="ch-privacy">${I.lock}<span>${esc(this.privacy())}</span></p>`}</div>`;
  }
  showEmpty() { if (this.mode === 'inline') return; this.msgs.innerHTML = this.emptyHTML(); }

  renderLauncher() {
    if (this._tuck) setTimeout(this._tuck, 0);
    // the firm's assistant (ATL Partners OS) reads "Ask"; a company site's reads "Ask <company>"
    const who = this.persona.short || (this.persona.initials === 'ATL' ? '' : String(this.persona.name || 'us').split(' ')[0]);
    const aria = who ? `Ask ${who} (opens the ${this.persona.name} chat)` : `Ask ${this.persona.name}`;
    this.root.innerHTML = `<button type="button" class="ch-launch" aria-label="${esc(aria)}" aria-haspopup="dialog"><span class="ch-launch-av ch-launch-av--logo" aria-hidden="true"><img src="${logoOf(this.id)}" alt="" width="34" height="34" decoding="async"></span><span>${esc(who ? `Ask ${who}` : 'Ask')}</span><span class="ch-dot" aria-hidden="true"></span></button>`;
  }
  /* Phones (<=560px): the launcher steps aside while it would sit on top of a page button or link,
     and comes back once the user scrolls past it. Sampled with elementsFromPoint, throttled to one frame. */
  watchTuck() {
    if (this._tuckOn) return; this._tuckOn = true;
    const mq = window.matchMedia ? window.matchMedia('(max-width:560px)') : null;
    const HIT = 'a[href],button,[role=button],input,select,textarea,summary,label[for]';
    let raf = 0;
    const run = () => {
      raf = 0;
      const b = this.root.querySelector('.ch-launch'); if (!b) return;
      if (!mq || !mq.matches || this.open || b.contains(document.activeElement)) { b.classList.remove('ch-launch--tuck'); return; }
      const r = b.getBoundingClientRect(); if (!r.width) return;
      const pad = 6, xs = [r.left - pad, r.left + r.width / 2, r.right + pad - 1], ys = [r.top - pad, r.top + r.height / 2, r.bottom + pad - 1];
      let hit = false;
      for (const x of xs) for (const y of ys) {
        if (hit || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
        for (const el of document.elementsFromPoint(x, y)) {
          if (this.root.contains(el)) continue;
          const t = el.closest(HIT); if (t && !this.root.contains(t)) { hit = true; break; }
        }
      }
      b.classList.toggle('ch-launch--tuck', hit);
    };
    const kick = () => { if (!raf) raf = requestAnimationFrame(run); };
    document.addEventListener('scroll', kick, { passive: true, capture: true }); addEventListener('resize', kick, { passive: true });
    if (mq && mq.addEventListener) mq.addEventListener('change', kick);
    this._tuck = kick; kick(); setTimeout(kick, 400); setTimeout(kick, 1500);
  }
  togglePanel(open) {
    if (this.mode !== 'floating') { if (open) this.focus(); return; }
    const hadFocus = this.root.contains(document.activeElement);
    this.open = !!open;
    if (!open) { this.listenStop(false); this.stopSpeech(); this.hidePop(); this.renderLauncher(); if (hadFocus) this.root.querySelector('.ch-launch')?.focus({ preventScroll: true }); return; }
    this.root.innerHTML = `<div class="ch-panel" role="dialog" aria-label="${esc(this.persona.name)}">${this.headHTML()}<div class="ch-body"><button type="button" class="ch-jump" data-a="jump" aria-label="Jump to latest" hidden>${I.arrowDown}</button></div>${this.composeHTML()}</div>`;
    $('.ch-body', this.root).prepend(this.msgs);
    if (!this.msgs.querySelector('.ch-turn')) this.showEmpty();
    this.bindComposer(); this.focus(); this.updateJump();
  }
  renderInline() {
    this.root.innerHTML = `${this.composeHTML()}${this.chipsHTML()}<div class="ch-thread">${this.tbarHTML()}</div>`;
    $('.ch-thread', this.root).appendChild(this.msgs);
    this.bindComposer();
  }
  renderFull() {
    const per = id => { const p = PERSONAS[id] || SITE_BASE[id]; return `<button type="button" class="ch-pp" data-persona="${id}" aria-pressed="${id === this.id}" style="--pc:${esc(p.color || '#2b5ea7')}"><span class="ch-avatar ch-avatar--logo xs" aria-hidden="true"><img src="${logoOf(id)}" alt="" width="22" height="22" decoding="async"></span><span>${esc(p.name)}</span></button>`; };
    this.root.innerHTML = `<div class="ch-app">
<aside class="ch-side" aria-label="Chats"><div class="ch-side-top"><a class="ch-brand" href="${ROOT}"><img src="${ROOT}atl_logo.png" alt="" width="28" height="28"><span><b>ATL Partners OS</b><small>Assistant</small></span></a><button type="button" class="ch-ib-b ch-only-m" data-a="menu" aria-label="Close sidebar">${I.x}</button></div>
<button type="button" class="ch-newchat" data-a="new">${I.compose}<span>New chat</span><kbd>${MOD}⇧O</kbd></button>
<div class="ch-side-sec ch-side-grow"><div class="ch-side-h">Recent</div><nav class="ch-threads" aria-label="Recent chats"></nav></div>
<div class="ch-side-sec"><div class="ch-side-h">Assistant</div><div class="ch-personas" role="group" aria-label="Choose an assistant">${PERSONA_ORDER.map(per).join('')}</div></div>
<nav class="ch-side-links" aria-label="Site"><a href="${APP}">Portal</a><a href="${ROOT}">Site</a></nav></aside>
<div class="ch-scrim" data-a="menu" aria-hidden="true"></div>
<div class="ch-main"><header class="ch-top"><button type="button" class="ch-ib-b ch-only-m" data-a="menu" aria-label="Open sidebar">${I.menu}</button><div class="ch-top-t">${this.avatar('sm')}<span class="ch-top-n">${esc(this.persona.name)}</span></div><span class="ch-sp"></span>${this.engineHTML()}<button type="button" class="ch-ib-b" data-a="theme" aria-label="Switch theme" data-tip="Theme"></button></header>
<div class="ch-body"><button type="button" class="ch-jump" data-a="jump" aria-label="Jump to latest" hidden>${I.arrowDown}</button></div>
<div class="ch-dock">${this.composeHTML()}<p class="ch-foot">${I.lock}<span>${esc(this.privacy())}</span></p></div></div></div>`;
    $('.ch-body', this.root).prepend(this.msgs);
    this.applyTheme(); this.bindComposer(); this.showEmpty(); this.renderThreads();
    document.addEventListener('keydown', e => {
      const mod = e.metaKey || e.ctrlKey; const k = e.key.toLowerCase();
      if (mod && !e.shiftKey && k === 'k') { e.preventDefault(); this.focus(); }
      else if (mod && e.shiftKey && k === 'o') { e.preventDefault(); this.newChat(); }
      else if (e.key === 'Escape' && this.busy) this.stop();
      else if (e.key === 'Escape' && this.root.classList.contains('ch-side-open')) this.root.classList.remove('ch-side-open');
    });
    setTimeout(() => this.focus(), 50);
  }
  /** Re-render persona- and engine-dependent chrome in place (persona switch, settings saved). */
  refreshChrome() {
    const r = this.root;
    r.querySelector('.ch-head')?.replaceWith(Object.assign(document.createElement('div'), { innerHTML: this.headHTML() }).firstElementChild);
    r.querySelector('.ch-tbar')?.replaceWith(Object.assign(document.createElement('div'), { innerHTML: this.tbarHTML() }).firstElementChild);
    r.querySelector('.ch-chips')?.replaceWith(Object.assign(document.createElement('div'), { innerHTML: this.chipsHTML() }).firstElementChild);
    r.querySelectorAll('.ch-engine').forEach(b => b.replaceWith(Object.assign(document.createElement('div'), { innerHTML: this.engineHTML() }).firstElementChild));
    const tt = r.querySelector('.ch-top-t'); if (tt) tt.innerHTML = `${this.avatar('sm')}<span class="ch-top-n">${esc(this.persona.name)}</span>`;
    r.querySelectorAll('.ch-pp').forEach(b => b.setAttribute('aria-pressed', b.dataset.persona === this.id));
    const ta = r.querySelector('textarea'); if (ta) { ta.placeholder = this.persona.placeholder || 'Ask anything…'; ta.setAttribute('aria-label', `Message ${this.persona.name}`); }
    const foot = r.querySelector('.ch-dock .ch-foot span'); if (foot) foot.textContent = this.privacy();
    const ft = r.querySelector('.ch-compose .ch-foot span'); if (ft) ft.innerHTML = this.footHTML();
    if (this.msgs.querySelector('.ch-empty')) this.showEmpty();
    if (this.mode === 'floating' && !this.open) this.renderLauncher();
    this.updateExpand();
  }
  /** The dataset count arrived from the manifest: update every rendered mention in place. */
  syncCount(old) {
    const rx = new RegExp(`\\b${old}(?= (verified |portfolio )?datasets)`, 'g');
    const w = document.createTreeWalker(this.root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) if (rx.test(n.nodeValue)) { rx.lastIndex = 0; n.nodeValue = n.nodeValue.replace(rx, String(DATASETS)); }
    for (const attr of ['aria-label', 'title']) this.root.querySelectorAll(`[${attr}]`).forEach(e => { const v = e.getAttribute(attr); if (rx.test(v)) { rx.lastIndex = 0; e.setAttribute(attr, v.replace(rx, String(DATASETS))); } });
  }
  updateExpand() { if (this.opts?.expand === false) return; this.root.querySelectorAll('[data-a="expand"]').forEach(a => { a.href = this.fullHref(); }); }
  focus() { const ta = this.root.querySelector('textarea'); if (!ta) return; if (this.mode === 'inline') ta.scrollIntoView({ block: 'center', behavior: reduced() ? 'auto' : 'smooth' }); ta.focus({ preventScroll: this.mode === 'inline' }); }

  /* ── composer ── */
  bindComposer() {
    const r = this.root; const ta = $('textarea', r), send = $('.ch-btn.send', r), ac = $('.ch-ac', r); if (!ta) return;
    this.ta = ta; this.sendBtn = send;
    const max = this.mode === 'inline' ? 140 : 240;
    const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(max, ta.scrollHeight) + 'px'; this.syncSend(); };
    this.grow = grow;
    let items = [], idx = -1, kind = 'q';
    const mark = () => ac.querySelectorAll('[data-i]').forEach((d, i) => { d.classList.toggle('on', i === idx); d.setAttribute('aria-selected', String(i === idx)); });
    const pick = i => { const it = items[i]; if (!it) return; ac.hidden = true; if (kind === 'cmd') { ta.value = ''; grow(); this.command(it.text); } else { ta.value = it.text; grow(); this.submit(); } };
    const showAc = () => {
      const q = ta.value.trim().toLowerCase(); if (!q) { ac.hidden = true; return; }
      if (q.startsWith('/')) { if (!DEV || this.opts?.commands === false) { ac.hidden = true; idx = -1; items = []; return; } kind = 'cmd'; const c = q.split(/\s/)[0]; items = COMMANDS.filter(x => x[0].startsWith(c)).map(x => ({ text: x[0], sub: x[1] })); idx = Math.max(0, items.findIndex(x => x.text === c)); }
      else { kind = 'q'; const words = q.split(/\s+/); items = uniq(this.persona.suggestions).filter(s => { const l = s.toLowerCase(); return l.startsWith(q) || words.every(w => l.includes(w)); }).slice(0, 6).map(s => ({ text: s })); idx = 0; }
      if (!items.length) { ac.hidden = true; idx = -1; return; }
      ac.innerHTML = `<p class="ch-ac-h">${kind === 'cmd' ? 'Commands' : 'Suggestions'}</p>` + items.map((it, i) => { const k = it.text.toLowerCase().indexOf(q); const h = k >= 0 ? esc(it.text.slice(0, k)) + '<b>' + esc(it.text.slice(k, k + q.length)) + '</b>' + esc(it.text.slice(k + q.length)) : esc(it.text); return `<div role="option" data-i="${i}" aria-selected="false">${kind === 'cmd' ? I.slash : I.search}<span class="ch-ac-t">${h}${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</span>${i === 0 ? '<span class="k">Tab</span>' : ''}</div>`; }).join('');
      ac.hidden = false; mark();
      ac.querySelectorAll('[data-i]').forEach(d => { d.onmousedown = e => { e.preventDefault(); pick(+d.dataset.i); }; });
    };
    ta.oninput = () => { grow(); showAc(); };
    ta.onkeydown = e => {
      if (!ac.hidden && items.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); idx = (idx + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; mark(); return; }
      if (e.key === 'Tab' && !ac.hidden && idx >= 0) { e.preventDefault(); ta.value = items[idx].text; ac.hidden = true; grow(); return; }
      if (e.key === 'ArrowUp' && !ta.value && this.prompts.length) { e.preventDefault(); ta.value = this.prompts.at(-1); grow(); requestAnimationFrame(() => ta.setSelectionRange(ta.value.length, ta.value.length)); return; }
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!ac.hidden && idx >= 0 && (kind === 'cmd' || ta.value.trim().length < 3)) { pick(idx); return; } ac.hidden = true; this.submit(); return; }
      if (e.key === 'Escape') { e.stopPropagation(); if (!ac.hidden) { ac.hidden = true; return; } if (this.hearing) { this.listenStop(false); return; } if (this.busy) { this.stop(); return; } if (this.mode === 'floating') this.togglePanel(false); }
    };
    ta.onblur = () => setTimeout(() => { ac.hidden = true; }, 150);
    ta.addEventListener('focus', () => { backend(); }, { once: true });
    send.onclick = () => (this.busy ? this.stop() : this.submit());
    const mic = $('.ch-btn.mic', r); if (mic) this.bindVoice(mic);
    const att = $('.ch-btn.attach', r); if (att) att.onclick = e => { e.preventDefault(); att.classList.add('tip-on'); clearTimeout(att._t); att._t = setTimeout(() => att.classList.remove('tip-on'), 1800); };
    grow();
  }
  syncSend() { const b = this.sendBtn; if (!b) return; b.disabled = !this.busy && !(this.ta?.value || '').trim(); b.setAttribute('aria-label', this.busy ? 'Stop generating' : 'Send'); b.dataset.tip = this.busy ? 'Stop' : ''; }
  setBusy(on) { this.busy = on; this.root.classList.toggle('ch-busy', on); const s = this.root.querySelector('.ch-state'); if (s) s.textContent = stateText(on); this.syncSend(); }
  submit() { const ta = this.ta; const q = (ta?.value || '').trim(); if (!q || this.busy) return; this.listenStop(false); ta.value = ''; this.grow?.(); if (q.startsWith('/') && this.command(q)) return; this.ask(q); }
  command(text) {
    if (this.opts?.commands === false) return false;
    const c = String(text).trim().split(/\s+/)[0].toLowerCase(); const hit = COMMANDS.find(x => x[0] === c); if (!hit) return false;
    if (hit[2]) this.setPersona(hit[2]); else if (c === '/key') this.settings(); else this.newChat();
    return true;
  }
  /* ── voice ── */
  /** The microphone button: hold to talk on a touch screen (a quick tap also works: it listens until you pause), click or press Enter to start and stop elsewhere. */
  bindVoice(mic) {
    if (mic.getAttribute('aria-disabled') === 'true') { mic.onclick = () => this.voiceNote(NO_VOICE); this.voiceUI(); return; }
    let touch = false, down = 0, mine = false, skip = -1e6;   // skip: when a touch last ended, so the click the browser sends after it is ignored
    mic.addEventListener('pointerdown', e => {
      if (e.pointerType === 'mouse' || e.button) return;   // a mouse click toggles (below)
      touch = true; down = now(); mine = false;
      try { mic.setPointerCapture(e.pointerId); } catch { /* not capturable */ }
      if (!this.hearing && !this._tapOnly) { mine = true; this.listenStart(true, true); }
    });
    mic.addEventListener('pointerup', () => {
      if (!touch) return; touch = false; skip = now(); Voice.unlock();
      if (this.hearing) { if (mine && now() - down < 350) { this.hearing.hold = false; this.voiceUI(); } else this.listenStop(true); }
      else if (!mine || this._tapOnly) this.listenStart(false);   // this browser only opens the microphone on release
    });
    mic.addEventListener('pointercancel', () => { if (!touch) return; touch = false; skip = now(); if (this.hearing && mine) { this.hearing.hold = false; this.voiceUI(); } });   // e.g. the permission prompt took the touch: keep listening until a pause
    mic.addEventListener('contextmenu', e => e.preventDefault());
    mic.onclick = () => { if (now() - skip < 700) return; Voice.unlock(); if (this.hearing) this.listenStop(true); else this.listenStart(false); };
    this.voiceUI();
  }
  /** Opens the microphone. Only ever called from a press on the microphone button. */
  listenStart(hold = false, fromDown = false) {
    const R = Voice.Rec(), ta = this.ta; if (!R || !ta || this.hearing) return;
    Voice.hush(); Voice.cancel(); this.stopSpeech();   // one microphone at a time, and never listen to our own voice
    let rec; try { rec = new R(); } catch { this.voiceNote('Voice is not available right now. Type your question instead.'); return; }
    rec.lang = Voice.lang(); rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
    const h = this.hearing = { rec, hold, fromDown, err: '', send: true, draft: ta.value, over: false, timer: 0 };
    clearTimeout(this._vnoteT); this._vnote = ''; ta.value = ''; this.grow?.();
    const finish = () => {
      if (h.over) return; h.over = true; clearTimeout(h.timer); clearTimeout(h.cap);
      if (this.hearing === h) this.hearing = null;
      const live = this.ta || ta, q = h.send ? live.value.replace(/\s+/g, ' ').trim() : '';
      if (!h.send) { live.value = h.draft || ''; this.grow?.(); this.voiceUI(); return; }   // discarded: the composer goes back to what was typed before
      if (q) { live.value = ''; this.grow?.(); this.voiceUI(); this.ask(q, { voice: true }); return; }
      live.value = h.draft || ''; this.grow?.();
      const denied = h.err === 'not-allowed' || h.err === 'service-not-allowed';
      if (denied && h.fromDown && !this._tapOnly) { this._tapOnly = true; this.voiceNote('Tap the microphone, then speak.'); return; }
      this.voiceNote(h.err === 'service-not-allowed' ? 'Voice input is turned off on this device. Type your question instead.'
        : denied ? 'The microphone is blocked for this site. Allow it in your browser settings, or type your question.'
        : h.err === 'audio-capture' ? 'No microphone was found. Type your question instead.'
        : h.err === 'network' || h.err === 'language-not-supported' ? 'Voice is not available right now. Type your question instead.'
        : 'Nothing was heard. Try again, or type your question.');
    };
    h.finish = finish;
    rec.onresult = e => { if (this.hearing !== h) return; const live = this.ta || ta; live.value = Array.from(e.results).map(x => x[0].transcript).join('').replace(/\s+/g, ' ').trimStart(); this.grow?.(); };
    rec.onerror = e => { h.err = e?.error || 'error'; };
    rec.onend = finish;
    h.cap = setTimeout(() => this.listenStop(true), 60000);   // the microphone never stays open for long
    try { rec.start(); } catch { h.err = h.err || 'error'; finish(); return; }
    this.voiceUI();
  }
  /** Closes the microphone. send: ask what was heard; otherwise discard it. */
  listenStop(send = true) {
    const h = this.hearing; if (!h) return;
    h.send = h.send && send;
    try { if (send) h.rec.stop(); else h.rec.abort(); } catch { /* already stopped */ }
    if (!send) h.finish();
    else h.timer = setTimeout(() => { try { h.rec.abort(); } catch { /* gone */ } h.finish(); }, 2500);   // some browsers never report the end
  }
  /** A one-line note in the voice bar (why voice is unavailable, nothing heard), cleared after a few seconds. */
  voiceNote(text) { this._vnote = text; this.voiceUI(); clearTimeout(this._vnoteT); this._vnoteT = setTimeout(() => { this._vnote = ''; this.voiceUI(); }, 9000); }
  /** Brings the microphone button and the voice bar in line with what is happening: listening, waiting, speaking, or idle. */
  voiceUI() {
    const r = this.root, mic = r.querySelector('.ch-btn.mic'), bar = r.querySelector('.ch-voice'); if (!mic || !bar) return;
    const hearing = !!this.hearing, speaking = Voice.owner === this && Voice.pending > 0, waiting = !!this.voiceBusy, muted = Voice.muted();
    const focused = bar.contains(document.activeElement) ? document.activeElement : null;
    r.classList.toggle('ch-hearing', hearing); r.classList.toggle('ch-speaking', speaking);
    if (mic.getAttribute('aria-disabled') !== 'true') {
      mic.classList.toggle('on', hearing); mic.setAttribute('aria-pressed', String(hearing));
      mic.setAttribute('aria-label', hearing ? 'Stop listening and send' : 'Ask by voice');
      const coarse = (() => { try { return matchMedia('(pointer:coarse)').matches; } catch { return false; } })();
      mic.dataset.tip = hearing ? 'Send' : coarse && !this._tapOnly ? 'Hold to talk' : 'Ask by voice';
    }
    if (this.ta) this.ta.placeholder = hearing ? 'Listening…' : (this.persona.placeholder || 'Ask anything…');
    const text = hearing ? (this.hearing.hold ? 'Listening. Release to send.' : 'Listening. Pause, or press the microphone, to send.')
      : this._vnote ? this._vnote : speaking ? 'Speaking.' : waiting ? (muted ? 'Getting a short answer. Sound is muted.' : 'Getting a short answer.') : '';
    const t = bar.querySelector('.ch-voice-t'); if (t && t.textContent !== text) t.textContent = text;
    const stop = bar.querySelector('[data-a="voice-stop"]'); if (stop) stop.hidden = !speaking;
    const mute = bar.querySelector('[data-a="voice-mute"]');
    if (mute) { mute.hidden = !(hearing || waiting || speaking); mute.setAttribute('aria-pressed', String(muted)); const ic = mute.querySelector('svg'); if (ic) ic.outerHTML = muted ? I.mute : I.speak; }
    bar.classList.toggle('on', hearing); bar.hidden = !text;
    if (focused && (bar.hidden || focused.hidden)) mic.focus({ preventScroll: true });   // Stop or Mute just went away: keyboard focus goes to the microphone, not to the page
  }

  /* ── conversation ── */
  setPersona(id, { fresh = true, focus = true } = {}) {
    if (!(PERSONAS[id] || SITE_BASE[id])) return false;
    this.id = id; this.persona = id === this.baseId ? this.basePersona : resolvePersona(id);
    this.setAccent(); this.extra = null; this.loadExtra();
    if (fresh) this.newChat({ focus });
    this.refreshChrome();
    if (this.mode === 'full') { try { const u = new URL(location.href); u.searchParams.set('persona', id); history.replaceState(null, '', u); } catch { /* keep URL */ } }
    return true;
  }
  newChat({ focus = true } = {}) {
    if (this.busy) this.stop(); this.listenStop(false); this.stopSpeech(); this.hidePop();
    this.history = []; this.ctx = null; this.thread = null; this.lastQ = '';
    this.msgs.innerHTML = '';
    if (this.mode === 'inline') this.root.querySelector('.ch-thread')?.classList.remove('open'); else this.showEmpty();
    if (this.mode === 'full') { this.renderThreads(); this.root.classList.remove('ch-side-open'); }
    this.updateExpand(); this.updateJump(); if (focus) this.focus();
  }
  stop() { if (this.ctl) this.ctl.stopped = true; if (Voice.owner === this) Voice.cancel(); try { BE?.abort(); } catch { /* nothing in flight */ } }
  userTurn(q) { const d = document.createElement('div'); d.className = 'ch-turn user'; d.innerHTML = `<div class="ch-ubox">${esc(q)}</div>`; return d; }
  botShell() {
    this.msgs.querySelectorAll('.ch-turn.bot').forEach(t => { t.style.minHeight = ''; });
    const d = document.createElement('div'); d.className = 'ch-turn bot';
    d.innerHTML = `${this.avatar('sm')}<div class="ch-col"><div class="ch-note" hidden></div><div class="ch-status" role="status" hidden></div><div class="ch-answer"></div>${this.opts?.renderCard ? '<div class="ch-after"></div><div class="ch-blocks" hidden aria-live="off"></div><div class="ch-synth" hidden></div><div class="ch-after ch-tail"></div>' : '<div class="ch-synth" hidden></div><div class="ch-after"></div>'}</div>`;
    return d;
  }
  /** opts.voice: the question was spoken. It gets one short answer, shown on screen and read aloud. */
  async ask(q, opts = {}) {
    q = String(q ?? '').trim(); if (!q) return;
    const voice = !!opts.voice;
    Voice.cancel(); this.stopSpeech(); this.listenStop(false);   // a new question ends the last answer's speech and closes the microphone
    backend();
    if (this.busy) { this.stop(); const t0 = now(); while (this.busy && now() - t0 < 2000) await sleep(40); }
    if (q.startsWith('/') && this.command(q)) return;
    if (this.mode === 'inline') this.root.querySelector('.ch-thread')?.classList.add('open');
    else if (this.mode === 'floating' && !this.open) this.togglePanel(true);
    this.msgs.querySelector('.ch-empty')?.remove();
    this.lastQ = q; if (this.prompts.at(-1) !== q) this.prompts.push(q); this.updateExpand();
    const u = this.userTurn(q), turn = this.botShell();
    this.msgs.append(u, turn);
    if (typeof this.opts?.onTurn === 'function') { try { this.opts.onTurn(u); } catch (e) { console.warn('onTurn failed', e); } }
    this.history.push({ role: 'user', html: esc(q), text: q });
    // Room for the answer below the question, so it can land at the top of the message box. Only in a box that scrolls: where the
    // page scrolls instead (the company agent), clientHeight is the whole thread and the reserve would be that much blank page.
    const box = (() => { try { return getComputedStyle(this.msgs).overflowY !== 'visible'; } catch { return true; } })();
    if (box && (this.msgs.querySelectorAll('.ch-turn.user').length > 1 || this.mode !== 'inline')) turn.style.minHeight = Math.max(0, this.msgs.clientHeight - u.offsetHeight - 56) + 'px';
    this.msgs.scrollTo({ top: Math.max(0, u.offsetTop - 14), behavior: reduced() ? 'auto' : 'smooth' });
    if (voice) { this.voiceBusy = true; this.voiceUI(); }
    let rec; try { rec = await this.answer(q, turn, { voice }); } finally { if (voice) this.voiceBusy = false; }
    // The research assistant did not answer a spoken question: read a short version of the answer on screen.
    if (voice && rec && !rec.voice && (rec.kind === 'grounded' || rec.kind === 'retrieval' || rec.kind === 'deep') && rec.meta?.label !== 'Stopped' && !this.hearing && !this.busy) { rec.voice = 'short'; Voice.say(this, rec.say ? rec.say + ' The rest is on screen.' : spokenShort(rec.html)); }
    this.voiceUI();
    if (rec) { this.history.push({ role: 'assistant', html: rec.html, text: plain(rec.html) }); this.saveTurn(q, rec); this.logAnswer(q, rec); }
    return rec;
  }
  /** A typed command that needs no model (best three targets, an address with a job), for the portal assistant and the role agent only; null otherwise. */
  // the Ask panel takes both typed commands; the role agent takes the best-three tour only, and answers an address with its own
  // site tool (it holds the customer's job and history)
  globeIntent(q) { const g = this.id === 'portal' || this.opts?.hostedOnly ? GI.classify(q, { co: roleCo() }) : null; return g && (this.id === 'portal' || g.kind === 'best3') ? g : null; }
  /** Answers built in the browser go to the chat log; the hosted research agent logs its own on the server. */
  logAnswer(q, rec) {
    if (rec.kind === 'claude' && rec.via === 'hosted') return;
    if (rec.local) return;   // typed commands (the globe, an address) never leave the browser
    backend().then(B => B?.log?.({ persona: this.id, question: q, read_as: rec.eq || '', kind: rec.kind, intent: rec.intent || '', engine: rec.engine || '', note: rec.note || '',
      answer: logText(rec.html), sources: (rec.sources || []).slice(0, 30).map(s => ({ label: String(s.label || ''), href: s.href || '' })), seconds: rec.meta?.elapsed ?? null })).catch(() => {});
  }
  note(turn, fu) { const n = turn.querySelector('.ch-note'); n.hidden = false; n.innerHTML = `<span aria-hidden="true">↳</span> Continuing from “${esc(fu.from)}” <span class="ch-note-q">· read as “${esc(fu.q)}”</span>`; }
  /** The answer pipeline: intent → (follow-up resolution) → retrieval → optional Claude. Returns a serialisable record. */
  async answer(q, turn, { voice = false } = {}) {
    this.setBusy(true); const ctl = this.ctl = { stopped: false };
    const body = turn.querySelector('.ch-answer');
    const st = new Status(turn.querySelector('.ch-status')); const tr = new Tracker(t => st.push(t));
    const prev = ACTIVE; ACTIVE = { progress: t => st.push(t) }; TRACK = tr;
    st.push('Understanding the question');
    const gi = this.globeIntent(q);   // a typed command with no model call: nothing goes to the backend, not even discovery or the chat log
    const beP = gi ? Promise.resolve(null) : backend();   // discovery runs alongside the grounded engine; it never blocks an intent answer
    try {
      const intents = [...(this.extra || []), ...(this.persona.intents || [])];
      // A docked assistant reads the page behind it at ask time; the research assistant gets it with every question.
      const view = this.mode === 'floating' ? viewContext() : null;
      const only = !!this.opts?.hostedOnly;   // company agent: the server gets the raw question (no follow-up rewriting, no intents)
      const { hit, eq, fu, aboutView, toHosted } = gi ? { hit: { id: gi.kind === 'best3' ? 'globe_best3' : 'site_address', run: () => (gi.kind === 'best3' ? globeBest3(this, gi) : siteAddress(this, gi)) }, eq: q, fu: null, aboutView: false, toHosted: false } : only ? { hit: null, eq: q, fu: null, aboutView: false, toHosted: true } : routeOf(q, intents, this.ctx, !!view);
      if (fu) this.note(turn, fu);
      st.push(only ? "Reading this role's apps" : aboutView && view ? 'Reading this view' : 'Searching the portfolio data');
      // A spoken question goes to the research assistant first, for one short answer. When it is off or fails, the usual route below
      // answers on screen and a short version is read aloud.
      let warn = '', tried = false;
      if (voice && !gi) {
        await beP;
        if (ctl.stopped) return this.stopped(turn, st, q);
        if (hosted() && (!only || BE.health?.workspace)) {
          tried = true; TRACK = null;
          const r = await this.claude(q, turn, st, [], [], [], ctl, 'hosted', view, true); if (r.rec) return r.rec;
          if (ctl.stopped) return this.stopped(turn, st, q);
          warn = `<p class="ch-warn">${esc(r.error)}</p>`;
          if (limited()) WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } });
          TRACK = tr;
        }
      }
      if (only && !gi) {   // company agent: every answer comes from the hosted agent, which enforces the role's access; no local fallback
        if (!tried) {
          await beP; if (ctl.stopped) return this.stopped(turn, st, q);
          if (hosted() && BE.health?.workspace) {   // a backend without the company agent (no "workspace" in /health) would answer as the portal assistant
            TRACK = null; const r = await this.claude(q, turn, st, [], [], [], ctl, 'hosted', view); if (r.rec) return r.rec;
            if (ctl.stopped) return this.stopped(turn, st, q);
            warn = `<p class="ch-warn">${esc(r.error)}</p>`;
          }
        }
        TRACK = null;
        const rec = { kind: 'error', q, html: warn + (this.opts.offlineHTML || '<p>The agent is offline right now. Try again in a minute.</p>'), links: [], followups: [], sources: [] };
        this.prepare(body, rec); st.finish(0, 'Not answered'); st.el.hidden = true; this.renderAfter(turn, rec); return rec;   // no "✓ Not answered" line
      }
      if (hit && LLM.key() && LLM.always()) await beP;   // "always use Claude" applies to the personal key only when no backend is live
      if (toHosted) await beP;
      const skipIntent = !gi && !voice && (!!(LLM.key() && LLM.always() && !hosted()) || (toHosted && hosted()));
      // A question about the view that the research assistant cannot take gets the closest grounded answer, and says so first.
      const viewNote = (tried, own) => `<p class="ch-hint">${tried ? "So I can't read this view for you right now." : "The research assistant is offline, so I can't read this view for you."} ${own ? 'This is what the view itself says.' : 'This is the closest answer from the portfolio data.'}</p>`;
      let res = null;
      if (hit && !skipIntent) { try { res = await hit.run(eq, { progress: t => st.push(t), persona: this.persona, history: this.history, context: this.ctx }); } catch (e) { console.warn('intent failed', hit.id, e); res = null; } }
      if (ctl.stopped) return this.stopped(turn, st, q);
      if (res) {
        TRACK = null;
        const rec = { kind: 'grounded', q, eq: eq !== q ? eq : undefined, note: fu?.from, html: warn + (aboutView ? viewNote(!!warn, false) : '') + res.html, links: res.links || [], followups: res.followups || [], sources: tr.list(), intent: hit.id, engine: GROUNDED(), ...(res.say ? { say: res.say } : {}), ...(res.local ? { local: true } : {}) };
        await st.settle();
        if (ctl.stopped) return this.stopped(turn, st, q);
        this.prepare(body, rec); rec.meta = st.finish(rec.sources.length, 'Answered', rec.engine, groundedTip());
        await this.present(turn, rec, ctl, st.t0);
        this.ctx = { q: eq, intent: hit.id, co: coOf(eq) || (COS[this.id] ? this.id : null) || CO_DEFAULT[hit.id] || this.ctx?.co || null, st: stateOf(eq) || (hit.id === 'national' ? stateAny(eq) : null) };
        if (res.go && this.mode === 'inline' && !ctl.stopped) setTimeout(() => { location.href = res.go; }, 900);
        return rec;
      }
      // No grounded intent: precomputed deep dive → hosted Claude → your key (only without a backend) → retrieval.
      const B = await beP;
      if (ctl.stopped) return this.stopped(turn, st, q);
      if (B) {
        let pre = null; try { pre = aboutView || (hit && LIVE_ONLY.has(hit.id)) ? null : await B.precomputed(eq); } catch (e) { console.debug('deep dives unavailable', e?.message || e); }   // a prepared answer cannot know what is on screen
        if (ctl.stopped) return this.stopped(turn, st, q);
        if (pre) return await this.deepDive(q, eq, fu, turn, st, pre, ctl);
      }
      if (hosted() && !tried) {   // the hosted assistant searches its own knowledge base; the local datasets are the fallback
        TRACK = null;
        const r = await this.claude(q, turn, st, [], [], [], ctl, 'hosted', view); if (r.rec) return r.rec;
        if (ctl.stopped) return this.stopped(turn, st, q);
        warn = `<p class="ch-warn">${esc(r.error)}</p>`;
        if (limited()) WIDGETS.forEach(w => { try { w.refreshEngine(); } catch { /* widget gone */ } });   // the backend said live answers are off: the header stops saying "Online"
      }
      if (hit && LIVE_ONLY.has(hit.id)) {   // the hosted assistant did not answer: say so plainly instead of showing the closest dataset
        const off = await hit.run(eq, {});
        const rec = { kind: 'grounded', q, eq: eq !== q ? eq : undefined, note: fu?.from, html: warn + off.html, links: off.links || [], followups: [], sources: [], intent: hit.id, engine: GROUNDED() };
        await st.settle();
        if (ctl.stopped) return this.stopped(turn, st, q);
        this.prepare(body, rec); rec.meta = st.finish(0, 'Answered', rec.engine, groundedTip());
        await this.present(turn, rec, ctl, st.t0);
        this.ctx = { q: eq, intent: hit.id, co: coOf(eq) || null, st: stateOf(eq) };
        return rec;
      }
      if (aboutView && (hit || (view && !LLM.key()))) {   // nobody could read the view: the closest grounded answer, or the view's own words, labelled as such
        let off = null; TRACK = tr;
        if (hit) { try { off = await hit.run(eq, { progress: t => st.push(t), persona: this.persona, history: this.history, context: this.ctx }); } catch (e) { console.warn('intent failed', hit.id, e); } }
        TRACK = null;
        const own = !off && !!view; if (own) off = viewSummary(view);
        if (ctl.stopped) return this.stopped(turn, st, q);
        if (off) {
          const rec = { kind: 'grounded', q, html: warn + viewNote(!!warn, own) + off.html, links: off.links || [], followups: off.followups || [], sources: own ? [] : tr.list(), intent: own ? 'view' : hit.id, engine: GROUNDED() };
          await st.settle();
          if (ctl.stopped) return this.stopped(turn, st, q);
          this.prepare(body, rec); rec.meta = st.finish(rec.sources.length, 'Answered', rec.engine, groundedTip());
          await this.present(turn, rec, ctl, st.t0);
          this.ctx = { q: eq, intent: own ? null : hit.id, co: coOf(eq) || this.ctx?.co || null, st: stateOf(eq) };
          return rec;
        }
      }
      const docs = await retrieve(eq, this.persona); TRACK = null;
      if (ctl.stopped) return this.stopped(turn, st, q);
      const sources = [], sIdx = docs.map(d => { const s = this.docSource(d); let k = sources.findIndex(x => x.label === s.label && x.href === s.href); if (k < 0) { sources.push(s); k = sources.length - 1; } return k; });
      if (!hosted() && LLM.key()) {
        const r = await this.claude(q, turn, st, docs, sources, sIdx, ctl, 'key', view); if (r.rec) return r.rec;
        if (ctl.stopped) return this.stopped(turn, st, q);
        warn = `<p class="ch-warn">Deep research didn't answer (${esc(r.error)}), so here is the closest I've got from our data.</p>`;
      }
      const faq = docs.find(d => d.faq);
      const qt = tok(eq), hay = new Set(tok(docs.map(d => `${d.t} ${d.s}`).join(' ')));
      const cover = qt.length ? qt.filter(w => hay.has(w) || (w.length > 4 && [...hay].some(x => x.startsWith(w.slice(0, -1))))).length / qt.length : 0;
      const offerKey = DEV && !BE?.endpoint && !LLM.key();
      const keyHint = offerKey ? `<p class="ch-hint">For questions outside the portfolio data, <a href="#" data-a="settings" data-adv="1">add a model key</a> and the assistant answers with this context.</p>` : '';
      const intro = cover >= 0.75 && !aboutView ? '<p>Here is what we have on that in the portal:</p>' : `<p>I don't have a direct answer in our data, but this is the closest I've got:</p>`;
      const html = warn + (docs.length ? (faq ? faq.html : `${intro}<ul>${docs.map((d, i) => `<li><b>${esc(sources[sIdx[i]].label)}</b> <span class="ch-ref" data-src="${sIdx[i]}">${sIdx[i] + 1}</span> — ${esc(clip(terms(d.s), 180))}</li>`).join('')}</ul>${cover < 0.75 ? keyHint : ''}`) : `<p>I couldn't find that in the portal's datasets.${offerKey ? ' Try one of these, or <a href="#" data-a="settings" data-adv="1">add a model key</a> for open questions.' : ' Try one of these.'}</p>`);
      const rec = { kind: 'retrieval', q, eq: eq !== q ? eq : undefined, note: fu?.from, html, links: sources.filter(s => s.href).slice(0, 3).map(s => link(s.href, s.label)), followups: uniq(this.persona.suggestions).filter(s => !sameQ(s, q) && !sameQ(s, eq)).slice(0, docs.length ? 2 : 3), sources: docs.length ? sources : [], engine: GROUNDED() };
      await st.settle();
      if (ctl.stopped) return this.stopped(turn, st, q);
      this.prepare(body, rec); rec.meta = st.finish(rec.sources.length, 'Answered', rec.engine, groundedTip());
      await this.present(turn, rec, ctl, st.t0);
      this.ctx = { q: eq, intent: null, co: coOf(eq) || this.ctx?.co || (COS[this.id] ? this.id : null), st: stateOf(eq) };
      return rec;
    } catch (e) {
      console.warn('chat failed', e);
      const rec = { kind: 'error', q, html: '<p>Something went wrong with that answer. Please try again.</p>', links: [], followups: [], sources: [] };
      this.prepare(body, rec); rec.meta = st.finish(0, 'Failed'); if (this.opts?.hostedOnly) { st.el.hidden = true; rec.meta = null; } this.renderAfter(turn, rec); return rec;
    } finally { TRACK = null; ACTIVE = prev; this.ctl = null; this.msgs.setAttribute('aria-busy', 'false'); this.setBusy(false); }
  }
  /** Serve a precomputed Claude deep dive (data/answers) with its own sources and a dated badge. */
  async deepDive(q, eq, fu, turn, st, pre, ctl) {
    TRACK = null; st.push('Opening a prepared answer');
    const sources = (pre.sources || []).map(x => {
      const key = x.dataset ? srcKey(x.dataset) : null; const known = key && SRC[key];
      const base = known ? srcOf(key) : { key: null, label: terms(x.name), desc: '', href: null, kind: 'dataset', at: Date.now() };
      return { ...base, label: base.label || terms(x.name), kind: 'dataset', asOf: x.as_of ? String(x.as_of).slice(0, 10) : base.asOf || AS_OF_DEFAULT };
    });
    const when = pre.generated_at ? Fmt.date(String(pre.generated_at).slice(0, 10)) : '';
    const engine = PREPARED, tip = `Prepared in advance by ${modelName(pre.model || MODEL_DEFAULT)} from the portfolio data${when ? ` on ${when}` : ''}`;
    const rec = { kind: 'deep', q, eq: eq !== q ? eq : undefined, note: fu?.from, html: pre.html, links: sources.filter(s => s.href).slice(0, 3).map(s => link(s.href, s.label)), followups: uniq(this.persona.suggestions).filter(s => !sameQ(s, q) && !sameQ(s, eq) && !sameQ(s, pre.question)).slice(0, 3), sources, engine, model: pre.model || null };
    await st.settle();
    if (ctl.stopped) return this.stopped(turn, st, q);
    this.prepare(turn.querySelector('.ch-answer'), rec); rec.meta = st.finish(rec.sources.length, 'Answered', engine, tip);
    await this.present(turn, rec, ctl, st.t0);
    this.ctx = { q: eq, intent: null, co: coOf(eq) || this.ctx?.co || (COS[this.id] ? this.id : null), st: stateOf(eq) };
    return rec;
  }
  stopped(turn, st, q) { const rec = { kind: 'stopped', q, html: '<p class="ch-stopped">Stopped before answering.</p>', links: [], followups: [], sources: [] }; this.prepare(turn.querySelector('.ch-answer'), rec); rec.meta = st.finish(0, 'Stopped'); this.renderAfter(turn, rec); return rec; }
  docSource(d) {
    const m = /^(.+?) · insight$/.exec(d.t || '');
    if (m) { const s = srcOf(m[1].trim().replace(/\s+/g, '_')); return { ...s, kind: 'insight', desc: clip(terms(String(d.s || '').split(/(?<=[.;])\s/)[0]), 170), href: d.href || s.href }; }
    return { key: null, label: d.t, desc: clip(terms(d.s), 170), href: d.href || null, kind: d.faq ? 'faq' : 'page' };
  }
  /** Put the answer HTML in place, humanize identifiers, number citations; links become page sources when nothing else was read. */
  prepare(body, rec) {
    body.innerHTML = rec.html; polishAnswer(body, rec.sources);
    if (!rec.sources.length) for (const l of linksOf(rec.links).slice(0, 2)) rec.sources.push({ key: null, label: l.label, desc: l.href.includes('app.html') ? 'Portal view with the full table, map and sources' : 'Page with the full plan and its sources', href: l.href, kind: 'page' });
    rec.html = body.innerHTML;
  }
  async present(turn, rec, ctl, t0) {
    this.msgs.setAttribute('aria-busy', 'true'); turn.classList.add('ch-streaming');
    const body = turn.querySelector('.ch-answer'); const cut = await reveal(body, ctl);
    turn.classList.remove('ch-streaming');
    if (cut) { body.insertAdjacentHTML('beforeend', '<p class="ch-stopped">Stopped.</p>'); rec.html = body.innerHTML; rec.meta = { ...rec.meta, label: 'Stopped', elapsed: t0 ? (now() - t0) / 1000 : rec.meta?.elapsed || 0 }; Status.render(turn.querySelector('.ch-status'), rec.meta); }
    this.renderAfter(turn, rec); this.msgs.setAttribute('aria-busy', 'false');
  }
  /** Stream an open question from Claude, hosted (via: 'hosted') or with the visitor's key (via: 'key'), grounded on retrieved docs. */
  async claude(q, turn, st, docs, sources, sIdx, ctl, via, view = null, voice = false) {
    const body = turn.querySelector('.ch-answer'); const isHosted = via === 'hosted';
    let model = isHosted ? (BE.model || MODEL_DEFAULT) : LLM.model();
    let srv = false;   // true once the hosted assistant sends its own numbered sources
    const refOf = n => srv ? (n >= 1 && n <= sources.length ? n - 1 : null) : (n >= 1 && n <= sIdx.length ? sIdx[n - 1] : null);
    const hist = this.history.slice(0, -1).map(h => ({ role: h.role, content: h.text }));
    st.push(this.opts?.hostedOnly ? "Reading this role's apps" : isHosted && !docs.length ? 'Searching the knowledge base' : docs.length ? `Researching with ${docs.length} source${docs.length === 1 ? '' : 's'} from the portfolio data` : 'Researching');
    let stream, started = false, gap = false; const think = new Think(turn); const cards = [];
    if (isHosted) {
      // The page behind a docked assistant goes first: the server numbers it [1] and labels it as the page the visitor is on.
      stream = BE.chat({ persona: this.id, messages: hist, question: q, mode: voice ? 'voice' : 'chat', workspace: this.workspaceOf(), context: [...(view ? [{ title: view.title, text: view.text, href: view.href }] : []), ...docs.map((d, i) => ({ title: sources[sIdx[i]]?.label || d.t, text: terms(d.s), href: d.href || '' }))], onEvent: ev => {
        if (ev.type === 'meta' && ev.model) { if (ev.fallback) st.push('Switching to a backup model'); model = ev.model; }
        else if (ev.type === 'done' && ev.model) model = ev.model;
        else if (ev.type === 'sources' && Array.isArray(ev.sources)) { srv = true; sources.length = 0; for (const s of ev.sources) sources.push(srvSource(s)); }
        else if (ev.type === 'status' && ev.text) { if (started) gap = true; else { st.push(String(ev.text)); think.step(String(ev.text)); } }   // a step after the text began: what follows is a new paragraph
        else if (ev.type === 'thinking' && ev.text && !started) think.text(String(ev.text));
        else if (ev.type === 'card' && ev.id) { if (started) gap = true; const i = cards.findIndex(c => c.id === ev.id); if (i < 0) cards.push(ev); else cards[i] = ev; this.paintCard(turn, ev); }
      } });
    } else {
      const ctxText = docs.map((d, i) => `[${i + 1}] ${sources[sIdx[i]]?.label || d.t}: ${terms(d.s)}`).join('\n');
      const sys = `You are ${this.persona.name}, ${this.id === 'portal' ? "the assistant inside the operating system of ATL Partners (a private-equity firm in New York investing in aerospace, national security, transportation and logistics; companies: Aero Accessories, Arrive Logistics, Trident Solutions, SkyMark + Rampmaster, SKY Leasing)" : `an assistant embedded in the website of ${this.persona.name.replace(/ (assistant|desk|advisor|concierge|helper)$/i, '')}`}. Answer briefly in markdown (headings of six words or fewer, bullets, bold numbers). Ground every claim in the numbered context below and cite it inline as [1], [2]; if the context does not cover it, say so and point to the most relevant portal view. Say "growth plan" rather than "playbook", and "portfolio company" rather than "platform" for a sponsor's company ("platform" is fine for software). Never print dataset identifiers or underscores; use the plain-English names in the context. Write dates in words (Oct 6, 2026). No greetings or addressing anyone by name. Label estimates "est." and tool data "sample". Today is ${new Date().toDateString()}.\n\nCONTEXT:\n${ctxText}${view ? `\n\nON SCREEN (the page the visitor is looking at; answer questions about "this" or "what I'm seeing" from it, without a citation number):\n${view.text}` : ''}`;
      stream = LLM.stream(sys, hist, q);
    }
    const caret = document.createElement('span'); caret.className = 'ch-caret'; caret.setAttribute('aria-hidden', 'true');
    let acc = '', err = ''; this.msgs.setAttribute('aria-busy', 'true'); turn.classList.add('ch-streaming');
    try {
      for await (let t of stream) {
        if (!started) { started = true; think.close(); st.push('Writing the answer'); if (voice && !this.hearing) Voice.begin(this); }
        // Text that resumes after a tool step starts a new paragraph, unless the server already sent the break.
        if (gap) { gap = false; if (acc && !/\n[ \t]*\n[ \t]*$/.test(acc) && !/^[ \t]*\n[ \t]*\n/.test(t)) t = (/\n[ \t]*$/.test(acc) ? '\n' : '\n\n') + t.replace(/^[ \t]+/, ''); }
        acc += t; body.innerHTML = mdLite(terms(acc), refOf); (body.lastElementChild || body).appendChild(caret);
        if (voice && Voice.owner === this) Voice.feed(t);   // spoken sentence by sentence as it arrives
        if (ctl.stopped) break;
      }
    } catch (e) { err = e?.message || String(e); }
    if (voice && Voice.owner === this) { if (ctl.stopped) Voice.cancel(); else Voice.end(); }
    caret.remove(); turn.classList.remove('ch-streaming'); think.close();
    if (!acc) { body.innerHTML = ''; this.msgs.setAttribute('aria-busy', 'false'); return { error: ctl.stopped ? 'Stopped.' : err || 'No answer came back. Try again.' }; }
    const engine = isHosted ? hostedLabel(model) : keyLabel(model);
    const rec = { kind: 'claude', via, q, html: mdLite(terms(acc), refOf) + (ctl.stopped ? '<p class="ch-stopped">Stopped.</p>' : '') + (err && !ctl.stopped ? `<p class="ch-warn">${esc(err)}</p>` : ''), links: [], followups: [], sources, model, engine, think: think.record(), ...(voice ? { voice: 'hosted' } : {}), ...(cards.length ? { cards } : {}) };
    this.prepare(body, rec);
    // Related links and the Open button come from the sources the answer cites (in the order it cites them); the chip row lists
    // cited sources first (renderAfter). An answer with no [n] marks (every spoken answer) keeps the top three sources, except in the
    // company agent, where an uncited search hit is never offered as a link.
    const cited = uniq([...body.querySelectorAll('.ch-ref')].map(r => Number(r.dataset.src)).filter(i => Number.isInteger(i) && sources[i]));
    if (cited.length || this.opts?.hostedOnly) { rec.cited = cited; rec.links = cited.map(i => sources[i]).filter(s => s.href).slice(0, 3).map(s => link(s.href, s.label)); }
    else rec.links = sources.filter(s => s.href).slice(0, 3).map(s => link(s.href, s.label));
    rec.meta = st.finish(rec.sources.length, ctl.stopped ? 'Stopped' : 'Answered', this.opts?.engine === false ? '' : engine, claudeTip(model));
    this.renderAfter(turn, rec); this.msgs.setAttribute('aria-busy', 'false');
    this.ctx = { q, intent: null, co: coOf(q) || this.ctx?.co || null, st: stateOf(q) };
    return { rec };
  }
  /** "Expand with Claude": a short hosted synthesis grounded on a grounded answer's text and its citations. */
  async synth(turn, rec, btn) {
    if (this.busy || !hosted() || rec.synth) return;
    const box = turn.querySelector('.ch-synth'); if (!box) return;
    const S = rec.sources || []; let model = BE.model || MODEL_DEFAULT;
    box.hidden = false; box.innerHTML = this.synthHead(model) + '<div class="ch-synth-body"><p class="ch-synth-wait"><span class="ch-spin" aria-hidden="true"></span>Expanding on this answer and its sources…</p></div>';
    const out = box.querySelector('.ch-synth-body'); btn.disabled = true; btn.setAttribute('aria-busy', 'true');
    this.setBusy(true); const ctl = this.ctl = { stopped: false }; this.msgs.setAttribute('aria-busy', 'true');
    const question = rec.eq || rec.q || '';
    const context = [{ title: `Grounded answer to: ${question}`, text: plain(rec.html).slice(0, 6000), href: '' }, ...S.slice(0, 14).map(s => ({ title: s.label, text: `${s.desc || s.label} (${kindText(s)}, ${asOfText(s)})`, href: s.href || '' }))];
    const ask = `Synthesize the grounded answer in source [1] to the question "${question}" in 4 to 6 sentences for an ATL Partners partner: lead with the decision it supports, then the two or three numbers that matter most (label estimates est.), then the biggest caveat or open question. Use only the sources and cite them inline as [n].`;
    const refOf = k => (k >= 2 && k - 2 < S.length ? k - 2 : null);
    const caret = document.createElement('span'); caret.className = 'ch-caret'; caret.setAttribute('aria-hidden', 'true');
    let acc = '', err = '';
    try {
      for await (const t of BE.chat({ persona: this.id, messages: [], context, question: ask, retrieve: false, workspace: this.workspaceOf(), onEvent: ev => { if (ev.type === 'meta' && ev.model) model = ev.model; } })) {
        acc += t; out.innerHTML = mdLite(terms(acc), refOf); (out.lastElementChild || out).appendChild(caret);
        if (ctl.stopped) break;
      }
    } catch (e) { err = e?.message || String(e); }
    finally { caret.remove(); this.ctl = null; this.setBusy(false); this.msgs.setAttribute('aria-busy', 'false'); btn.removeAttribute('aria-busy'); }
    if (!acc) {
      out.innerHTML = ctl.stopped ? '<p class="ch-stopped">Stopped before the synthesis started.</p>' : `<p class="ch-warn">${esc(err || 'Nothing came back.')} The answer above still stands.</p>`;
      btn.disabled = false; return;
    }
    out.innerHTML = mdLite(terms(acc), refOf) + (ctl.stopped ? '<p class="ch-stopped">Stopped.</p>' : '') + (err && !ctl.stopped ? `<p class="ch-warn">${esc(err)}</p>` : '');
    box.querySelector('.ch-synth-h').outerHTML = this.synthHead(model);
    rec.synth = { html: out.innerHTML, model }; btn.remove();
    if (this.thread) { const i = [...this.msgs.querySelectorAll('.ch-turn.bot')].indexOf(turn); const bots = this.thread.turns.filter(t => t.role === 'assistant'); if (bots[i]?.rec) { bots[i].rec.synth = rec.synth; this.persistThread(); } }
  }
  synthHead(model) { return `<div class="ch-synth-h" title="${esc(claudeTip(model))}">${I.spark}<span>Deeper research</span></div>`; }
  citeHTML(s, i) { const tag = s.href ? 'a' : 'span'; return `<${tag} class="ch-cite" data-src="${i}" ${s.href ? `href="${esc(s.href)}"` : 'tabindex="0"'} aria-label="Source ${i + 1}: ${esc(s.label)}"><span class="n">${i + 1}</span><span class="t">${esc(s.label)}</span></${tag}>`; }
  fbKey(rec) { return hash(`${this.id}|${rec.q}|${String(rec.html).slice(0, 400)}`); }
  renderAfter(turn, rec) {
    turn._rec = rec;
    // An answer that records what it cites (rec.cited) opens only a cited page, and its chips show cited sources first. Each chip keeps
    // its source's own number, so it still matches the [n] in the text.
    const S = rec.sources || [], C = Array.isArray(rec.cited) ? new Set(rec.cited) : null;
    const first = linksOf(rec.links)[0]?.href || (C ? null : S.find(s => s.href)?.href);
    const order = S.map((_, i) => i); if (C) order.sort((a, b) => (C.has(b) - C.has(a)) || a - b);
    const fb = lsGet(FB_LS, {})[this.fbKey(rec)]?.v;
    const cites = S.length ? `<div class="ch-cites">${order.slice(0, S.length > 6 ? 5 : 6).map(i => this.citeHTML(S[i], i)).join('')}${S.length > 6 ? `<button type="button" class="ch-cite more" data-a="sources" aria-label="Show all ${S.length} sources">+${S.length - 5} more</button>` : ''}</div>` : '';
    const details = S.length ? `<details class="ch-sources"><summary>${I.db}<span>Sources</span><span class="ch-count">${S.length}</span>${I.chev}</summary><ol>${S.map((s, i) => `<li><span class="n">${i + 1}</span><div><div class="t">${s.href ? `<a href="${esc(s.href)}" data-src="${i}">${esc(s.label)}</a>` : esc(s.label)}</div>${s.desc ? `<div class="d">${esc(s.desc)}</div>` : ''}<div class="m">${esc(kindText(s))} · ${esc(asOfText(s))}</div></div></li>`).join('')}</ol></details>` : '';
    const links = rec.links?.length ? `<div class="ch-links">${rec.links.join('')}</div>` : '';
    const speak = 'speechSynthesis' in window ? `<button type="button" data-act="speak" aria-pressed="false" aria-label="Read aloud" data-tip="Read aloud">${I.speak}</button>` : '';
    const actions = rec.kind === 'static' ? '' : `<div class="ch-actions" role="toolbar" aria-label="Answer actions"><button type="button" data-act="copy" aria-label="Copy answer" data-tip="Copy">${I.copy}</button><button type="button" data-act="regen" aria-label="Regenerate answer" data-tip="Regenerate">${I.regen}</button>${speak}${first ? `<a data-act="open" href="${esc(first)}" aria-label="${/app\.html/.test(first) ? 'Open in portal' : 'Open page'}" data-tip="${/app\.html/.test(first) ? 'Open in portal' : 'Open page'}">${I.open}</a>` : ''}<span class="ch-act-sep" aria-hidden="true"></span><button type="button" data-act="good" aria-pressed="${fb === 'good'}" aria-label="Good answer" data-tip="Good answer">${I.up}</button><button type="button" data-act="bad" aria-pressed="${fb === 'bad'}" aria-label="Bad answer" data-tip="Bad answer">${I.down}</button>${this.canSynth(rec) ? this.synthBtnHTML() : ''}</div>`;
    const fus = uniq(rec.followups || []).filter(f => !sameQ(f, rec.q) && !sameQ(f, rec.eq));
    const fu = fus.length ? `<div class="ch-follow"><div class="ch-follow-h">Related</div>${fus.map(f => `<button type="button" class="ch-fu" data-prompt="${esc(f)}"><span>${esc(f)}</span>${I.plus}</button>`).join('')}</div>` : '';
    // Pages with cards (the company agent): citations and sources sit right under the answer, the cards follow, then the actions.
    const tail = turn.querySelector('.ch-tail');
    const quiet = rec.kind === 'error' && this.opts?.hostedOnly;   // an unanswered question gets no copy, regenerate or rating buttons
    if (tail) { turn.querySelector('.ch-after').innerHTML = cites + details; tail.innerHTML = links + (quiet ? '' : actions) + fu; }
    else turn.querySelector('.ch-after').innerHTML = cites + details + links + actions + fu;
    this.msgs.querySelectorAll('.ch-turn.bot.last').forEach(t => t !== turn && t.classList.remove('last')); turn.classList.add('last');
    this.updateJump();
  }
  /** Backwards-compatible: append a static assistant message. */
  bot(html, links = [], silent = false, followups = []) {
    this.msgs.querySelector('.ch-empty')?.remove();
    const turn = this.botShell(); this.msgs.appendChild(turn);
    const rec = { kind: 'static', html, links, followups, sources: [] }; this.prepare(turn.querySelector('.ch-answer'), rec); this.renderAfter(turn, rec);
    if (!silent) this.history.push({ role: 'assistant', html, text: plain(html) });
    return turn;
  }

  /* ── message actions ── */
  async act(btn, e) {
    const turn = btn.closest('.ch-turn'); const rec = turn?._rec; const a = btn.dataset.act; if (!rec) return;
    if (a === 'open') return;   // plain link
    e.preventDefault();
    if (a === 'copy') {
      const txt = plain(rec.html) + (rec.synth?.html ? `\n\nDeeper research\n${plain(rec.synth.html)}` : '') + (rec.sources?.length ? `\n\nSources\n${rec.sources.map((s, i) => `[${i + 1}] ${s.label}${s.href ? ` — ${s.href}` : ''}`).join('\n')}` : '');
      let ok = false; try { await navigator.clipboard.writeText(txt); ok = true; } catch { const t = document.createElement('textarea'); t.value = txt; t.style.cssText = 'position:fixed;opacity:0'; document.body.appendChild(t); t.select(); try { ok = document.execCommand('copy'); } catch { ok = false; } t.remove(); }
      btn.innerHTML = ok ? I.check : I.copy; btn.dataset.tip = ok ? 'Copied' : 'Copy failed'; btn.classList.add('tip-on');
      setTimeout(() => { btn.innerHTML = I.copy; btn.dataset.tip = 'Copy'; btn.classList.remove('tip-on'); }, 1600);
    } else if (a === 'regen') {
      if (this.busy) return;
      const q = rec.q; if (!q) return;
      this.stopSpeech(); turn.querySelector('.ch-note').hidden = true; turn.querySelectorAll('.ch-after').forEach(x => { x.innerHTML = ''; }); turn.querySelector('.ch-answer').innerHTML = ''; const sy = turn.querySelector('.ch-synth'); if (sy) { sy.hidden = true; sy.innerHTML = ''; }
      const bl = turn.querySelector('.ch-blocks'); if (bl) { bl.innerHTML = ''; bl.hidden = true; }
      const isLast = turn === [...this.msgs.querySelectorAll('.ch-turn.bot')].at(-1);
      if (isLast && this.history.at(-1)?.role === 'assistant') this.history.pop();
      const r = await this.answer(q, turn);
      if (r && isLast) this.history.push({ role: 'assistant', html: r.html, text: plain(r.html) });
      if (r && this.thread) { const i = [...this.msgs.querySelectorAll('.ch-turn.bot')].indexOf(turn); const bots = this.thread.turns.filter(t => t.role === 'assistant'); if (bots[i]) bots[i].rec = r; this.persistThread(); }
    } else if (a === 'speak') {
      const ss = window.speechSynthesis; if (!ss) return;
      if (btn.getAttribute('aria-pressed') === 'true') { this.stopSpeech(); return; }
      Voice.hush(); this.stopSpeech();   // never speak with a microphone open: the page would hear itself
      const u = new SpeechSynthesisUtterance(plain(rec.html).replace(/^- /gm, '').replace(/\t/g, ', ').slice(0, 4000)); u.lang = 'en-US';
      u.onend = u.onerror = () => { btn.setAttribute('aria-pressed', 'false'); btn.dataset.tip = 'Read aloud'; };
      btn.setAttribute('aria-pressed', 'true'); btn.dataset.tip = 'Stop reading'; this.speaking = btn; ss.speak(u);
    } else if (a === 'synth') {
      await this.synth(turn, rec, btn);
    } else if (a === 'good' || a === 'bad') {
      const all = lsGet(FB_LS, {}); const k = this.fbKey(rec); const on = btn.getAttribute('aria-pressed') !== 'true';
      if (on) all[k] = { v: a, q: rec.q, persona: this.id, at: new Date().toISOString() }; else delete all[k];
      lsSet(FB_LS, all);
      if (on && stored()) BE.feedback({ thread_id: this.thread?.id || null, message_id: k, rating: a === 'good' ? 1 : -1, question: rec.q || '', answer_excerpt: plain(rec.html).slice(0, 1000) }).catch(err => console.debug('feedback kept on this device only', err?.message || err));
      turn.querySelectorAll('[data-act="good"],[data-act="bad"]').forEach(b => b.setAttribute('aria-pressed', String(on && b.dataset.act === a)));
      btn.dataset.tip = on ? (stored() ? 'Thanks — feedback saved' : 'Thanks — saved on this device') : (a === 'good' ? 'Good answer' : 'Bad answer'); btn.classList.add('tip-on'); setTimeout(() => { btn.classList.remove('tip-on'); btn.dataset.tip = a === 'good' ? 'Good answer' : 'Bad answer'; }, 1600);
    }
  }
  stopSpeech() { if (Voice.owner === this) Voice.cancel(); try { if (this.speaking) { window.speechSynthesis?.cancel(); this.speaking.setAttribute('aria-pressed', 'false'); this.speaking = null; } } catch { /* no speech */ } }

  /* ── citations hover card ── */
  bindPopover() {
    const show = el => {
      const s = el.closest('.ch-turn')?._rec?.sources?.[+el.dataset.src]; if (!s) return;
      clearTimeout(this._popT);
      if (!this.pop) { this.pop = document.createElement('div'); this.pop.className = 'ch ch-pop'; this.pop.setAttribute('role', 'tooltip'); this.pop.id = `ch-pop-${Math.random().toString(36).slice(2, 8)}`; this.pop.addEventListener('mouseenter', () => clearTimeout(this._popT)); this.pop.addEventListener('mouseleave', () => this.hidePop(120)); document.body.appendChild(this.pop); this.applyTheme(); }
      this.pop.style.setProperty('--ch-accent', this.persona.color || '#2b5ea7');
      let host = ''; try { host = s.href ? (new URL(s.href).origin === location.origin ? (s.href.includes('app.html') ? 'Opens in the portal' : 'Opens on this site') : new URL(s.href).hostname.replace(/^www\./, '')) : ''; } catch { host = ''; }
      this.pop.innerHTML = `<div class="ch-pop-k"><span class="n">${+el.dataset.src + 1}</span>${esc(kindText(s))} · ${esc(asOfText(s))}</div><div class="ch-pop-t">${esc(s.label)}</div>${s.desc ? `<div class="ch-pop-d">${esc(s.desc)}</div>` : ''}${host ? `<div class="ch-pop-l">${esc(host)} ${I.open}</div>` : ''}`;
      el.setAttribute('aria-describedby', this.pop.id);
      this.pop.hidden = false; this.pop.classList.add('on');
      const r = el.getBoundingClientRect(), pw = Math.min(320, innerWidth - 24), ph = this.pop.offsetHeight;
      this.pop.style.width = pw + 'px';
      this.pop.style.left = Math.max(12, Math.min(innerWidth - pw - 12, r.left + r.width / 2 - pw / 2)) + 'px';
      this.pop.style.top = (r.top > ph + 16 ? r.top - ph - 8 : r.bottom + 8) + 'px';
    };
    const hide = e => { if (e.relatedTarget && this.pop?.contains(e.relatedTarget)) return; this.hidePop(140); };
    this.root.addEventListener('mouseover', e => { const el = e.target.closest?.('[data-src]'); if (el && this.root.contains(el)) show(el); });
    this.root.addEventListener('mouseout', e => { if (e.target.closest?.('[data-src]')) hide(e); });
    this.root.addEventListener('focusin', e => { const el = e.target.closest?.('[data-src]'); if (el) show(el); });
    this.root.addEventListener('focusout', e => { if (e.target.closest?.('[data-src]')) this.hidePop(0); });
  }
  hidePop(ms = 0) { clearTimeout(this._popT); this._popT = setTimeout(() => { if (this.pop) { this.pop.classList.remove('on'); this.pop.hidden = true; } }, ms); }

  /* ── events ── */
  onClick(e) {
    const t = e.target.closest('[data-a],[data-prompt],[data-act],[data-thread],[data-del-thread],[data-persona],.ch-launch'); if (!t || !this.root.contains(t)) return;
    if (t.classList.contains('ch-launch')) { this.togglePanel(true); return; }
    if (t.dataset.prompt != null) { e.preventDefault(); this.ask(t.dataset.prompt); return; }
    if (t.dataset.act) { this.act(t, e); return; }
    if (t.dataset.thread) { this.openThread(t.dataset.thread); return; }
    if (t.dataset.delThread) { this.deleteThread(t.dataset.delThread); return; }
    if (t.dataset.persona) { this.setPersona(t.dataset.persona); this.root.classList.remove('ch-side-open'); return; }
    const a = t.dataset.a; if (a === 'expand') return;
    e.preventDefault();
    if (a === 'close') this.togglePanel(false);
    else if (a === 'new') this.newChat();
    else if (a === 'settings') this.settings(t, t.dataset.adv === '1');
    else if (a === 'jump') this.msgs.scrollTo({ top: this.msgs.scrollHeight, behavior: reduced() ? 'auto' : 'smooth' });
    else if (a === 'steps') { const ol = t.parentElement?.querySelector('.ch-steps'); if (!ol) return; ol.hidden = !ol.hidden; t.setAttribute('aria-expanded', String(!ol.hidden)); }
    else if (a === 'sources') { const d = t.closest('.ch-after')?.querySelector('.ch-sources'); if (d) { d.open = true; d.querySelector('summary')?.focus(); } }
    else if (a === 'theme') {   // the assistant's own button sets the one site-wide theme
      const t = this.isDark() ? 'light' : 'dark', F = (window.ATLFrame || window.BSPFrame);
      if (F && typeof F.setTheme === 'function') F.setTheme(t);
      else { document.documentElement.dataset.sysTheme = t; try { localStorage.setItem(THEME_KEY, t); } catch { /* storage blocked */ } }
      this.applyTheme();
    }
    else if (a === 'menu') this.root.classList.toggle('ch-side-open');
    else if (a === 'voice-stop') { Voice.cancel(); this.voiceUI(); }
    else if (a === 'voice-mute') { const on = !Voice.muted(); Voice.setMuted(on); if (!on) Voice.unlock(); }
  }
  onKey(e) {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'k' && this.mode !== 'full') { e.preventDefault(); this.focus(); return; }
    if (e.key === 'Escape' && !e.target.matches?.('textarea')) { if (this.hearing) this.listenStop(false); else if (Voice.owner === this && Voice.pending) Voice.cancel(); else if (this.busy) this.stop(); else if (this.mode === 'floating' && this.open) this.togglePanel(false); }
  }
  updateJump() { const j = this.root.querySelector('.ch-jump'); if (!j) return; const m = this.msgs; j.hidden = !(m.scrollHeight - m.scrollTop - m.clientHeight > 240); }

  /* ── threads (full assistant) ── */
  threads() { const t = lsGet(TH_LS, []); return Array.isArray(t) ? t : []; }
  saveTurn(q, rec) {
    if (this.mode !== 'full') return;
    if (!this.thread) this.thread = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), title: q.length > 72 ? q.slice(0, 70) + '…' : q, persona: this.id, created: Date.now(), turns: [] };
    this.thread.turns.push({ role: 'user', q }, { role: 'assistant', rec: { ...rec, go: undefined } });
    this.persistThread();
  }
  persistThread() {
    if (!this.thread) return; this.thread.updated = Date.now(); this.thread.ctx = this.ctx; this.thread.persona = this.id;
    let list = this.threads().filter(t => t.id !== this.thread.id); list.unshift(this.thread); list = list.slice(0, 30);
    while (list.length && !lsSet(TH_LS, list)) list = list.slice(0, Math.floor(list.length / 2));
    this.renderThreads(); this.syncThread(this.thread);
  }
  /** Mirror a saved chat to the backend (D1) when storage is live; the browser copy stays the source of truth. */
  syncThread(t) {
    if (!t || !stored()) return;
    const messages = t.turns.slice(-40).map(x => x.role === 'user' ? { role: 'user', content: String(x.q || '').slice(0, 2000) } : { role: 'assistant', content: plain(x.rec?.html || '').slice(0, 2500), kind: x.rec?.kind || null, engine: x.rec?.engine || null, sources: (x.rec?.sources || []).slice(0, 10).map(s => s.label), synth: x.rec?.synth ? plain(x.rec.synth.html).slice(0, 1500) : undefined });
    clearTimeout(this._syncT);
    this._syncT = setTimeout(() => BE.saveThread({ thread_id: t.id, persona: t.persona || this.id, title: t.title, messages_json: messages }).catch(e => console.debug('thread kept in this browser only', e?.message || e)), 400);
  }
  renderThreads() {
    const box = this.root.querySelector('.ch-threads'); if (!box) return; const list = this.threads();
    box.innerHTML = list.length ? list.map(t => { const p = PERSONAS[t.persona] || SITE_BASE[t.persona]; return `<div class="ch-th${this.thread?.id === t.id ? ' on' : ''}"><button type="button" class="ch-th-b" data-thread="${esc(t.id)}" ${this.thread?.id === t.id ? 'aria-current="true"' : ''}><span class="ch-th-t">${esc(t.title)}</span><span class="ch-th-m">${esc(p?.initials === 'BS' ? 'Portfolio' : p?.short || (p?.name || '').split(' ')[0] || 'Chat')} · ${ago(t.updated || t.created)}</span></button><button type="button" class="ch-th-x" data-del-thread="${esc(t.id)}" aria-label="Delete chat: ${esc(t.title)}" data-tip="Delete">${I.trash}</button></div>`; }).join('') : `<p class="ch-th-empty">Your chats appear here. ${esc(this.threadNote())}</p>`;
  }
  openThread(id) {
    const t = this.threads().find(x => x.id === id); if (!t) return;
    if (this.busy) this.stop(); this.listenStop(false); this.stopSpeech(); this.hidePop();   // an open microphone must not send what it hears into another chat
    if (t.persona !== this.id) this.setPersona(t.persona, { fresh: false });
    this.thread = t; this.history = []; this.prompts = []; this.msgs.innerHTML = '';
    for (const x of t.turns) {
      if (x.role === 'user') { this.msgs.appendChild(this.userTurn(x.q)); this.history.push({ role: 'user', html: esc(x.q), text: x.q }); this.prompts.push(x.q); this.lastQ = x.q; continue; }
      const turn = this.botShell(); this.msgs.appendChild(turn); const rec = x.rec || {};
      if (rec.note) this.note(turn, { from: rec.note, q: rec.eq || rec.q });
      Status.render(turn.querySelector('.ch-status'), rec.meta); Think.render(turn, rec.think);
      turn.querySelector('.ch-answer').innerHTML = rec.html || ''; turn.querySelectorAll('.ch-answer .ch-badge').forEach(b => { if (/^\s*est\.?\s*$/i.test(b.textContent)) b.classList.add('ch-est'); }); rec.sources ||= [];
      for (const c of rec.cards || []) this.paintCard(turn, c);
      if (rec.synth?.html) { const sy = turn.querySelector('.ch-synth'); sy.hidden = false; sy.innerHTML = this.synthHead(rec.synth.model) + `<div class="ch-synth-body">${rec.synth.html}</div>`; }
      this.renderAfter(turn, rec);
      this.history.push({ role: 'assistant', html: rec.html, text: plain(rec.html || '') });
    }
    this.ctx = t.ctx || null; this.renderThreads(); this.updateExpand(); this.root.classList.remove('ch-side-open');
    this.msgs.scrollTop = this.msgs.scrollHeight; this.updateJump(); this.focus();
  }
  deleteThread(id) { lsSet(TH_LS, this.threads().filter(t => t.id !== id)); if (this.thread?.id === id) this.newChat(); else this.renderThreads(); }

  /* ── settings ── */
  /** The gear: a plain "About this assistant" note for visitors. The key/model dialog opens only with ?dev=1,
      never for visitors, even when the hosted backend is down. */
  async settings(trigger, advanced = false) {
    await backend();
    if (DEV) return this.advancedSettings(trigger);
    return this.about(trigger);
  }
  modal(trigger, html, label) {
    const back = trigger || document.activeElement;
    this.root.ownerDocument.querySelectorAll('.ch-modal').forEach(x => x.remove());
    const m = document.createElement('div'); m.className = `ch ch-modal ${this.isDark() ? 'ch-dark' : ''}`; m.style.setProperty('--ch-accent', this.persona.color || '#2b5ea7');
    m.innerHTML = `<div class="ch-card" role="dialog" aria-modal="true" aria-labelledby="${label}">${html}</div>`;
    document.body.appendChild(m);
    const close = () => { m.remove(); this.refreshChrome(); const t = back?.isConnected ? back : this.root.querySelector('.ch-engine') || this.root.querySelector('textarea'); try { t?.focus?.(); } catch { /* gone */ } };
    m.addEventListener('click', e => { if (e.target === m) close(); });
    m.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } if (e.key === 'Tab') { const f = [...m.querySelectorAll('input,select,button')]; const i = f.indexOf(document.activeElement); if (e.shiftKey && i <= 0) { e.preventDefault(); f.at(-1).focus(); } else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); } } });
    return { m, close };
  }
  about(trigger) {
    const live = hosted();
    const adv = '';   // visitors never see the key dialog; owners open it with ?dev=1
    const { m, close } = this.modal(trigger, `<div class="ch-card-h"><h3 id="ch-about-h">About this assistant</h3><button type="button" class="ch-ib-b" data-x="close" aria-label="Close">${I.x}</button></div>
<p>ATL Partners OS answers questions about the firm and its five companies. Questions about the portfolio are answered straight from the data behind this site, and every answer lists its sources.</p>
<p>${live ? 'Open questions, and the <b>Go deeper</b> button, get a research pass: the assistant searches the library, reads the sources, runs the acquisition model when a price matters, and shows its thinking.' : 'Open questions get the closest material from the site, with links to the full pages.'}</p>
${BE?.logs ? '<p class="ch-muted">Questions and answers are kept, without names or addresses, to improve the assistant.</p>' : ''}
<div class="row">${adv}<span class="ch-sp"></span><button type="button" class="btn pri" data-x="close">Done</button></div>`, 'ch-about-h');
    m.querySelectorAll('[data-x]').forEach(b => { b.onclick = () => { if (b.dataset.x === 'advanced') { m.remove(); this.advancedSettings(trigger); } else close(); }; });
    m.querySelector('.btn.pri')?.focus();
  }
  advancedSettings(trigger) {
    const { m, close } = this.modal(trigger, `<div class="ch-card-h"><h3 id="ch-set-h">Advanced settings</h3><button type="button" class="ch-ib-b" data-x="cancel" aria-label="Close settings">${I.x}</button></div><p>${hosted() ? `The hosted research assistant (${esc(modelName(BE.model || MODEL_DEFAULT))}) answers open questions and can expand answers. No key needed; a personal key is used only if the hosted service is down.` : 'Answers from the portfolio data need no key. Add an Anthropic key for open questions. It stays in this browser and goes only to Anthropic.'}</p><label for="ch-key">Anthropic key</label><input type="password" id="ch-key" placeholder="sk-ant-…" autocomplete="off" value="${esc(LLM.key())}"><label for="ch-model">Model</label><select id="ch-model">${Object.keys(MODEL_NAMES).map(x => `<option value="${x}" ${LLM.model() === x ? 'selected' : ''}>${MODEL_NAMES[x]}</option>`).join('')}</select><label for="ch-mode">When to use your key</label><select id="ch-mode"><option value="fallback" ${!LLM.always() ? 'selected' : ''}>Only when the portfolio data has no answer</option><option value="always" ${LLM.always() ? 'selected' : ''}>Always (with the portfolio data as context)</option></select><div class="row"><button type="button" class="btn" data-x="clear">Remove key</button><span class="ch-sp"></span><button type="button" class="btn" data-x="cancel">Cancel</button><button type="button" class="btn pri" data-x="save">Save</button></div>`, 'ch-set-h');
    m.querySelectorAll('[data-x]').forEach(b => { b.onclick = () => { const x = b.dataset.x; try { if (x === 'save') { localStorage.setItem(KEY_LS, $('#ch-key', m).value.trim()); localStorage.setItem(MODEL_LS, $('#ch-model', m).value); localStorage.setItem(MODE_LS, $('#ch-mode', m).value); } if (x === 'clear') localStorage.removeItem(KEY_LS); } catch { /* storage blocked */ } close(); }; });
    $('#ch-key', m).focus();
  }
}
window.ATLChat = window.BSPChat = Chat;
