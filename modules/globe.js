/* Globe: the portfolio's places on a full-bleed 3D globe (assets/globe.js), steered by the map command bus
   (assets/mapcmd.js): an 'atl:map' event, MapCmd.run(cmd), a { type: 'atl:map', cmd } message from an embedded page,
   or the address (#/globe/view?tour=<id>, #/globe/view?lat=…&lon=…&label=…).
   The globe's own panel carries the company layers, the prepared tours, "Find a place" and the live layers.
   Who sees what: the firm levels see every company and every tour; a company role sees its own company's places and
   tours (Trident's federal bids have no map places); the field level sees the live layers and typed places only.
   window.ATLSite.lookup(text) finds a portfolio place by name or town and flies the globe there (the Ask panel calls it). */
import { Session } from '../assets/session.js?v=20261210a';
import { MapCmd } from '../assets/mapcmd.js?v=20261210a';
import { Theme, Data } from '../assets/core.js?v=20261210a';

const V = new URL(import.meta.url).search || '?v=20261210a';
const MAPPED = ['aa', 'sk', 'ar', 'sl'];                 // the companies whose sample records carry a place
const TOOL_AS_OF = 'Apr 2026';
const ALIAS = { 'best3-aa': 'best3' };                  // the Ask panel's per-company id for Aero's best three

/** What the role in view may see on the globe. */
function scope(role = Session.role()) {
  if (role.level === 'co_field') return { cos: [], tours: false, find: false, field: true };
  if (role.co) return { cos: MAPPED.includes(role.co) ? [role.co] : [], tours: true, find: true, co: role.co };
  return { cos: null, tours: true, find: true };
}
/** A cleaned command limited to what the role may see: the field level keeps typed places, a company role drops
    other companies' steps. Returns null when nothing is left. */
function limit(cmd, sc) {
  if (!cmd || cmd.tour) return cmd;
  let steps = cmd.steps || [], marks = cmd.marks || [];
  if (sc.field) { steps = steps.filter(s => s.kind === 'site' || s.kind === 'address'); marks = []; }
  else if (sc.co) steps = steps.filter(s => !s.co || s.co === sc.co);
  return steps.length || marks.length ? { ...cmd, steps, marks } : null;
}

async function view(ctx) {
  const { el, params, ui, app } = ctx;
  if (!document.getElementById('css-globe-screen')) {
    const l = document.createElement('link'); l.id = 'css-globe-screen'; l.rel = 'stylesheet'; l.href = `modules/globe.css${V}`; document.head.appendChild(l);
  }
  const sc = scope();
  el.innerHTML = `<div class="gx-screen"><div class="gx-host" role="presentation"></div></div>`;
  const host = el.querySelector('.gx-host');
  ui.setAsOf(`${TOOL_AS_OF} · sample`);
  ui.addSource(`<p><b>Portfolio places</b></p><p class="sys-src">Sample data from the company tools, ${TOOL_AS_OF}: repair-station targets, airports, carrier accounts and airlines. Places known only by state or country are drawn hollow.</p>`);
  ui.addSource(`<p><b>Map and live layers</b></p><p class="sys-src">Basemap OpenFreeMap (OpenStreetMap data). Live when switched on: USGS imagery, NASA night lights (2016), NOAA radar and weather alerts.</p>`);
  ui.addMethod(`<p>Each point is one record from a company tool. Tours fly through the highest-ranked records. Click a point for its figures and a link into the tool.</p><p class="sys-src">Every portfolio figure on the globe is sample data. Live layers are fetched only when switched on.</p>`);

  let g = null, gone = false, queued = null;
  const unTheme = Theme.watch(t => g?.setTheme(t));
  const tourIds = () => (g?.tours || []).map(t => t.id);
  const setHash = h => { if (location.hash !== h) history.replaceState(history.state, '', h); };

  /** Run a cleaned command; false when the role may not see it or the tour is unknown. */
  const run = raw => {
    if (!raw) return false;
    if (!g) { queued = raw; return true; }   // the globe is still loading: run it when it lands
    const cmd = limit(raw, sc); if (!cmd) return false;
    if (cmd.tour) {
      const id = ALIAS[cmd.tour] || cmd.tour;
      if (!tourIds().includes(id)) { ui.toast?.('That tour is not available for this view.'); return false; }
      g.tour(id); setHash(`#/globe/view?tour=${encodeURIComponent(id)}`);
      return true;
    }
    g.play({
      name: cmd.title,
      stops: cmd.steps.map(s => ({ lat: s.lat, lng: s.lon, zoom: s.zoom, cap: [s.label, s.sub].filter(Boolean).join(' · '), hold: s.hold_ms, co: s.co })),
      marks: cmd.marks.map(m => ({ lat: m.lat, lng: m.lon })),
    });
    if (cmd.source) ui.addSource(`<p class="sys-src">${ctx.esc(cmd.source)}</p>`);
    return true;
  };
  const onEvent = e => { const v = MapCmd.validate(e.detail); if (v.ok) run(v.cmd); };

  window.__atlGlobeOpen = true;
  window.addEventListener(MapCmd.EVENT, onEvent);

  (async () => {
    const atl = await ctx.data.research('atl');
    if (gone) return;
    if (!atl) { host.innerHTML = `<div class="gx-msg">${ui.note('The portfolio places could not load.', 'warn')}</div>`; return; }
    try {
      const { mountGlobe } = await import(`../assets/globe.js${V}`);
      if (gone) return;
      g = await mountGlobe(host, {
        data: atl, theme: Theme.get(), cos: sc.cos, tours: sc.tours, find: sc.find,
        onOpen: (co, q) => { location.hash = `#/${co}/tool?q=${encodeURIComponent(q)}`; },
      });
    } catch (e) { console.warn('[globe]', e); if (!gone) host.innerHTML = `<div class="gx-msg">${ui.note('The globe could not load.', 'warn')}</div>`; return; }
    if (gone) { g.destroy(); g = null; return; }
    window.ATLGlobe = g;
    app.index((g.tours || []).map(t => ({ label: t.name, sub: 'Globe tour · sample', href: `#/globe/view?tour=${t.id}`, kind: 'Tour', color: 'var(--sys-brand)' })));
    run(queued || MapCmd.takePending() || MapCmd.fromAddress(params));
  })();

  return () => {
    gone = true; window.__atlGlobeOpen = false;
    window.removeEventListener(MapCmd.EVENT, onEvent);
    unTheme();
    try { g?.destroy(); } catch { }
    if (window.ATLGlobe === g) window.ATLGlobe = null;
    g = null;
  };
}

/* ── the site lookup: a portfolio place by name or town, flown to on the globe ───────────────────────────────────── */
const NAME = { aa: 'Aero Accessories', sk: 'SkyMark + Rampmaster', ar: 'Arrive Logistics', sl: 'SKY Leasing' };
const KEYS = { aa: r => [r.name, r.city, r.state], sk: r => [r.code, r.name, r.city, r.state], ar: r => [r.name, r.city, r.state], sl: r => [r.name, r.iata, r.country] };
const fold = s => String(s ?? '').toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '');
const STOP = new Set(['the', 'a', 'an', 'of', 'at', 'in', 'on', 'to', 'for', 'and', 'show', 'me', 'find', 'where', 'is', 'go', 'fly', 'globe', 'map']);
/** Finds the best-matching place the role in view may see and sends the globe there. Resolves { found, label }. */
async function lookup(text) {
  const words = fold(text).split(/[^a-z0-9]+/).filter(w => w && !STOP.has(w)).slice(0, 8);
  if (!words.length) return { found: false, label: '' };
  const atl = await Data.research('atl'); if (!atl) return { found: false, label: '' };
  const sc = scope();
  let best = null;
  for (const co of sc.cos || MAPPED) (atl[co] || []).forEach(r => {
    if (!Number.isFinite(r?.lat) || !Number.isFinite(r?.lng)) return;
    const toks = KEYS[co](r).map(fold).join(' ').split(/[^a-z0-9]+/);
    const n = words.filter(w => toks.some(t => t.startsWith(w))).length;
    if (n === words.length && (!best || n > best.n || (r.rank || 0) < (best.r.rank || 0))) best = { co, r, n };
  });
  if (!best) return { found: false, label: '' };
  const { co, r } = best;
  const sub = [r.city, r.state || r.country].filter(Boolean).join(', ');
  MapCmd.run({ title: r.name, steps: [{ lat: r.lat, lon: r.lng, label: r.name, sub: `${NAME[co]}${sub ? ` · ${sub}` : ''}`, co, zoom: r.geo && r.geo !== 'city' ? 4 : 6 }], source: `${NAME[co]} tool · sample, ${TOOL_AS_OF}` });
  return { found: true, label: r.name };
}
if (typeof window !== 'undefined' && !window.ATLSite) window.ATLSite = { lookup };

export default {
  id: 'globe', name: 'Globe', tag: 'Map', color: 'var(--sys-brand)',
  tagline: 'The portfolio on a globe',
  views: [{ id: 'view', name: 'Overview', icon: '◍', flush: true, render: view }],
};
