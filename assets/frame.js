/* ═══════════════════════════════════════════════════════════════════════════
   ATL Partners OS · global frame (frame.js), carried over from Broad Sky OS
   One top bar (brand, "Viewing as" switch, Ask, theme), one page bar (the page's
   own sub-nav, with the breadcrumb and the concept tag folded in), one footer,
   one Ask button and one copy safety net for every page. Styles live in
   assets/system.css. Spec: UNIFIED.md and the OS build spec, section 4.

   Usage (any depth; links are computed from this file's own URL):
     <script type="module">
       import { Frame } from '../../assets/frame.js?v=20261209m';
       Frame.mount({ co: 'aa', persona: 'aa' });          // a company page
     </script>
     Frame.mount({ variant: 'app' });                      // app.html
     Frame.mount({ variant: 'minimal', theme: 'dark' });   // a full-bleed stage

   Embedded: any page opened with ?embed=1 in its address (the shell shows it in an iframe, modules/embed.js) is drawn
   with variant 'embed' whatever the page asked for: no top bar, footer, crumb row, concept tag, page sub-bar or
   floating Ask button, and <html data-embed>. A link that leaves the page opens in the top window. Pages need no change.

   Options (all optional):
     active   'home'|'agent'|'connect'|'concepts'|'os'|'playbooks'  (auto from URL; 'os' and 'playbooks' mark Concepts)
     co       'aa'|'ar'|'tr'|'sk'|'sl'         company accent + crumb  (auto from URL)
     persona  chat persona for the Ask button      (default: co, else 'portal')
     theme    'light'|'dark'                       fallback when the visitor has no saved choice (default 'light').
                                                    The visitor's choice (localStorage 'atl-theme', set by the top-bar
                                                    theme button on every page) always wins, except on a 'minimal'
                                                    page that passes theme: 'dark' (the 3D map stage), which stays dark.
     variant  'default'|'app'|'minimal'|'embed'    (app: strip above the console, no page links (the side menu has them);
                                                    minimal: transparent, no footer; embed: nothing drawn, set by ?embed=1)
     banner   true|false                           concept tag in the page bar (default: true on concept pages under redesigns/<company>/)
     crumb    false | [{ label, href? }, …]        (default: auto for pages under redesigns/). On a page with a
                                                    sub-nav (.sys-subnav) the parent shows before its title; otherwise
                                                    the crumb is its own row.
     crumbAside  short text at the right of the crumb row, e.g. 'Concept · Oct 2026'
     cta      { label, href }                      small primary button in the top bar
     nav      { <nav id>: href | { href?, label? } }   per-page override of primary links. An href
                                                    with a '#/' route on this page is marked current while
                                                    location.hash is on that route (kept in sync on hashchange).
     viewAs   true|false                           the "Viewing as" switch (default true; never in embed)
     footer   true|false                           (default true, false for app/minimal)
     hotkey   'mod+k'|'mod+j'|false                (default 'mod+k'; 'mod+j' for variant 'app',
                                                    where ⌘K already opens the portal search)
     chat     an existing Chat widget instance the Ask button should open
     humanize true|'observe'|false                 (default 'observe': one pass now, then on DOM changes)

   Returns { top, footer, root, page, nav, variant, embed, openChat, humanize, setTheme, getTheme, toggleTheme, setChat,
   setAsk, setAskState }. In the embed variant setAsk and setAskState do nothing.
     setAsk(fn)          fn or null. While a function is set, the Ask button and the Ask hotkey call fn() instead of opening
                         the assistant; null restores that and removes aria-expanded from the Ask button.
     setAskState(open)   aria-expanded="true|false" on the Ask button (for a page whose handler opens its own panel).
   ═══════════════════════════════════════════════════════════════════════════ */

import { Session } from './session.js?v=20261209m';

/* The site lives at atlpartners-agent.vercel.app. Older addresses (GitHub Pages and the earlier Vercel name) forward there, keeping the page, query and view. */
export const HOME = 'https://atlpartners-agent.vercel.app/';
if (['syedr64.github.io', 'atlpartners-desk.vercel.app'].includes(location.hostname)) location.replace(HOME + location.pathname.replace(/^\/(ATLPartners_Intelligence_Portal\/?)?/, '') + location.search + location.hash);

const SELF = new URL(import.meta.url);
const ROOT = new URL('../', SELF).href;                 // site root from any page depth
const VER = SELF.searchParams.get('v');
const QV = VER ? `?v=${encodeURIComponent(VER)}` : '';
const AUTHOR = 'Syed Rahman';
/** The product name: the one wordmark for the top bar, the mobile sheet and the footer (UNIFIED.md §0). */
export const PRODUCT = 'ATL Partners OS';
/** The shell's own address: the brand and "Home" lead here. */
const APP = 'app.html';
const APP_HOME = 'app.html#/home/overview';
const EMBED = (() => { try { return new URLSearchParams(location.search).get('embed') === '1'; } catch { return false; } })();
const IS_MAC = /mac|iphone|ipad|ipod/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || navigator.userAgent);

export const COMPANIES = {
  aa: { name: 'Aero Accessories', short: 'Aero Accessories', slug: 'aero-accessories', tool: 'tools/aero-accessories.html' },
  ar: { name: 'Arrive Logistics', short: 'Arrive', slug: 'arrive-logistics', tool: 'tools/arrive-logistics.html' },
  tr: { name: 'Trident Solutions', short: 'Trident', slug: 'trident-solutions', tool: 'tools/trident-solutions.html' },
  sk: { name: 'SkyMark + Rampmaster', short: 'SkyMark', slug: 'skymark-rampmaster', tool: 'tools/skymark-rampmaster.html' },
  sl: { name: 'SKY Leasing', short: 'SKY Leasing', slug: 'sky-leasing', tool: 'tools/sky-leasing.html' },
};
const CO_ORDER = ['aa', 'ar', 'tr', 'sk', 'sl'];
const VIEW_ORDER = ['atl', 'aa', 'ar', 'tr', 'sk', 'sl'];   // the "Viewing as" sheet: the firm, then the companies in the shell menu's order

/** The four page links on standalone pages. Inside the shell (variant 'app') the side menu carries them instead. */
export const NAV = [
  { id: 'home',     label: 'Home',        href: 'app.html#/home/overview' },
  { id: 'agent',    label: 'Agent',       href: 'app.html#/home/agent' },
  { id: 'connect',  label: 'Connections', href: 'app.html#/connect/overview' },
];
/** Pages under these old top-bar entries now mark Concepts. */
const NAV_PARENT = { os: 'concepts', playbooks: 'concepts' };

export const BANNER_TEXT = `A concept by ${AUTHOR} for ATL Partners, not the firm's official website.`;
export const DISCLAIMER = 'Not an official ATL Partners or portfolio-company website.';

const PAGE_LABELS = { 'index.html': 'Concepts', 'growth-plan.html': 'Growth plan', 'nationwide.html': 'Nationwide plan', 'ads.html': 'Growth marketing', 'voice-ai.html': '24/7 Voice AI', 'ai-agents.html': 'AI agents plan' };
const OS_FILES = new Set();
const PLAYBOOK_FILES = new Set(['growth-plan.html', 'nationwide.html', 'ads.html', 'voice-ai.html', 'ai-agents.html']);

const MARK = `<span class="sys-brand-logo"><img src="${ROOT}atl_logo.png" alt="" width="34" height="28"></span>`;
const EXT = '<svg class="sys-ext" viewBox="0 0 12 12" aria-hidden="true" focusable="false"><path d="M4 2.5h5.5V8M9.3 2.7 2.5 9.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
/** Resolve a root-relative href ('app.html', 'redesigns/#os', '#briefing' = landing anchor) to an absolute URL. */
const url = href => {
  if (!href) return '';
  if (/^[a-z]+:|^\/\//i.test(href)) return href;
  if (href.startsWith('#')) return ROOT + href;       // '#briefing' → landing page anchor
  return new URL(href, ROOT).href;
};

/* ── page detection ───────────────────────────────────────────────────────── */
function where() {
  const href = location.href.split('#')[0].split('?')[0];
  const rel = href.startsWith(ROOT) ? href.slice(ROOT.length) : location.pathname.replace(/^\/+/, '');
  const parts = rel.split('/').filter(Boolean);
  const file = rel.endsWith('/') || !parts.length ? 'index.html' : parts[parts.length - 1];
  let active = 'home', co = null;
  if (parts[0] === 'redesigns') {
    const slugCo = CO_ORDER.find(k => COMPANIES[k].slug === parts[1]);
    if (slugCo) co = slugCo;
    if (OS_FILES.has(file)) active = 'os';
    else if (PLAYBOOK_FILES.has(file)) active = 'playbooks';
    else active = 'concepts';
  } else if (file === 'app.html' || file === 'theater.html') active = 'portal';
  else if (file === 'agent.html') active = 'agent';
  else if (parts[0] === 'briefing') active = 'briefing';
  return { rel, parts, file, active, co, concept: parts[0] === 'redesigns' && !!co };
}

function autoCrumb(w) {
  if (w.parts[0] !== 'redesigns' || w.parts.length < 2) return null;
  const items = [{ label: 'Home', href: APP_HOME }];
  if (!w.co) {               // redesigns/voice-ai.html, redesigns/ai-agents.html
    items.push({ label: 'Concepts', href: 'redesigns/' }, { label: PAGE_LABELS[w.file] || 'Page' });
    return items;
  }
  const c = COMPANIES[w.co];
  items.push({ label: 'Concepts', href: 'redesigns/' });
  const label = OS_FILES.has(w.file) ? c.os : (PAGE_LABELS[w.file] || 'Page');
  if (w.file === 'index.html') items.push({ label: c.short, co: w.co });
  else items.push({ label: c.short, co: w.co, href: `redesigns/${c.slug}/` }, { label });
  return items;
}

/* ── markup ───────────────────────────────────────────────────────────────── */
function topHTML(o) {
  const link = n => `<a data-nav="${esc(n.id)}" href="${esc(url(n.href))}"${n.external ? ' rel="noopener" target="_blank"' : ''}${n.id === o.active ? ' aria-current="page"' : ''}>${esc(n.label)}${n.external ? EXT : ''}</a>`;
  const links = o.nav.map(link).join('');
  const keyName = o.hotkey ? `${IS_MAC ? '⌘' : 'Ctrl '}${o.hotkey.split('+').pop().toUpperCase()}` : '';
  const cta = o.cta ? `<a class="sys-btn sys-btn--primary sys-btn--sm sys-top-cta" href="${esc(url(o.cta.href))}">${esc(o.cta.label)}</a>` : '';
  const menu = o.nav.length || o.cta;
  return `<div class="sys-top-in">
    <a class="sys-brand" href="${esc(url(APP))}" aria-label="${esc(PRODUCT)}, home">${MARK}<span class="sys-brand-name">${esc(PRODUCT)}</span></a>
    ${o.viewAs ? viewAsHTML() : ''}
    ${o.nav.length ? `<nav class="sys-nav" aria-label="Primary">${links}</nav>` : ''}
    <div class="sys-top-actions">
      <button class="sys-ask" type="button" data-sys-ask aria-label="Ask the assistant${o.hotkey ? ` (${IS_MAC ? 'Command' : 'Control'} ${o.hotkey.split('+').pop().toUpperCase()})` : ''}"${keyName ? ` title="Ask the assistant (${keyName})"` : ''}><span class="sys-dot" aria-hidden="true"></span>Ask</button>
      ${o.themeToggle ? `<button class="sys-btn sys-btn--ghost sys-btn--sm sys-btn--icon sys-theme" type="button" data-sys-theme-toggle aria-label="Switch to dark theme" title="Switch to dark theme"></button>` : ''}
      ${cta}
      ${menu ? `<button class="sys-menu" type="button" aria-label="Open menu" aria-expanded="false" aria-controls="sys-sheet"><span></span><span></span></button>` : ''}
    </div>
    ${menu ? `<div class="sys-sheet" id="sys-sheet" aria-label="${esc(PRODUCT)} menu" hidden>${links}${o.cta ? `<a class="sys-btn sys-btn--primary" href="${esc(url(o.cta.href))}">${esc(o.cta.label)}</a>` : ''}</div>` : ''}
  </div>`;
}

/* ── "Viewing as" switch (OS build spec 4.2) ──────────────────────────────────
   Closed: a short path right after the brand, "/ ● Organisation / Role ⌄", and while a role other than the default is in
   view a quiet "Back to <default>" (in the sheet's header when the bar has no room for it). Open: a sheet under the top
   bar that maps every role at once, the firm then the companies, one column per organisation and one row per tier; on a
   phone a stacked list. Choosing a role calls Session.setRole (assets/session.js), which keeps the choice, writes ?role=
   into the address and tells every listener (the shell redraws its menu and home). Navigation, not security: the words
   are always "Viewing as". */
const SVG = (d, w = 1.6) => `<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
const CHEV = '<svg class="sys-viewas-chev" viewBox="0 0 12 12" aria-hidden="true" focusable="false"><path d="m3 4.5 3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const BACK_ICON = SVG('M9.5 4 5.5 8l4 4'), CLOSE_ICON = SVG('m4 4 8 8M12 4l-8 8');
const FIND_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/></svg>';
/** The map's rows: a level reads as its tier (firm and company leadership are both Leadership). */
const TIER = { firm_leadership: 'Leadership', firm_team: 'Team', co_leadership: 'Leadership', co_office: 'Office', co_field: 'Field' };
/** The organisation's display name: the firm reads "ATL Partners"; a company reads its catalogue name. */
function orgName(id) {
  if (!id || id === 'atl') return 'ATL Partners';
  const o = Session.orgs().find(x => x.id === id);
  return (o && o.name) || (COMPANIES[id] && COMPANIES[id].short) || id;
}
const backHTML = () => `<button class="sys-btn sys-btn--ghost sys-btn--sm sys-viewas-back" type="button" data-sys-viewas-back hidden>${BACK_ICON}<span></span></button>`;
function viewAsHTML() {
  return `<div class="sys-viewas" data-sys-viewas>
      <span class="sys-viewas-slash sys-viewas-slash--lead" aria-hidden="true">/</span>
      <button class="sys-viewas-btn" type="button" aria-haspopup="dialog" aria-expanded="false" aria-controls="sys-viewas-pop">
        <span class="sys-viewas-org"><span class="sys-dot" aria-hidden="true"></span><span class="sys-viewas-org-t"></span></span>
        <span class="sys-viewas-slash" aria-hidden="true">/</span>
        <span class="sys-viewas-title"></span>${CHEV}
      </button>
      ${backHTML()}
    </div>`;
}
function bindViewAs(top) {
  const box = top.querySelector('[data-sys-viewas]');
  if (!box) return;
  const inner = top.querySelector('.sys-top-in'), btn = box.querySelector('.sys-viewas-btn');
  const org = box.querySelector('.sys-viewas-org'), orgT = box.querySelector('.sys-viewas-org-t'), titleEl = box.querySelector('.sys-viewas-title');
  const barBack = box.querySelector('[data-sys-viewas-back]');
  // the sheet and its dimmed layer sit beside the bar, not in it (the bar's backdrop filter would hold a fixed child)
  const scrim = document.createElement('div');
  scrim.className = 'sys-viewas-scrim'; scrim.hidden = true;
  const pop = document.createElement('div');
  pop.className = 'sys-viewas-pop'; pop.id = 'sys-viewas-pop'; pop.hidden = true;
  pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-modal', 'true'); pop.setAttribute('aria-labelledby', 'sys-viewas-h');
  pop.innerHTML = `<div class="sys-viewas-head">
      <h2 class="sys-card-title" id="sys-viewas-h">Viewing as</h2>
      <div class="sys-viewas-tools">
        ${backHTML()}
        <label class="sys-viewas-find"><span class="sys-vh">Find a role</span>${FIND_ICON}<input class="sys-input" type="search" placeholder="Find a role" autocomplete="off" spellcheck="false"></label>
        <button class="sys-btn sys-btn--ghost sys-btn--sm sys-btn--icon" type="button" data-sys-viewas-close aria-label="Close">${CLOSE_ICON}</button>
      </div>
    </div>
    <p class="sys-viewas-none sys-muted sys-vh" role="status"></p>
    <div class="sys-viewas-scroll"></div>`;
  top.after(scrim, pop);
  const find = pop.querySelector('input'), closeBtn = pop.querySelector('[data-sys-viewas-close]'), sheetBack = pop.querySelector('[data-sys-viewas-back]');
  const body = pop.querySelector('.sys-viewas-scroll'), said = pop.querySelector('.sys-viewas-none');
  const listMode = matchMedia('(max-width: 720px)'), reduce = matchMedia('(prefers-reduced-motion: reduce)');

  /* the model: organisations in order (the firm, then the companies), each with one band of roles per level */
  let cols = [], order = [], fit = 0;
  const model = () => {
    const roles = Session.roles(), levels = Session.levels(), ids = VIEW_ORDER;
    for (const r of roles) if (!ids.includes(r.org || 'atl')) ids.push(r.org);
    cols = ids.map(id => {
      const firm = id === 'atl', lv = levels.filter(l => l.id.startsWith(firm ? 'firm_' : 'co_'));
      const mine = roles.filter(r => (r.org || 'atl') === id);
      return { id, firm, name: orgName(id), tiers: lv.map(l => TIER[l.id] || l.name), bands: lv.map(l => mine.filter(r => r.level === l.id)) };
    }).filter(c => c.bands.some(b => b.length));
    cols.forEach((c, i) => { c.i = i; c.flat = c.bands.flat(); });
    order = cols.flatMap(c => c.flat);
  };
  const roleBtn = (r, c, cur) => `<button type="button" class="sys-viewas-role" data-role="${esc(r.id)}" data-ci="${c.i}" tabindex="-1" aria-label="${esc(r.title)}, ${esc(c.name)}"${r.id === cur ? ' aria-current="true"' : ''}><span>${esc(r.title)}</span></button>`;
  /* the map: one grid so the rows of both blocks share a baseline; each column is a display:contents group */
  const mapHTML = cur => {
    const firm = cols.filter(c => c.firm), cos = cols.filter(c => !c.firm), F = firm.length, C = cos.length;
    const rows = Math.max(1, ...cols.map(c => c.bands.length)), cs = F ? F + 3 : 1;   // cs: the companies' label column
    const lab = (t, gc, i) => `<div class="sys-viewas-lab" style="grid-column:${gc};grid-row:${i + 3}" aria-hidden="true"><span>${esc(t)}</span></div>`;
    const col = (c, gc) => `<div class="sys-viewas-col" role="group" aria-label="${esc(c.name)}" data-co="${esc(c.id)}">
        <div class="sys-viewas-colhead" style="grid-column:${gc};grid-row:2" aria-hidden="true"><span class="sys-dot"></span><span>${esc(c.name)}</span></div>
        ${c.bands.map((b, i) => `<div class="sys-viewas-cell${c.firm ? ' sys-viewas-cell--firm' : ''}" style="grid-column:${gc};grid-row:${i + 3}">${b.map(r => roleBtn(r, c, cur)).join('')}</div>`).join('')}
      </div>`;
    const tpl = `${F ? `max-content repeat(${F},minmax(max-content,1fr)) 1px ` : ''}max-content repeat(${C},minmax(max-content,1fr))`;
    return `<div class="sys-viewas-map" style="grid-template-columns:${tpl};grid-template-rows:repeat(${rows + 2},auto)">
      ${F ? `<p class="sys-viewas-blk" style="grid-column:1/${F + 2};grid-row:1">Firm</p>
        <div class="sys-viewas-cap" style="grid-column:1;grid-row:2" aria-hidden="true"></div>
        ${firm[0].tiers.map((t, i) => lab(t, 1, i)).join('')}${firm.map((c, i) => col(c, i + 2)).join('')}
        <div class="sys-viewas-sep" style="grid-column:${F + 2};grid-row:2/-1" aria-hidden="true"></div>` : ''}
      ${C ? `<p class="sys-viewas-blk" style="grid-column:${cs}/-1;grid-row:1">Portfolio companies</p>
        <div class="sys-viewas-cap" style="grid-column:${cs};grid-row:2" aria-hidden="true"></div>
        ${cos[0].tiers.map((t, i) => lab(t, cs, i)).join('')}${cos.map((c, i) => col(c, cs + 1 + i)).join('')}` : ''}
    </div>`;
  };
  /* phones: one section per organisation, its tiers as small headings */
  const listHTML = cur => cols.map(c => `<section class="sys-viewas-sec" role="group" aria-labelledby="sys-viewas-o-${esc(c.id)}" data-co="${esc(c.id)}">
      <h3 class="sys-viewas-sec-h" id="sys-viewas-o-${esc(c.id)}"><span class="sys-dot" aria-hidden="true"></span>${esc(c.name)}</h3>
      ${c.bands.map((b, i) => b.length ? `<p class="sys-viewas-tier">${esc(c.tiers[i])}</p><div class="sys-viewas-tier-roles">${b.map(r => roleBtn(r, c, cur)).join('')}</div>` : '').join('')}
    </section>`).join('');

  const btns = () => [...body.querySelectorAll('.sys-viewas-role')];
  const btnFor = id => id ? body.querySelector(`.sys-viewas-role[data-role="${CSS.escape(id)}"]`) : null;
  const rove = b => { for (const x of body.querySelectorAll('.sys-viewas-role[tabindex="0"]')) x.tabIndex = -1; if (b) b.tabIndex = 0; };
  const focusRole = (b, opening) => {
    if (!b) return;
    rove(b); b.focus({ preventScroll: true });
    b.scrollIntoView({ block: opening && listMode.matches ? 'center' : 'nearest', inline: 'nearest', behavior: reduce.matches || opening ? 'auto' : 'smooth' });
  };
  const levelName = id => (Session.levels().find(l => l.id === id) || {}).name || '';
  const hay = r => [r.title, orgName(r.org), (Session.orgs().find(o => o.id === r.org) || {}).name, (COMPANIES[r.org] || {}).name, levelName(r.level), TIER[r.level], r.dept].filter(Boolean).join(' ').toLowerCase();
  /** Dims the roles the search leaves out; returns the matches in map order (none when the field is empty). */
  const applySearch = () => {
    const words = find.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hits = words.length ? order.filter(r => { const h = hay(r); return words.every(w => h.includes(w)); }) : null, set = hits && new Set(hits.map(r => r.id));
    for (const b of btns()) b.classList.toggle('is-dim', !!set && !set.has(b.dataset.role));
    // one status line: the count for a screen reader while roles match, "No role matches." on screen when none does
    const n = hits ? hits.length : -1, say = n < 0 ? '' : n === 0 ? 'No role matches.' : `${n} role${n === 1 ? ' matches' : 's match'}`;
    if (said.textContent !== say) said.textContent = say;
    said.classList.toggle('sys-vh', n !== 0);
    return hits || [];
  };
  const render = () => {
    model();
    const cur = Session.role().id;
    body.innerHTML = listMode.matches ? listHTML(cur) : mapHTML(cur);
    body.scrollLeft = 0; body.scrollTop = 0; body.classList.remove('is-scrolled');
    rove(btnFor(cur) || btns()[0]);
    applySearch();
  };
  const markCurrent = () => {
    const cur = Session.role().id;
    for (const b of btns()) b.dataset.role === cur ? b.setAttribute('aria-current', 'true') : b.removeAttribute('aria-current');
    if (!pop.contains(document.activeElement)) rove(btnFor(cur));
  };
  body.addEventListener('scroll', () => body.classList.toggle('is-scrolled', body.scrollLeft > 4), { passive: true });

  /* the path, the Back button and how much of the path the bar has room for */
  const defRole = () => Session.roles().find(r => r.id === Session.DEFAULT_ROLE);
  const paintBack = () => {
    const d = defRole(), show = !!d && Session.role().id !== d.id;
    for (const b of [barBack, sheetBack]) b.lastElementChild.textContent = d ? `Back to ${d.title}` : '';
    barBack.hidden = !show || fit > 0;
    sheetBack.hidden = !show || fit === 0;
  };
  // narrowing order: Back moves into the sheet, then the organisation's name and its slash go (the dot stays), then the
  // role title ellipses. Measured, so it holds for every variant of the bar and every length of name.
  const over = el => el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 1;
  const tight = () => inner.scrollWidth > inner.clientWidth + 1 || over(titleEl) || over(orgT);
  const setFit = n => { fit = n; box.dataset.fit = String(n); paintBack(); };
  const refit = () => { setFit(0); if (tight()) setFit(1); if (tight()) setFit(2); };
  const paintLabel = () => {
    const r = Session.role(), name = orgName(r.org);
    org.dataset.co = r.org || 'atl';
    orgT.textContent = name; titleEl.textContent = r.title;
    btn.setAttribute('aria-label', `Viewing as ${r.title}, ${name}. Change`);
    btn.title = `${r.title} · ${name}`;
    box.dataset.level = r.level;
    refit();
  };

  /* open and close */
  const isOpen = () => !pop.hidden;
  const open = () => {
    if (isOpen()) return;
    top.querySelector('.sys-menu[aria-expanded="true"]')?.click();   // one sheet at a time
    find.value = '';
    render(); paintBack();
    pop.hidden = false; scrim.hidden = false;
    pop.classList.remove('is-in'); void pop.offsetWidth; pop.classList.add('is-in');
    btn.setAttribute('aria-expanded', 'true');
    focusRole(btnFor(Session.role().id) || btns()[0], true);
  };
  const close = (refocus = true) => {
    if (!isOpen()) return;
    pop.hidden = true; scrim.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    if (refocus) btn.focus();
  };
  const choose = id => {
    if (id && id !== Session.role().id) Session.setRole(id);
    close(true);
  };
  const back = fromSheet => { Session.setRole(Session.DEFAULT_ROLE); if (fromSheet) close(true); else btn.focus(); };

  /* arrows: Up and Down within a column across its rows; Left and Right to the next column, the same row (or the nearest
     row that has a role), the nearest place in it. On a phone the list is one column. */
  const nextFrom = (b, key) => {
    const all = btns();
    if (key === 'Home') return all[0];
    if (key === 'End') return all[all.length - 1];
    if (listMode.matches) {
      const i = all.indexOf(b);
      if (key === 'ArrowDown') return all[Math.min(all.length - 1, i + 1)];
      if (key === 'ArrowUp') return all[Math.max(0, i - 1)];
      return null;
    }
    const c = cols[Number(b.dataset.ci)], id = b.dataset.role;
    if (!c) return null;
    if (key === 'ArrowDown' || key === 'ArrowUp') {
      const j = c.flat.findIndex(r => r.id === id) + (key === 'ArrowDown' ? 1 : -1);
      return j >= 0 && j < c.flat.length ? btnFor(c.flat[j].id) : null;
    }
    const n = cols[c.i + (key === 'ArrowRight' ? 1 : -1)];
    if (!n) return null;
    const band = c.bands.findIndex(bd => bd.some(r => r.id === id)), pos = c.bands[band].findIndex(r => r.id === id);
    const near = n.bands.map((bd, x) => x).filter(x => n.bands[x].length).sort((a, z) => Math.abs(a - band) - Math.abs(z - band) || a - z);
    if (!near.length) return null;
    const nb = n.bands[near[0]], k = near[0] === band ? Math.min(pos, nb.length - 1) : (near[0] < band ? nb.length - 1 : 0);
    return btnFor(nb[k].id);
  };
  pop.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
    if (e.key === 'Tab') {   // focus stays in the sheet: Back (when it is here), search, close, the role in view
      const stops = [sheetBack, find, closeBtn, body.querySelector('.sys-viewas-role[tabindex="0"]') || btns()[0]].filter(x => x && !x.hidden);
      const i = stops.indexOf(document.activeElement);
      e.preventDefault();
      stops[(i + (e.shiftKey ? -1 : 1) + stops.length) % stops.length].focus();
      return;
    }
    if (e.target === find) {
      if (e.key === 'Enter') { e.preventDefault(); const m = applySearch(); if (m.length) choose(m[0].id); }
      if (e.key === 'ArrowDown') { e.preventDefault(); const m = applySearch(); if (!m.length && find.value.trim()) return; focusRole(btnFor(m[0] && m[0].id) || btnFor(Session.role().id) || btns()[0]); }
      return;
    }
    const b = e.target.closest && e.target.closest('.sys-viewas-role');
    if (!b) return;
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) { e.preventDefault(); focusRole(nextFrom(b, e.key)); return; }
    if (e.key.length === 1 && e.key !== ' ' && !e.metaKey && !e.ctrlKey && !e.altKey) {   // typing a letter searches
      e.preventDefault();
      find.focus(); find.value += e.key; applySearch();
    }
  });
  pop.addEventListener('focusin', e => { const b = e.target.closest && e.target.closest('.sys-viewas-role'); if (b) rove(b); });
  pop.addEventListener('click', e => { const b = e.target.closest('.sys-viewas-role'); if (b) choose(b.dataset.role); });
  find.addEventListener('input', applySearch);
  closeBtn.addEventListener('click', () => close(true));
  scrim.addEventListener('click', () => close(true));
  sheetBack.addEventListener('click', () => back(true));
  barBack.addEventListener('click', () => back(false));
  btn.addEventListener('click', () => { isOpen() ? close(true) : open(); });   // open puts focus on the role in view
  btn.addEventListener('keydown', e => { if (e.key === 'ArrowDown' && !isOpen()) { e.preventDefault(); open(); } });
  // a press anywhere else (the rest of the bar included) closes the sheet
  document.addEventListener('pointerdown', e => { if (isOpen() && !pop.contains(e.target) && !btn.contains(e.target) && !scrim.contains(e.target)) close(false); }, true);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && isOpen()) close(true); });
  listMode.addEventListener?.('change', () => { if (isOpen()) { const had = pop.contains(document.activeElement) && document.activeElement.closest('.sys-viewas-role'); render(); if (had) focusRole(btnFor(Session.role().id), true); } });
  if ('ResizeObserver' in window) new ResizeObserver(() => refit()).observe(inner);
  document.fonts?.ready?.then(refit);
  Session.onChange((r, what) => { if (what === 'role') { paintLabel(); if (isOpen()) markCurrent(); } });
  paintLabel();
  Session.ready().then(() => { paintLabel(); if (isOpen()) { const onRole = document.activeElement?.closest?.('.sys-viewas-role'); render(); if (onRole) focusRole(btnFor(Session.role().id)); } });
}
/** The concept notice: a small tag that stays in the page bar (the full sentence is its tooltip and is read by screen readers). */
function conceptTagHTML() {
  return `<span class="sys-concept" title="${esc(BANNER_TEXT)}"><b aria-hidden="true">Concept</b><span class="sys-vh">${esc(BANNER_TEXT)}</span></span>`;
}
/** Fold the breadcrumb's parent and the concept tag into the page's own sub-nav, so the page has one bar under the top bar. */
function foldIntoSubnav(sub, items, tag) {
  const inner = sub.querySelector('.sys-subnav-in') || sub;
  const title = inner.querySelector('.sys-subnav-title');
  const parent = items && items.length > 2 ? items[items.length - 2] : null;   // nearest parent; 'Home' is the logo
  if (parent && parent.href && title && !inner.querySelector('.sys-subnav-up')) {
    const up = document.createElement('a');
    up.className = 'sys-subnav-up'; up.href = url(parent.href);
    if (parent.co) up.dataset.co = parent.co;
    up.textContent = parent.label;
    title.before(up);
    title.classList.add('sys-subnav-title--child');
  }
  if (tag && !inner.querySelector('.sys-concept')) {
    const links = inner.querySelector('.sys-subnav-links');
    const holder = document.createElement('span'); holder.innerHTML = conceptTagHTML();
    (links ? links.after.bind(links) : inner.append.bind(inner))(holder.firstElementChild);
  }
}
function crumbHTML(items, aside, tag) {
  const li = items.map((it, i) => {
    const last = i === items.length - 1;
    const co = it.co ? ` data-co="${esc(it.co)}"` : '';
    const inner = it.href && !last ? `<a href="${esc(url(it.href))}"${co}>${esc(it.label)}</a>` : `<span${co}${last ? ' aria-current="page"' : ''}>${esc(it.label)}</span>`;
    return `<li>${inner}</li>`;
  }).join('');
  return `<div class="sys-crumb-in"><ol>${li}</ol>${aside ? `<span class="sys-crumb-aside">${esc(aside)}</span>` : ''}${tag ? conceptTagHTML() : ''}</div>`;
}
/** One line under the wordmark (13 words at most), then the links, then the legal line. */
export const FOOTER_LINE = 'One operating system for ATL Partners and its five companies.';
function footerHTML() {
  const a = (href, label) => `<a href="${esc(url(href))}">${esc(label)}</a>`;
  return `<div class="sys-wrap">
    <div class="sys-footer-grid">
      <div class="sys-footer-brand">
        <a class="sys-brand" href="${esc(url(APP))}" aria-label="${esc(PRODUCT)}, home">${MARK}<span class="sys-brand-name">${esc(PRODUCT)}</span></a>
        <p>${esc(FOOTER_LINE)}</p>
      </div>
      <nav class="sys-footer-row" aria-label="Site">${NAV.map(n => a(n.href, n.label)).join('')}${a('sitemap.html', 'All pages')}</nav>
    </div>
    <div class="sys-footer-legal"><p>${esc(DISCLAIMER)}</p><p class="sys-mono">Prepared by ${AUTHOR} · December 2026</p></div>
  </div>`;
}

/* ── chat wiring ──────────────────────────────────────────────────────────── */
const state = { mounted: null, chat: null, persona: 'portal', theme: 'light', observer: null, loading: null, askFn: null };

/* ── theme: one preference for every page ─────────────────────────────────────
   html[data-sys-theme] = 'light' | 'dark', saved under localStorage 'atl-theme' (light by default). Each page's
   head applies the saved value before the stylesheets load; the top-bar button (and the portal's Theme helper,
   which calls setTheme) changes it everywhere, and other open tabs follow through the storage event. */
const THEME_KEY = 'atl-theme';
const THEME_ICON = {
  sun: '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="3"/><path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1"/></svg>',
  moon: '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M13 9.6A5.5 5.5 0 0 1 6.4 3a5.5 5.5 0 1 0 6.6 6.6z"/></svg>',
};
let themeLocked = false;
function savedTheme() { try { const v = localStorage.getItem(THEME_KEY); return v === 'dark' || v === 'light' ? v : null; } catch { return null; } }
function getTheme() { return document.documentElement.dataset.sysTheme === 'dark' ? 'dark' : 'light'; }
function paintThemeToggles() {
  const d = getTheme() === 'dark', label = d ? 'Switch to light theme' : 'Switch to dark theme';
  for (const b of document.querySelectorAll('[data-sys-theme-toggle]')) {
    b.innerHTML = d ? THEME_ICON.sun : THEME_ICON.moon; b.setAttribute('aria-label', label); b.title = label;
  }
}
function applyTheme(t) {
  t = t === 'dark' ? 'dark' : 'light';
  const h = document.documentElement;
  if (h.dataset.sysTheme !== t) h.dataset.sysTheme = t;
  if (h.hasAttribute('data-theme') && h.dataset.theme !== t) h.dataset.theme = t;   // older module CSS hooks html[data-theme]
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', t === 'dark' ? '#0a0e14' : '#fbfaf7');
  state.theme = t; paintThemeToggles();
  return t;
}
/** Set and remember the theme for every page of the site. */
function setTheme(t) {
  if (themeLocked) return getTheme();
  t = applyTheme(t);
  try { localStorage.setItem(THEME_KEY, t); } catch { /* storage blocked: this page only */ }
  return t;
}
function toggleTheme() { return setTheme(getTheme() === 'dark' ? 'light' : 'dark'); }
window.addEventListener('storage', e => { if (e.key === THEME_KEY && !themeLocked && (e.newValue === 'dark' || e.newValue === 'light')) applyTheme(e.newValue); });

async function openChat() {
  const inst = state.chat;
  if (inst && typeof inst.togglePanel === 'function') {
    if (inst.open) inst.root?.querySelector('textarea')?.focus(); else inst.togglePanel(true);
    return inst;
  }
  const panelTa = document.querySelector('.ch.ch-floating .ch-panel textarea');
  if (panelTa) { panelTa.focus(); return null; }
  const launch = document.querySelector('.ch.ch-floating .ch-launch');
  if (launch) { launch.click(); return null; }
  const inlineTa = document.querySelector('.ch.ch-inline textarea');
  if (inlineTa) {
    inlineTa.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    inlineTa.focus({ preventScroll: true });
    return null;
  }
  if (!state.loading) {
    state.loading = (async () => {
      const Chat = (window.ATLChat || window.BSPChat) || (await import(ROOT + 'assets/chat.js' + QV)).Chat;
      state.chat = Chat.mount(null, { persona: state.persona, mode: 'floating', theme: 'auto', openOnLoad: true });
      return state.chat;
    })().catch(e => { console.warn('[frame] chat unavailable', e); return null; }).finally(() => { state.loading = null; });
  }
  return state.loading;
}

/** The Ask button and hotkey: the page's own handler while one is set (setAsk), else the assistant. */
function ask() { return state.askFn ? state.askFn() : openChat(); }
function bindHotkey(spec) {
  if (!spec) return;
  const key = spec.split('+').pop().toLowerCase();
  document.addEventListener('keydown', e => {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== key) return;
    e.preventDefault();
    ask();
  });
}

/* ── copy safety net ──────────────────────────────────────────────────────── */
/** Readable names for dataset files and other identifiers that leak into copy. */
export const LABELS = {
  // ATL datasets (data/)
  atl: 'ATL tool data', firm: 'ATL firm facts', manifest: 'Data sources',
  tr_primes: 'Trident prime contractors',
};
const PREFIX = { aa: 'Aero Accessories', ar: 'Arrive', tr: 'Trident', sk: 'SkyMark', sl: 'SKY Leasing', atl: 'ATL' };
const UPPER = new Set(['sms', 'nws', 'pa', 'nj', 'ct', 'ri', 'ny', 'nyc', 'dc', 'ev', 'ai', 'hvac', 'rfp', 'kpi', 'ebitda', 'crm', 'api', 'id', 'usd', 'os', 'zip', 'fips', 'acs', 'mep', 'roi', 'ltv', 'cac', 'pe', 'ne', 'us', 'url']);
const RX_SNAKE = /(?<![\w@/.#:=$-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(\.(?:json|csv|geojson))?(?![\w@/-]|\.\w)/g;
const RX_ID = /(?<![\w/.#-])[[(]?(?:ra|ref|kb|vs|ag|op|tg|id)-(?:aa|ar|tr|sk|sl|atl)(?:-[a-z0-9]+)*[\])]?(?![\w/-])/g;
const RX_NULLP = /\s*\((?:null|undefined|NaN|None)\)/g;
const RX_NULLSEG = /\s*[·|,]\s*(?:null|undefined|NaN)(?=\s*(?:[·|,]|$))/g;
const RX_NAN = /\$?\bNaN\b%?/g;
const RX_ISO = /(?<![\w#/.:-])((?:19|20)\d\d)-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?(?![\w/-]|\.\d)/g;
const RX_UPSNAKE = /(?<![\w@/.#:=$-])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![\w@/-]|\.\w)/g;
const RX_SLASHSNAKE = /(?<![\w.:/@-])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*(?:\/[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*)+)(?![\w/.@-])/g;
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const RX_USDATE = /(?<![\w/.-])(1[0-2]|0?[1-9])\/(3[01]|[12]\d|0?[1-9])\/((?:19|20)\d\d)(?![\w/-])/g;
const RX_QUICK = /\b\d{1,2}\/\d{1,2}\/(?:19|20)\d\d\b|_[A-Za-z0-9]|\b(?:ra|ref|kb|vs|ag|op|tg|id)-(?:aa|ar|tr|sk|sl|atl)|null|undefined|NaN|None\)|\b(?:19|20)\d\d-(?:0[1-9]|1[0-2])\b/;
/** ISO dates in copy → words ("2026-10-06" → "Oct 6, 2026", "2025-04" → "Apr 2025"). Bid and file numbers ("IFB 2026-01", "#2027-09") and year ranges ("2011-12") are left alone. */
function isoToWords(t) {
  return t.replace(RX_ISO, (m, y, mo, d, off, str) => {
    const before = str.slice(Math.max(0, off - 12), off);
    if (/(?:#|\bNo\.?|\bIFB|\bRFP|\bRFQ|\bITB|\bBid|\bContract|\bProject|\bFile|\bDocket|\bSolicitation)\s*$/i.test(before)) return m;
    if (!d && +mo === (+y + 1) % 100) return m;
    return d ? `${MON[+mo - 1]} ${+d}, ${y}` : `${MON[+mo - 1]} ${y}`;
  });
}
const SKIP_SEL = 'code,pre,kbd,samp,script,style,textarea,input,select,option,noscript,template,svg,math,[data-raw],[contenteditable=""],[contenteditable="true"],.ch-compose';

/** Turn one identifier into words: dictionary first, then a careful split. */
export function label(id) {
  const key = String(id).replace(/\.(json|csv|geojson)$/, '');
  if (LABELS[key]) return LABELS[key];
  const bits = key.split('_').filter(Boolean);
  const words = bits.map((b, i) => (i === 0 && PREFIX[b]) ? PREFIX[b] : UPPER.has(b) ? (b === 'rfp' ? 'RFP' : b.toUpperCase()) : b);
  return keyDates(words.join(' '));
}
/** Dates split out of field keys ("cost_usd_2026_03_31" → "cost USD Mar 31, 2026"). */
export function keyDates(t) { return String(t).replace(/\b((?:19|20)\d\d) (0[1-9]|1[0-2]) (0[1-9]|[12]\d|3[01])\b/g, (m, y, mo, d) => `${MON[+mo - 1]} ${+d}, ${y}`); }
/** Clean one string of copy. Pure; safe to call from renderers before inserting text. */
export function humanizeText(s) {
  if (!s || !RX_QUICK.test(s)) return s;
  let t = s.replace(RX_NULLP, '').replace(RX_NULLSEG, '').replace(RX_NAN, '—');
  t = t.replace(RX_ID, '');
  t = t.replace(RX_SNAKE, (m, id) => label(id));
  t = t.replace(RX_UPSNAKE, m => /[A-Z]/.test(m) ? m.replace(/_+/g, ' ') : m);
  t = t.replace(RX_SLASHSNAKE, m => /_/.test(m) && /[A-Z]/.test(m) ? m.replace(/_+/g, ' ') : m);
  t = t.replace(/\b(Post|Pre)-((?:19|20)\d\d-\d\d-\d\d)\b/g, (m, w, d) => `${w === 'Post' ? 'After' : 'Before'} ${d}`);
  t = t.replace(/(?<![\w#/.:-])((?:19|20)\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\/(0[1-9]|[12]\d|3[01])\b/g, (m, y, mo, d1, d2) => `${MON[+mo - 1]} ${+d1}–${+d2}, ${y}`);
  t = isoToWords(t);
  t = t.replace(RX_USDATE, (m, mo, d, y) => `${MON[+mo - 1]} ${+d}, ${y}`);
  const bare = t.trim();
  if (/^(?:null|undefined|NaN)$/.test(bare)) return t.replace(bare, '—');
  if (t !== s) t = t.replace(/\(\s*\)|\[\s*\]/g, '').replace(/([·|])(\s*[·|])+/g, '$1').replace(/ {2,}/g, ' ').replace(/ +([,.;:)])/g, '$1');
  return t;
}
/** Walk visible text under root and rewrite identifiers / null artifacts in place. */
export function humanize(root = document.body) {
  if (!root) return 0;
  if (root.nodeType === 3) return fixText(root) ? 1 : 0;
  if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return 0;
  const el = root.nodeType === 1 ? root : null;
  if (el && el.closest(SKIP_SEL)) return 0;
  let n = 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let t = walker.nextNode(); t; t = walker.nextNode()) if (fixText(t)) n++;
  const attrs = el ? [el, ...el.querySelectorAll('[title],[aria-label],[alt]')] : [...root.querySelectorAll('[title],[aria-label],[alt]')];
  for (const a of attrs) {
    if (!a.getAttribute || a.closest(SKIP_SEL)) continue;
    for (const k of ['title', 'aria-label', 'alt']) { const v = a.getAttribute(k); if (v && RX_QUICK.test(v)) { const h = humanizeText(v); if (h !== v) { a.setAttribute(k, h); n++; } } }
  }
  return n;
}
function fixText(t) {
  const v = t.nodeValue;
  if (!v || !RX_QUICK.test(v)) return false;
  const p = t.parentElement;
  if (!p || p.closest(SKIP_SEL)) return false;
  const h = humanizeText(v);
  if (h === v) return false;
  t.nodeValue = h;
  return true;
}
function observe(root, words = true) {
  if (state.observer || !('MutationObserver' in window)) return;
  let queue = new Set(), raf = 0;
  state.observer = new MutationObserver(muts => {
    for (const m of muts) for (const node of m.addedNodes) queue.add(node);
    if (!raf) raf = requestAnimationFrame(() => {
      raf = 0; const q = queue; queue = new Set(); let scan = false;
      for (const node of q) if (node.isConnected) { if (words) humanize(node); if (node.nodeType === 1) scan = true; }
      if (scan) scrollAccess(root);
    });
  });
  state.observer.observe(root, { childList: true, subtree: true });
}

/* ── accessibility helpers ────────────────────────────────────────────────── */
const SCROLL_SEL = '.sys-table-wrap,.tbl-wrap,.ch-tbl,[data-sys-scroll]';
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([type="hidden"]),select,textarea,[tabindex]:not([tabindex="-1"]),summary,iframe';
/** A table wrap that scrolls but holds nothing focusable becomes a named, focusable region, so keyboard users can scroll it (axe: scrollable-region-focusable). */
function scrollAccess(root = document.body) {
  if (!root || !root.querySelectorAll) return;
  for (const w of root.querySelectorAll(SCROLL_SEL)) {
    const scrolls = w.scrollWidth > w.clientWidth + 1 || w.scrollHeight > w.clientHeight + 1;
    if (w.dataset.sysScrollA11y) { if (!scrolls) { w.removeAttribute('tabindex'); w.removeAttribute('role'); w.removeAttribute('aria-label'); delete w.dataset.sysScrollA11y; } continue; }
    if (!scrolls || w.hasAttribute('tabindex') || w.querySelector(FOCUSABLE)) continue;
    const cap = w.querySelector('caption')?.textContent || w.closest('.panel,.sys-card,section')?.querySelector('h1,h2,h3,h4')?.textContent || 'Table';
    w.setAttribute('tabindex', '0'); w.setAttribute('role', 'region'); w.setAttribute('aria-label', `${cap.trim().slice(0, 80)} (scrollable)`);
    w.dataset.sysScrollA11y = '1';
  }
}

/* ── sub-nav scroll-spy ───────────────────────────────────────────────────── */
function spySubnav() {
  const links = [...document.querySelectorAll('.sys-subnav-links a[href^="#"]')];
  if (!links.length || !('IntersectionObserver' in window)) return;
  const map = new Map();
  for (const a of links) { const id = decodeURIComponent(a.getAttribute('href').slice(1)); const sec = id && document.getElementById(id); if (sec) map.set(sec, a); }
  const seen = new Set();
  const io = new IntersectionObserver(entries => {
    for (const e of entries) e.isIntersecting ? seen.add(e.target) : seen.delete(e.target);
    const first = [...map.keys()].find(sec => seen.has(sec));
    for (const a of links) a.removeAttribute('aria-current');
    if (first) { const a = map.get(first); a.setAttribute('aria-current', 'location'); const box = a.parentElement; if (box && (a.offsetLeft < box.scrollLeft || a.offsetLeft + a.offsetWidth > box.scrollLeft + box.clientWidth)) box.scrollTo({ left: Math.max(0, a.offsetLeft - 16) }); }
  }, { rootMargin: '-120px 0px -55% 0px' });
  for (const sec of map.keys()) io.observe(sec);
}

/* ── primary nav: per-page overrides + hash-route current state ───────────── */
/** NAV with per-page overrides applied: { id: href } or { id: { href, label } }. */
function navFor(over) {
  if (!over || typeof over !== 'object') return NAV;
  return NAV.map(n => {
    const v = over[n.id];
    if (v == null || v === false) return n;
    const o = typeof v === 'string' ? { href: v } : v;
    return { ...n, ...o, external: o.href ? /^[a-z]+:|^\/\//i.test(o.href) && !o.href.startsWith(ROOT) : n.external };
  });
}
/** '#/route' of a nav href when it points into the current page, else null. */
function hashRoute(href) {
  try {
    const u = new URL(url(href), location.href);
    if (u.origin + u.pathname !== location.origin + location.pathname) return null;
    return /^#\//.test(u.hash) ? u.hash : null;
  } catch { return null; }
}
/** aria-current on the top bar and sheet: a hash-route link on this page wins while the hash is on it; otherwise the page's active id. */
function syncCurrent(top, nav, active) {
  const h = location.hash || '';
  const routed = nav.map(n => [n.id, hashRoute(n.href)]).filter(([, r]) => r);
  const hit = routed.find(([, r]) => { const base = r.match(/^#\/[^/?]+/)[0]; return h === base || h.startsWith(base + '/'); });   // '#/briefing/play' owns '#/briefing/…'
  const cur = hit ? hit[0] : active;
  for (const a of top.querySelectorAll('a[data-nav]')) a.dataset.nav === cur ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
}

/* ── mount ────────────────────────────────────────────────────────────────── */
function ensureCSS() {
  if ([...document.styleSheets].some(s => s.href && s.href.includes('/assets/system.css')) || document.querySelector('link[href*="assets/system.css"]')) return;
  const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = ROOT + 'assets/system.css' + QV; document.head.appendChild(l);
}

function mount(opts = {}) {
  if (state.mounted) return state.mounted;
  ensureCSS();
  const w = where();
  const variant = EMBED ? 'embed' : (opts.variant || 'default');
  if (variant === 'embed') return mountEmbed(opts, w);
  const o = {
    active: NAV_PARENT[opts.active || w.active] || opts.active || w.active,
    co: opts.co !== undefined ? opts.co : w.co,
    hotkey: opts.hotkey !== undefined ? opts.hotkey : (variant === 'app' ? 'mod+j' : 'mod+k'),
    cta: opts.cta || null,
    viewAs: opts.viewAs !== false,
  };
  // inside the shell the side menu carries the page links; standalone pages get the four
  o.nav = variant === 'app' ? [] : navFor(opts.nav);
  state.persona = opts.persona || o.co || 'portal';
  // theme: the visitor's saved choice wins; a 'minimal' page that asks for dark (the 3D map) stays dark
  themeLocked = variant === 'minimal' && opts.theme === 'dark';
  o.themeToggle = !themeLocked && opts.themeToggle !== false;
  applyTheme(themeLocked ? 'dark' : (savedTheme() || (opts.theme === 'dark' ? 'dark' : 'light')));
  if (opts.chat) state.chat = opts.chat;
  const html = document.documentElement, body = document.body;
  body.dataset.sysLayout = variant;
  if (o.co && !body.dataset.co) body.dataset.co = o.co;

  const frag = document.createDocumentFragment();
  if (!document.querySelector('.skip, .sys-skip, a[href="#main"]') && document.getElementById('main')) {
    const s = document.createElement('a'); s.className = 'sys-skip'; s.href = '#main'; s.textContent = 'Skip to content'; frag.appendChild(s);
  }
  const top = document.createElement('header');
  top.className = 'sys-top' + (variant === 'minimal' ? ' sys-top--minimal' : '');
  top.innerHTML = topHTML(o);
  frag.appendChild(top);

  // one page bar: the page's sub-nav carries the crumb's parent and the concept tag; without a sub-nav they share one crumb row
  const tag = (opts.banner !== undefined ? opts.banner : w.concept) && variant !== 'minimal';
  const items = opts.crumb === false ? null : (Array.isArray(opts.crumb) ? opts.crumb : (variant === 'default' ? autoCrumb(w) : null));
  const sub = variant === 'default' ? document.querySelector('.sys-subnav') : null;
  if (sub) foldIntoSubnav(sub, items, tag);
  else if ((items && items.length) || tag) {
    const nav = document.createElement('nav');
    nav.className = 'sys-crumb'; nav.setAttribute('aria-label', 'Breadcrumb');
    nav.innerHTML = crumbHTML(items || [], opts.crumbAside, tag);
    frag.appendChild(nav);
  }
  body.insertBefore(frag, body.firstChild);

  let footer = null;
  const wantFooter = opts.footer !== undefined ? opts.footer : variant === 'default';
  if (wantFooter) {
    footer = document.createElement('footer');
    footer.className = 'sys-footer';
    footer.innerHTML = footerHTML();
    const slot = document.querySelector('[data-sys-footer]');
    if (slot) slot.replaceWith(footer); else body.appendChild(footer);
  }

  // "Viewing as" switch
  bindViewAs(top);

  // menu sheet (pages with links only)
  const menu = top.querySelector('.sys-menu'), sheet = top.querySelector('.sys-sheet');
  if (menu && sheet) bindSheet(top, menu, sheet);

  // primary nav current state follows hash routes (e.g. app.html#/connect/overview on the shell's own page)
  if (o.nav.some(n => hashRoute(n.href))) { syncCurrent(top, o.nav, o.active); window.addEventListener('hashchange', () => syncCurrent(top, o.nav, o.active)); }

  // theme toggle
  top.querySelector('[data-sys-theme-toggle]')?.addEventListener('click', () => toggleTheme());
  paintThemeToggles();

  // ask + hotkey
  const askBtn = top.querySelector('[data-sys-ask]');
  askBtn.addEventListener('click', () => ask());
  bindHotkey(o.hotkey);
  const setAsk = fn => { state.askFn = typeof fn === 'function' ? fn : null; if (!state.askFn) askBtn.removeAttribute('aria-expanded'); };
  const setAskState = isOpen => askBtn.setAttribute('aria-expanded', String(!!isOpen));

  finishMount(body, opts);
  state.mounted = { top, banner: null, footer, root: ROOT, page: w, nav: o.nav, variant, embed: false, openChat, humanize, setTheme, getTheme, toggleTheme, setChat: inst => { state.chat = inst; }, setAsk, setAskState };
  return state.mounted;
}

/** The embedded form (?embed=1): the page's own content only. The shell around it owns the bar, the switch and Ask. */
function mountEmbed(opts, w) {
  const html = document.documentElement, body = document.body;
  html.dataset.embed = '';
  state.persona = opts.persona || w.co || 'portal';
  if (opts.chat) state.chat = opts.chat;
  applyTheme(savedTheme() || (opts.theme === 'dark' ? 'dark' : 'light'));
  body.dataset.sysLayout = 'embed';
  const co = opts.co !== undefined ? opts.co : w.co;
  if (co && !body.dataset.co) body.dataset.co = co;
  document.querySelector('[data-sys-footer]')?.remove();
  // a link that leaves this page (the shell, another page, another site) opens in the top window, never in the frame;
  // a link within the page (#section) and one that already opens a new tab keep their behaviour
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a || (a.target && a.target !== '_self') || a.hasAttribute('download')) return;
    let u; try { u = new URL(a.getAttribute('href'), location.href); } catch { return; }
    if (!/^https?:$/.test(u.protocol) || (u.origin === location.origin && u.pathname === location.pathname && u.search === location.search)) return;
    a.target = '_top';
  }, true);
  finishMount(body, opts);
  state.mounted = { top: null, banner: null, footer: null, root: ROOT, page: w, nav: [], variant: 'embed', embed: true, openChat, humanize, setTheme, getTheme, toggleTheme, setChat: inst => { state.chat = inst; }, setAsk: () => {}, setAskState: () => {} };
  return state.mounted;
}

function bindSheet(top, menu, sheet) {
  const setSheet = (open, focusFirst) => {
    sheet.hidden = !open; menu.setAttribute('aria-expanded', String(open)); menu.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
    if (open && focusFirst) sheet.querySelector('a')?.focus();
  };
  menu.addEventListener('click', e => setSheet(sheet.hidden, e.detail === 0));   // keyboard activation moves focus into the sheet
  sheet.addEventListener('click', e => { if (e.target.closest('a')) setSheet(false); });
  document.addEventListener('keydown', e => {
    if (sheet.hidden) return;
    if (e.key === 'Escape') { setSheet(false); menu.focus(); return; }
    if (e.key !== 'Tab') return;
    // focus trap while the sheet is open: the menu button and the sheet links form one loop
    const ring = [menu, ...sheet.querySelectorAll('a[href],button:not([disabled])')].filter(el => el.offsetParent !== null || el === menu);
    const i = ring.indexOf(document.activeElement);
    if (i === -1) { e.preventDefault(); ring[0].focus(); return; }
    const next = e.shiftKey ? (i === 0 ? ring.length - 1 : i - 1) : (i === ring.length - 1 ? 0 : i + 1);
    e.preventDefault(); ring[next].focus();
  });
  document.addEventListener('click', e => { if (!sheet.hidden && !top.contains(e.target)) setSheet(false); });
  matchMedia('(min-width: 961px)').addEventListener?.('change', ev => { if (ev.matches) setSheet(false); });
}

/** What every variant gets: sub-nav scroll-spy, the skip link, the copy safety net and keyboard access for scrolling tables. */
function finishMount(body, opts) {
  // page sub-nav scroll-spy
  spySubnav();

  // skip link: focus <main> without touching location.hash (hash routers such as app.html read '#main' as a route)
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href="#main"]');
    const main = a && document.getElementById('main');
    if (!main) return;
    e.preventDefault();
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1');
    main.focus({ preventScroll: true });
    main.scrollIntoView({ block: 'start', behavior: 'auto' });
  });

  // copy safety net
  const hz = opts.humanize !== undefined ? opts.humanize : 'observe';
  if (hz) { humanize(body); if (hz === 'observe') observe(body); }

  // keyboard access for scrolling table wraps (now, after late renders, and on resize)
  scrollAccess(body);
  if (!state.observer) observe(body, false);
  let rz = 0; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => scrollAccess(body), 200); });
  window.addEventListener('load', () => scrollAccess(body), { once: true });
}

export const Frame = { mount, humanize, humanizeText, label, keyDates, openChat, setTheme, getTheme, toggleTheme, COMPANIES, NAV, LABELS, BANNER_TEXT, DISCLAIMER, PRODUCT, ROOT, EMBED, Session };
window.ATLFrame = window.BSPFrame = Frame;
export default Frame;
