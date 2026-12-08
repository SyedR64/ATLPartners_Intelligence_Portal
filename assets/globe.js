/* ═══════════════════════════════════════════════════════════════════════════
   ATL Partners · Portfolio Intelligence · the globe (ES module, no build step)

   A full-bleed 3D globe of the portfolio's places: one point layer per company in its company colour, prepared
   tours with a one-line caption per stop, and three live layers (satellite imagery, night lights, weather).

     import { mountGlobe } from './assets/globe.js';
     const g = await mountGlobe(host, { data, theme: 'dark', onOpen(toolId, query) {} });
     g.fly({ lat, lng, zoom, label }); g.tour('aa-top'); g.tours; g.setTheme('light'); g.resize(); g.destroy();
     g.play({ name, stops: [{ lat, lng, zoom, cap, co }] });   // a one-off tour (the map command bus uses it)
     g.find('Wichita');                                          // the places whose name, town, code or country match

   Options: cos ['aa', …] limits the points and switches to those companies (a company role sees its own);
   tours false hides the prepared tours (or an array of the tour ids to keep); find false hides "Find a place".

   host: a positioned element; the globe fills it. data: the parsed data/atl.json. theme: 'dark' | 'light'.
   onOpen(toolId, query): the popup's "Open in tool" (toolId aa | ar | sk | sl, query the record's name).
   Styles: assets/globe.css (linked by the page; injected from beside this file if it is missing).

   Library (pinned, loaded on first mount only; unpkg first, jsdelivr fallback):
     MapLibre GL JS 5.24.0, globe projection. Kept under its own name if another MapLibre is already on the page.
   Basemap (no key; free to use with attribution, shown in the map's attribution control):
     OpenFreeMap vector tiles (OpenMapTiles schema, OpenStreetMap data, ODbL), drawn in the system tokens of either theme.
   Live layers (each off until switched on; nothing is fetched before then):
     Satellite imagery  USGS The National Map, USGSImageryOnly (public domain, US Government)
     Night lights       NASA GIBS, VIIRS Black Marble 2016 (NASA asks for the credit)
     Weather            NOAA National Weather Service, mapservices.weather.noaa.gov: the MRMS base reflectivity radar
                        mosaic (newest frame, asked again every five minutes) and every county, zone and storm polygon
                        under an active watch, warning or advisory (the watch_warn_adv layer, one request, every ten
                        minutes). Warnings in the bad colour, watches and advisories in the warn colour.
   Places the data only knows by state or country (geo 'state' | 'country') are drawn hollow and spread a little around
   that centre so each can be clicked; their popup says "Approximate location".
   ═══════════════════════════════════════════════════════════════════════════ */

const ML_VER = '5.24.0';
const LIBS = {
  js: [`https://unpkg.com/maplibre-gl@${ML_VER}/dist/maplibre-gl.js`, `https://cdn.jsdelivr.net/npm/maplibre-gl@${ML_VER}/dist/maplibre-gl.js`],
  css: [`https://unpkg.com/maplibre-gl@${ML_VER}/dist/maplibre-gl.css`, `https://cdn.jsdelivr.net/npm/maplibre-gl@${ML_VER}/dist/maplibre-gl.css`],
};
const OMT = 'https://tiles.openfreemap.org/planet';
const GLYPHS = 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf';
const SAT = 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}';
const NIGHT = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png';
const RADAR = 'https://mapservices.weather.noaa.gov/eventdriven/rest/services/radar/radar_base_reflectivity_time/ImageServer';
const radarTiles = t => `${RADAR}/exportImage?bbox={bbox-epsg-3857}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&time=${t}&f=image`;
const RADAR_NEWEST = `${RADAR}/query?where=${encodeURIComponent("name LIKE 'CONUS%'")}&outFields=idp_validtime&orderByFields=${encodeURIComponent('idp_validtime DESC')}&resultRecordCount=1&returnGeometry=false&f=json`;
/* every area under an active watch, warning or advisory, generalised to ~2 km so the whole country is one small answer */
const ALERTS = 'https://mapservices.weather.noaa.gov/eventdriven/rest/services/WWA/watch_warn_adv/MapServer/1/query?where=1%3D1&outFields=prod_type,sig,ends&returnGeometry=true&outSR=4326&geometryPrecision=3&maxAllowableOffset=0.02&f=geojson';
const ATTR = {
  omt: '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">© OpenMapTiles</a> Data from <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
  sat: 'Imagery <a href="https://www.usgs.gov/programs/national-geospatial-program/national-map" target="_blank" rel="noopener">USGS The National Map</a>',
  night: 'Night lights <a href="https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance" target="_blank" rel="noopener">NASA GIBS</a>, VIIRS Black Marble',
  wx: 'Radar and alerts <a href="https://www.weather.gov/disclaimer" target="_blank" rel="noopener">NOAA National Weather Service</a>',
};
const COS = [
  { id: 'aa', name: 'Aero Accessories', what: 'MRO targets' },
  { id: 'sk', name: 'SkyMark + Rampmaster', what: 'Airports' },
  { id: 'ar', name: 'Arrive Logistics', what: 'Carriers' },
  { id: 'sl', name: 'SKY Leasing', what: 'Airlines' },
];
const DRAW = ['sk', 'ar', 'aa', 'sl'];
const LIVE = [
  { id: 'sat', name: 'Satellite imagery', val: 'USGS' },
  { id: 'night', name: 'Night lights', val: '2016' },
  { id: 'wx', name: 'Weather', val: 'NOAA' },
];
const SIG = { W: 3, A: 2, Y: 1, S: 1 };    // warning, watch, advisory, statement
const HOME = { center: [-62, 30], zoom: 1.6, pitch: 0, bearing: 0 };
const HOLD = 5200;                         // ms a tour stop holds before the next

/* fallback palettes (system.css §1 and §2), used when the page's theme is not the one asked for */
const PAL = {
  light: { bg: '#f6f7f8', bg2: '#eef0f2', bg3: '#e4e7ea', surface: '#ffffff', ink: '#0b0e13', ink2: '#343b46', mute: '#525a66', line: '#e2e5e9', line2: '#cfd4da', brand: '#2b5ea7', warn: '#b45309', bad: '#c62828' },
  dark: { bg: '#08090b', bg2: '#0c0e11', bg3: '#171a1f', surface: '#0f1114', ink: '#eceef1', ink2: '#b4bac3', mute: '#8d949f', line: '#1c2026', line2: '#2b3038', brand: '#7fb0f0', warn: '#f2c14e', bad: '#ff6b6b' },
};
const CO_FALLBACK = { aa: '#3b82f6', ar: '#10b981', tr: '#ef4444', sk: '#f59e0b', sl: '#8b5cf6' };

/* ── small utilities ──────────────────────────────────────────────────────── */
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const coarse = () => { try { return matchMedia('(pointer: coarse)').matches; } catch { return false; } };
const reduced = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; } };
const fc = features => ({ type: 'FeatureCollection', features });
const num = (v, d = 0) => Number.isFinite(+v) ? (+v).toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d }) : '–';
const utc = t => `${new Date(t).toISOString().slice(11, 16)} UTC`;
const finite = r => Number.isFinite(r?.lat) && Number.isFinite(r?.lng);
function hex(c) {
  c = String(c || '').trim();
  let m = /^#([0-9a-f]{3})$/i.exec(c); if (m) return m[1].split('').map(x => parseInt(x + x, 16));
  m = /^#([0-9a-f]{6})$/i.exec(c); if (m) return [0, 2, 4].map(i => parseInt(m[1].slice(i, i + 2), 16));
  m = /rgba?\(([^)]+)\)/i.exec(c); if (m) return m[1].split(',').slice(0, 3).map(x => parseFloat(x));
  return null;
}
/** a mixed with b (k of b), as #rrggbb; the map's paint cannot read CSS color-mix */
function mix(a, b, k) {
  const x = hex(a), y = hex(b); if (!x || !y) return a;
  return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * k).toString(16).padStart(2, '0')).join('');
}
const _loads = new Map();
function loadScript(urls, check) {
  const key = urls[0]; if (_loads.has(key)) return _loads.get(key);
  const p = (async () => {
    let last;
    for (const u of urls) {
      try {
        await new Promise((res, rej) => { const s = document.createElement('script'); s.src = u; s.async = true; s.crossOrigin = 'anonymous'; s.onload = res; s.onerror = () => { s.remove(); rej(new Error('load failed: ' + u)); }; document.head.appendChild(s); });
        return check();
      } catch (e) { last = e; console.warn('[globe]', e.message); }
    }
    throw last || new Error('library unavailable');
  })();
  _loads.set(key, p); p.catch(() => _loads.delete(key));
  return p;
}
function loadCss(href, id, alt) {
  if (document.getElementById(id)) return;
  const l = document.createElement('link'); l.id = id; l.rel = 'stylesheet'; l.href = href;
  if (alt) l.onerror = () => { if (l.href !== alt) l.href = alt; };
  document.head.appendChild(l);
}
/** MapLibre 5, under its own name if the page already holds another copy. */
async function maplibre5() {
  if (window.__maplibre5) return window.__maplibre5;
  const cur = window.maplibregl;
  if (cur && /^5\./.test(cur.getVersion?.() || '')) return (window.__maplibre5 = cur);
  const prev = cur;
  return loadScript(LIBS.js, () => {
    const m = window.maplibregl;
    if (!m || !/^5\./.test(m.getVersion?.() || '')) throw new Error('MapLibre 5 missing');
    window.__maplibre5 = m;
    if (prev) window.maplibregl = prev;
    return m;
  });
}
function webglOK() { try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch { return false; } }

/* ── the records: one GeoJSON source per company ─────────────────────────── */
/** Approximate places that share a centre are spread on a small sunflower around it, so each can be clicked. */
function features(co, rows) {
  const seen = new Map();
  return rows.map((r, i) => {
    if (!finite(r)) return null;
    const approx = !!(r.geo && r.geo !== 'city');
    let lng = r.lng, lat = r.lat;
    if (approx) {
      const k = `${lat},${lng}`, n = seen.get(k) || 0; seen.set(k, n + 1);
      if (n) { const rad = .34 * Math.sqrt(n), a = n * 2.39996; lat += rad * Math.sin(a); lng += rad * Math.cos(a) / Math.max(.3, Math.cos(lat * Math.PI / 180)); }
    }
    return { type: 'Feature', id: i, properties: { co, i, approx }, geometry: { type: 'Point', coordinates: [lng, lat] } };
  }).filter(Boolean);
}
const place = r => [r.city, r.state].filter(Boolean).join(', ');
/** The popup's lines for one record: a sub line, 2–4 figures [label, value, est?], and the tool query. */
function describe(co, r) {
  if (co === 'aa') return { sub: place(r), figs: [['Fit', num(r.fit)], ['Rank', `#${num(r.rank)}`], ['Staff', num(r.emp)], ['Ratings', (r.ratings || []).join(' · ') || '–']] };
  if (co === 'sk') return { sub: place(r), figs: [['Score', num(r.score)], ['Hub', String(r.hub || '–').replace(/ Hub$/, '')], ['Fuel/day', r.fuel_k >= 1000 ? `${num(r.fuel_k / 1000, 1)}M gal` : `${num(r.fuel_k)}k gal`, true], ['Fleet age', `${num(r.fleet_age)} yr`, true]] };
  if (co === 'ar') return { sub: r.geo === 'city' ? place(r) : r.state || '', figs: [['Spend', `$${num(r.rev_m, r.rev_m >= 100 ? 0 : 1)}M`], ['Lanes', num(r.lanes), true], ['Tier', String(r.tier || '–').replace('Tier ', 'T')], ['Vertical', r.vertical || '–']] };
  if (co === 'sl') return { sub: r.country || '', figs: [['Score', num(r.score)], ['Fleet', num(r.fleet)], ['Drift', r.drift || '–'], ['Status', r.status || '–']] };
  return { sub: '', figs: [] };
}

/* ── the tours ───────────────────────────────────────────────────────────── */
function buildTours(d) {
  const aa = d.aa || [], sk = d.sk || [], ar = d.ar || [], sl = d.sl || [];
  const rec = (co, rows, zoom = 5.4) => rows.filter(finite).map(r => ({ co, i: (d[co] || []).indexOf(r), center: [r.lng, r.lat], zoom, r }));
  const nMapped = [aa, sk, ar, sl].reduce((s, rows) => s + rows.filter(finite).length, 0);
  const countries = new Set(sl.map(r => r.country).filter(Boolean)).size;
  const aaTop = [...aa].sort((a, b) => (b.fit - a.fit) || (a.rank - b.rank)).slice(0, 10);
  const skTop = [...sk].sort((a, b) => (b.score - a.score) || (b.fuel_k - a.fuel_k)).slice(0, 10);
  const t1 = ar.filter(r => r.tier === 'Tier 1');
  const t1Top = [...t1].sort((a, b) => b.rev_m - a.rev_m).slice(0, 8);
  const concern = sl.filter(r => r.drift === 'Concern');
  const US = [-96.5, 38.6];
  const best3 = aaTop.slice(0, 3);
  return [
    { id: 'overview', name: 'Portfolio overview', stops: [
      { center: [-45, 28], zoom: 1.25, cap: `${num(nMapped)} places across four portfolio companies` },
      { center: US, zoom: 3.15, cap: `United States · ${aa.length} MRO targets · ${sk.length} airports · ${ar.length} carriers`, focus: [] },
      { center: [55, 26], zoom: 1.45, cap: `${sl.length} airlines in ${countries} countries`, focus: rec('sl', sl).map(s => ({ co: 'sl', i: s.i })) },
    ] },
    { id: 'aa-top', name: 'Aero top 10 targets', co: 'aa', stops: [
      { center: US, zoom: 3.2, cap: 'Aero Accessories · top 10 targets by fit', focus: rec('aa', aaTop) },
      ...rec('aa', aaTop).map(s => ({ ...s, cap: `${s.r.name} · ${place(s.r)} · Fit ${s.r.fit}` })),
    ] },
    { id: 'best3', name: 'Best 3 add-on targets', co: 'aa', stops: [
      { center: US, zoom: 3.2, cap: 'Aero Accessories · the 3 best-fitting repair stations · sample', focus: rec('aa', best3) },
      ...rec('aa', best3).map((s, k) => ({ ...s, zoom: 6.2, cap: `${k + 1}. ${s.r.name} · ${place(s.r)} · Fit ${s.r.fit}` })),
    ] },
    { id: 'sk-top', name: 'SkyMark top airports', co: 'sk', stops: [
      { center: US, zoom: 3.2, cap: 'SkyMark + Rampmaster · 10 highest-scoring airports', focus: rec('sk', skTop) },
      ...rec('sk', skTop).map(s => ({ ...s, cap: `${s.r.name} · ${place(s.r)} · Score ${s.r.score}` })),
    ] },
    { id: 'ar-tier1', name: 'Arrive Tier 1 carriers', co: 'ar', stops: [
      { center: US, zoom: 3.2, cap: `Arrive Logistics · ${t1.length} Tier 1 carriers`, focus: rec('ar', t1) },
      ...rec('ar', t1Top).map(s => ({ ...s, zoom: s.r.geo === 'city' ? 5.4 : 4.6, cap: `${s.r.name} · $${num(s.r.rev_m)}M spend${s.r.geo === 'city' ? '' : ' · approx.'}` })),
    ] },
    { id: 'sl-concern', name: 'SKY concern list', co: 'sl', stops: [
      { center: [20, 25], zoom: 1.35, cap: `SKY Leasing · ${concern.length} airlines with credit drift on Concern`, focus: rec('sl', concern) },
      ...rec('sl', concern, 3.6).map(s => ({ ...s, cap: `${s.r.name} · ${s.r.country} · Score ${s.r.score}` })),
    ] },
  ].filter(t => t.stops.length > (t.co ? 1 : 0));
}

/* ── the style: OpenFreeMap vectors in the system tokens ─────────────────── */
function palette(root, theme) {
  const page = document.documentElement.getAttribute('data-sys-theme') || 'dark';
  const cs = getComputedStyle(root), tok = n => cs.getPropertyValue(n).trim();
  const base = PAL[theme] || PAL.dark;
  const p = page === theme
    ? Object.fromEntries(Object.entries({ bg: '--sys-bg', bg2: '--sys-bg-2', bg3: '--sys-bg-3', surface: '--sys-surface', ink: '--sys-ink', ink2: '--sys-ink-2', mute: '--sys-mute', line: '--sys-line', line2: '--sys-line-2', brand: '--sys-brand', warn: '--sys-warn', bad: '--sys-bad' }).map(([k, v]) => [k, hex(tok(v)) ? tok(v) : base[k]]))
    : { ...base };
  const co = Object.fromEntries(Object.keys(CO_FALLBACK).map(k => { const v = tok(`--co-${k}`); return [k, hex(v) ? v : CO_FALLBACK[k]]; }));
  const dark = theme === 'dark';
  return {
    ...p, co, dark,
    land: dark ? mix(p.bg3, p.ink, .02) : p.surface,
    water: dark ? mix(p.bg, '#0b1830', .55) : mix(p.bg3, p.brand, .1),
    border: dark ? mix(p.line2, p.ink, .14) : mix(p.line2, p.ink, .12),
    state: dark ? p.line2 : p.line2,
    label: dark ? p.mute : p.mute,
    halo: dark ? p.bg : p.surface,
    sky: dark
      ? { 'sky-color': p.bg, 'horizon-color': mix(p.bg, p.brand, .35), 'fog-color': mix(p.bg, p.brand, .18), 'sky-horizon-blend': .6, 'horizon-fog-blend': .6, 'fog-ground-blend': .4, 'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 0, .85, 5, .6, 8, 0] }
      : { 'sky-color': p.bg, 'horizon-color': mix(p.bg, p.brand, .28), 'fog-color': mix(p.bg, p.brand, .12), 'sky-horizon-blend': .6, 'horizon-fog-blend': .6, 'fog-ground-blend': .4, 'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 0, .7, 5, .5, 8, 0] },
  };
}
/** Every paint value that follows the theme: [layer, property, value]. */
function themed(P) {
  const out = [
    ['land', 'background-color', P.land],
    ['water', 'fill-color', P.water],
    ['lakes-edge', 'line-color', P.dark ? mix(P.water, P.ink, .06) : mix(P.water, P.ink, .08)],
    ['ice', 'fill-color', P.dark ? mix(P.land, P.ink, .05) : mix(P.land, P.bg3, .5)],
    ['border-state', 'line-color', P.state],
    ['border-country', 'line-color', P.border],
    ['places-country', 'text-color', P.label], ['places-country', 'text-halo-color', P.halo],
    ['places-state', 'text-color', mix(P.label, P.halo, .25)], ['places-state', 'text-halo-color', P.halo],
    ['places-city', 'text-color', P.ink2], ['places-city', 'text-halo-color', P.halo],
    ['wx-fill', 'fill-color', ['match', ['get', 'sev'], 3, P.bad, P.warn]],
    ['wx-line', 'line-color', ['match', ['get', 'sev'], 3, P.bad, P.warn]],
    ['focus', 'circle-stroke-color', P.ink],
  ];
  for (const c of COS) {
    out.push([`pt-${c.id}`, 'circle-color', P.co[c.id]]);
    out.push([`pt-${c.id}`, 'circle-stroke-color', ['case', ['get', 'approx'], P.co[c.id], P.halo]]);
  }
  return out;
}
function style(P) {
  const name = ['coalesce', ['get', 'name:en'], ['get', 'name']];
  const FONT = ['Noto Sans Regular'];
  const layers = [
    { id: 'land', type: 'background', paint: {} },
    { id: 'ice', type: 'fill', source: 'omt', 'source-layer': 'landcover', filter: ['==', ['get', 'class'], 'ice'], paint: { 'fill-opacity': .7 } },
    { id: 'water', type: 'fill', source: 'omt', 'source-layer': 'water', paint: { 'fill-antialias': true } },
    { id: 'lakes-edge', type: 'line', source: 'omt', 'source-layer': 'water', minzoom: 4, paint: { 'line-width': .5, 'line-opacity': .6 } },
    { id: 'sat', type: 'raster', source: 'sat', layout: { visibility: 'none' }, paint: { 'raster-opacity': 0, 'raster-opacity-transition': { duration: 500 }, 'raster-fade-duration': 200, 'raster-saturation': -.1 } },
    { id: 'night', type: 'raster', source: 'night', layout: { visibility: 'none' }, paint: { 'raster-opacity': 0, 'raster-opacity-transition': { duration: 700 }, 'raster-fade-duration': 200, 'raster-contrast': .18 } },
    { id: 'border-state', type: 'line', source: 'omt', 'source-layer': 'boundary', minzoom: 2.6, filter: ['all', ['==', ['get', 'admin_level'], 4], ['!=', ['get', 'maritime'], 1]],
      paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 3, .4, 8, 1], 'line-dasharray': [3, 2], 'line-opacity': .9 } },
    { id: 'border-country', type: 'line', source: 'omt', 'source-layer': 'boundary', filter: ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1], ['!=', ['get', 'disputed'], 1]],
      paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 1, .5, 6, 1.2] } },
    { id: 'places-country', type: 'symbol', source: 'omt', 'source-layer': 'place', filter: ['==', ['get', 'class'], 'country'], maxzoom: 6,
      layout: { 'text-field': name, 'text-font': FONT, 'text-size': ['interpolate', ['linear'], ['zoom'], 1, 9.5, 5, 12], 'text-transform': 'uppercase', 'text-letter-spacing': .14, 'text-max-width': 7, 'symbol-sort-key': ['get', 'rank'] },
      paint: { 'text-halo-width': 1.2, 'text-opacity': ['interpolate', ['linear'], ['zoom'], 1, .55, 3, .85] } },
    { id: 'places-state', type: 'symbol', source: 'omt', 'source-layer': 'place', filter: ['==', ['get', 'class'], 'state'], minzoom: 3.4, maxzoom: 7,
      layout: { 'text-field': name, 'text-font': FONT, 'text-size': 10, 'text-transform': 'uppercase', 'text-letter-spacing': .12, 'text-max-width': 8 },
      paint: { 'text-halo-width': 1 } },
    { id: 'places-city', type: 'symbol', source: 'omt', 'source-layer': 'place', filter: ['in', ['get', 'class'], ['literal', ['city', 'town']]], minzoom: 4.6,
      layout: { 'text-field': name, 'text-font': FONT, 'text-size': ['interpolate', ['linear'], ['zoom'], 5, 10.5, 10, 13], 'symbol-sort-key': ['get', 'rank'], 'text-max-width': 8, 'text-variable-anchor': ['top', 'bottom'], 'text-radial-offset': .6 },
      paint: { 'text-halo-width': 1.2 } },
  ];
  const s = {
    version: 8, projection: { type: 'globe' }, glyphs: GLYPHS,
    sources: {
      omt: { type: 'vector', url: OMT, attribution: ATTR.omt },
      sat: { type: 'raster', tiles: [SAT], tileSize: 256, maxzoom: 16, attribution: ATTR.sat },
      night: { type: 'raster', tiles: [NIGHT], tileSize: 256, maxzoom: 8, attribution: ATTR.night },
    },
    sky: P.sky,
    layers,
  };
  // the theme's paint, applied once up front (setTheme applies the same list later)
  const byId = Object.fromEntries(layers.map(l => [l.id, l]));
  for (const [id, prop, v] of themed(P)) if (byId[id]) (byId[id].paint ||= {})[prop] = v;
  return s;
}

/* ═══════════════════════════════════════════════════════════════════════════ */
export async function mountGlobe(host, { data, theme, onOpen, cos, tours: tourOpt = true, find: findOpt = true } = {}) {
  data = data || {}; theme = theme === 'light' ? 'light' : theme === 'dark' ? 'dark' : (document.documentElement.getAttribute('data-sys-theme') === 'light' ? 'light' : 'dark');
  if (!document.querySelector('link[href*="assets/globe.css"]')) loadCss(new URL(`./globe.css${new URL(import.meta.url).search}`, import.meta.url).href, 'atl-globe-css');
  const allow = Array.isArray(cos) ? new Set(cos) : null;
  const SHOW = COS.filter(c => !allow || allow.has(c.id));
  const tours = tourOpt === false ? [] : buildTours(data).filter(t =>
    (Array.isArray(tourOpt) ? tourOpt.includes(t.id) : true) && (!allow || (t.co ? allow.has(t.co) : allow.size >= COS.length)));
  const rows = Object.fromEntries(COS.map(c => [c.id, (!allow || allow.has(c.id)) && Array.isArray(data[c.id]) ? data[c.id] : []]));
  const counts = Object.fromEntries(COS.map(c => [c.id, rows[c.id].filter(finite).length]));
  const approxN = Object.fromEntries(COS.map(c => [c.id, rows[c.id].filter(r => finite(r) && r.geo && r.geo !== 'city').length]));

  /* ── the frame ── */
  const uid = Math.random().toString(36).slice(2, 8);
  const root = document.createElement('div'); root.className = 'atl-globe'; root.dataset.theme = theme;
  const narrow = () => root.clientWidth > 0 && root.clientWidth < 600;
  root.innerHTML = `
    <div class="ag-map" role="region" aria-label="Portfolio globe"></div>
    <section class="ag-panel" aria-label="Globe layers and tours">
      <button type="button" class="ag-head" aria-expanded="true"><span class="ag-lbl">Globe</span><span class="ag-sum sys-num"></span><span class="ag-chev" aria-hidden="true"></span></button>
      <div class="ag-body">
        ${SHOW.length ? `<div class="ag-sec">
          <div class="ag-lbl">Portfolio</div>
          <ul class="ag-rows">${SHOW.map(c => `<li><button type="button" class="ag-row" role="switch" aria-checked="true" data-co="${c.id}" data-layer="${c.id}" title="${esc(c.name)} · ${esc(c.what)}"><span class="ag-dot" aria-hidden="true"></span><span class="ag-rn">${esc(c.name)}</span><span class="ag-rv sys-num">${counts[c.id]}</span><span class="ag-tg" aria-hidden="true"></span></button></li>`).join('')}</ul>
          <div class="ag-key"><span><i class="ag-k ag-k--on" aria-hidden="true"></i>Exact</span><span><i class="ag-k" aria-hidden="true"></i>Approximate</span></div>
        </div>` : `<div class="ag-sec"><div class="ag-lbl">Portfolio</div><p class="ag-none">No portfolio places for this view</p></div>`}
        ${tours.length ? `<div class="ag-sec">
          <div class="ag-lbl">Tours</div>
          <div class="ag-tours">${tours.map(t => `<button type="button" class="ag-chip" data-tour="${t.id}"${t.co ? ` data-co="${t.co}"` : ''}>${esc(t.name)}</button>`).join('')}</div>
        </div>` : ''}
        ${findOpt && SHOW.length ? `<div class="ag-sec ag-findsec">
          <label class="ag-lbl" for="ag-find-${uid}">Find a place</label>
          <input id="ag-find-${uid}" class="ag-find" type="search" autocomplete="off" spellcheck="false" placeholder="Name, town, code or country">
          <ul class="ag-hits" hidden></ul>
        </div>` : ''}
        <div class="ag-sec">
          <div class="ag-lbl">Live layers <span class="ag-utc sys-num"></span></div>
          <ul class="ag-rows">${LIVE.map(l => `<li><button type="button" class="ag-row ag-row--live" role="switch" aria-checked="false" data-live="${l.id}"><span class="ag-sw ag-sw--${l.id}" aria-hidden="true"></span><span class="ag-rn">${esc(l.name)}</span><span class="ag-rv sys-num">${esc(l.val)}</span><span class="ag-tg" aria-hidden="true"></span></button></li>`).join('')}</ul>
          <p class="ag-src" hidden></p>
        </div>
        ${SHOW.length ? '<p class="ag-sample"><span class="ag-est">sample</span>Portfolio points are sample data, Apr 2026</p>' : ''}
      </div>
    </section>
    <div class="ag-cap" hidden aria-live="polite">
      <span class="ag-n sys-num"></span><span class="ag-ct"></span>
      <span class="ag-cb">
        <button type="button" class="ag-ib" data-act="prev" aria-label="Previous stop"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg></button>
        <button type="button" class="ag-ib" data-act="play" aria-label="Pause tour"><svg class="i-pause" viewBox="0 0 16 16" aria-hidden="true"><path d="M5.5 3.5v9M10.5 3.5v9"/></svg><svg class="i-play" viewBox="0 0 16 16" aria-hidden="true"><path d="M5 3.5v9l7-4.5z"/></svg></button>
        <button type="button" class="ag-ib" data-act="next" aria-label="Next stop"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg></button>
        <button type="button" class="ag-ib" data-act="close" aria-label="Close"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg></button>
      </span>
    </div>`;
  host.appendChild(root);
  const $ = s => root.querySelector(s);
  const $panel = $('.ag-panel'), $head = $('.ag-head'), $cap = $('.ag-cap'), $src = $('.ag-src');
  $('.ag-sum').textContent = `${num(Object.values(counts).reduce((a, b) => a + b, 0))} places`;
  const setPanel = open => { $head.setAttribute('aria-expanded', String(open)); $panel.classList.toggle('closed', !open); };
  $head.addEventListener('click', () => setPanel($head.getAttribute('aria-expanded') !== 'true'));
  if (narrow() || (host.clientWidth && host.clientWidth < 600)) setPanel(false);

  /** Tour and home zooms are set for a ~760 px view; a smaller host steps out so the same ground fits. */
  const zoff = () => { const w = root.clientWidth || host.clientWidth || 760, h = root.clientHeight || host.clientHeight || 760; return Math.max(-1.4, Math.min(0, Math.log2(Math.min(w, h) / 760))); };
  let destroyed = false, map = null, ml = null, P = palette(root, theme), popup = null, ro = null;
  const coOn = Object.fromEntries(COS.map(c => [c.id, true]));
  const liveOn = { sat: false, night: false, wx: false };

  const api = {
    tours: tours.map(t => ({ id: t.id, name: t.name })),
    fly() { }, tour() { return Promise.resolve(); }, setTheme(t) { theme = t === 'light' ? 'light' : 'dark'; root.dataset.theme = theme; },
    resize() { }, destroy() { destroyed = true; ro?.disconnect(); root.remove(); },
  };

  /* ── no WebGL or no library: a plain line and the counts ── */
  function fallback(reason) {
    console.warn('[globe] fallback:', reason);
    $('.ag-map').innerHTML = `<div class="ag-fallback"><p>This device cannot draw the 3D globe.</p><ul>${SHOW.map(c => `<li data-co="${c.id}"><span class="ag-dot" aria-hidden="true"></span>${esc(c.name)} · <span class="sys-num">${counts[c.id]}</span> ${esc(c.what.toLowerCase())}</li>`).join('')}</ul></div>`;
    root.classList.add('is-fallback');
    return api;
  }
  if (!webglOK()) return fallback('nowebgl');
  try { loadCss(LIBS.css[0], 'maplibre5-css', LIBS.css[1]); ml = await maplibre5(); }
  catch (e) { return fallback('nolib'); }
  if (destroyed) return api;
  try {
    map = new ml.Map({ container: $('.ag-map'), style: style(P), ...HOME, ...(narrow() ? { center: [-86, 30] } : {}), zoom: HOME.zoom + zoff(), minZoom: .3, maxZoom: 16, maxPitch: 70, attributionControl: false, fadeDuration: 0, renderWorldCopies: false });
  } catch (e) { return fallback('nomap'); }
  map.addControl(new ml.AttributionControl({ compact: true }), 'bottom-right');
  map.addControl(new ml.NavigationControl({ visualizePitch: true, showCompass: true }), 'top-right');
  map.on('styleimagemissing', e => { try { if (!map.hasImage(e.id)) map.addImage(e.id, { width: 1, height: 1, data: new Uint8Array(4) }); } catch { } });
  map.on('error', e => console.debug('[globe] map', e?.error?.message || e));
  await new Promise(res => { let done = false; const ok = () => { if (!done) { done = true; res(); } }; map.once('load', ok); setTimeout(ok, 15000); });
  if (destroyed) { try { map.remove(); } catch { } return api; }

  /* ── points: one source and one layer per company; the focus ring above them ── */
  const before = map.getLayer('places-city') ? 'places-city' : undefined;
  map.addSource('wx', { type: 'geojson', data: fc([]), attribution: ATTR.wx });
  map.addLayer({ id: 'wx-fill', type: 'fill', source: 'wx', layout: { visibility: 'none' }, paint: { 'fill-opacity': .16 } }, 'border-state');
  map.addLayer({ id: 'wx-line', type: 'line', source: 'wx', layout: { visibility: 'none' }, paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 3, .6, 8, 1.4], 'line-opacity': .85 } }, 'border-state');
  const feats = {}, at = {};   // each company's features, and each record's drawn position ('co:i')
  const R = (a, b, c) => ['interpolate', ['linear'], ['zoom'], 1, a, 4, b, 9, c];
  for (const c of DRAW.map(id => COS.find(x => x.id === id))) {   // the largest set lowest, the smallest on top
    feats[c.id] = features(c.id, rows[c.id]);
    for (const f of feats[c.id]) at[`${c.id}:${f.properties.i}`] = f.geometry.coordinates;
    map.addSource(`co-${c.id}`, { type: 'geojson', data: fc(feats[c.id]) });
    map.addLayer({ id: `pt-${c.id}`, type: 'circle', source: `co-${c.id}`,
      paint: { 'circle-radius': R(['case', ['get', 'approx'], 2.6, 2.3], ['case', ['get', 'approx'], 4.2, 3.8], 6.5), 'circle-opacity': ['case', ['get', 'approx'], .14, .92],
        'circle-stroke-width': ['case', ['get', 'approx'], 1.4, .8], 'circle-stroke-opacity': ['case', ['get', 'approx'], .95, .7], 'circle-pitch-alignment': 'map' } }, before);
  }
  map.addSource('focus', { type: 'geojson', data: fc([]) });
  map.addLayer({ id: 'focus', type: 'circle', source: 'focus', paint: { 'circle-radius': R(6, 9, 13), 'circle-opacity': 0, 'circle-stroke-width': 1.6, 'circle-stroke-opacity': .9, 'circle-pitch-alignment': 'map' } }, before);
  applyTheme();
  const PT = COS.map(c => `pt-${c.id}`);

  /* ── popups ── */
  const closePop = () => { try { popup?.remove(); } catch { } popup = null; };
  function showRecord(co, i, where) {
    const r = rows[co]?.[i]; if (!r) return;
    const c = COS.find(x => x.id === co), d = describe(co, r), approx = !!(r.geo && r.geo !== 'city');
    const el = document.createElement('div'); el.className = 'ag-pop'; el.dataset.co = co;
    el.innerHTML = `<div class="ag-pk"><span class="ag-dot" aria-hidden="true"></span>${esc(c.name)}</div>
      <div class="ag-pt">${esc(r.name)}</div>${d.sub ? `<div class="ag-ps">${esc(d.sub)}</div>` : ''}
      <dl class="ag-figs">${d.figs.map(f => `<div><dt>${esc(f[0])}</dt><dd class="sys-num">${esc(f[1])}${f[2] ? '<span class="ag-est">est.</span>' : ''}</dd></div>`).join('')}</dl>
      ${approx ? `<div class="ag-approx">Approximate location · ${r.geo === 'country' ? 'country' : 'state'} centre</div>` : ''}
      <button type="button" class="ag-open">Open in tool <span aria-hidden="true">→</span></button>`;
    el.querySelector('.ag-open').addEventListener('click', () => { try { onOpen?.(co, r.name); } catch (e) { console.warn('[globe] onOpen', e); } });
    open(el, where || at[`${co}:${i}`] || [r.lng, r.lat]);
  }
  function open(el, lngLat) {
    closePop();
    popup = new ml.Popup({ className: 'ag-popup', closeButton: true, closeOnClick: true, maxWidth: '300px', offset: 10, focusAfterOpen: false }).setLngLat(lngLat).setDOMContent(el).addTo(map);
    clear(popup.getElement());
  }
  /** Nudge the map so a popup does not sit under the open panel or off the top. */
  function clear(pe) {
    if (!pe) return;
    const a = pe.getBoundingClientRect(), box = root.getBoundingClientRect();
    const b = $panel.getBoundingClientRect(), panelOpen = !$panel.classList.contains('closed') && !narrow();
    let dx = 0, dy = 0;
    if (panelOpen && a.left < b.right + 8 && a.top < b.bottom && a.bottom > b.top) dx = a.left - (b.right + 12);
    if (a.top < box.top + 8) dy = a.top - (box.top + 12);
    if (a.right > box.right - 8) dx = a.right - (box.right - 12);
    if (dx || dy) map.panBy([dx, dy], { duration: reduced() ? 0 : 350 });
  }
  function showList(hits, here) {
    const el = document.createElement('div'); el.className = 'ag-pop';
    el.innerHTML = `<div class="ag-pk">${hits.length} places here</div><ul class="ag-list">${hits.slice(0, 8).map((h, k) => `<li><button type="button" data-k="${k}" data-co="${h.co}"><span class="ag-dot" aria-hidden="true"></span>${esc(rows[h.co][h.i]?.name)}</button></li>`).join('')}</ul>${hits.length > 8 ? `<div class="ag-ps">and ${hits.length - 8} more · zoom in</div>` : ''}`;
    el.addEventListener('click', e => { const b = e.target.closest('[data-k]'); if (b) { const h = hits[+b.dataset.k]; showRecord(h.co, h.i, here); } });
    open(el, here);
  }
  function showAlert(p, here) {
    const el = document.createElement('div'); el.className = 'ag-pop ag-pop--wx';
    const ends = +p.ends ? new Date(+p.ends) : null;
    el.innerHTML = `<div class="ag-pk"><span class="ag-dot" aria-hidden="true"></span>Weather alert</div><div class="ag-pt">${esc(p.event)}</div>${ends ? `<div class="ag-ps sys-num">Until ${esc(ends.toLocaleString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }))}, ${esc(utc(ends))}</div>` : ''}<div class="ag-approx">NOAA National Weather Service</div>`;
    open(el, here);
  }
  map.on('click', e => {
    const pad = coarse() ? 14 : 6, box = [[e.point.x - pad, e.point.y - pad], [e.point.x + pad, e.point.y + pad]];
    const layers = PT.filter(id => map.getLayer(id) && map.getLayoutProperty(id, 'visibility') !== 'none');
    const seen = new Set(), hits = [];
    for (const f of layers.length ? map.queryRenderedFeatures(box, { layers }) : []) { const k = `${f.properties.co}:${f.properties.i}`; if (!seen.has(k)) { seen.add(k); hits.push({ co: f.properties.co, i: f.properties.i }); } }
    pauseTour(true);
    const d2 = h => { const q = map.project(at[`${h.co}:${h.i}`] || [0, 0]); return (q.x - e.point.x) ** 2 + (q.y - e.point.y) ** 2; };
    hits.sort((a, b) => d2(a) - d2(b));   // the nearest first
    if (hits.length === 1) return showRecord(hits[0].co, hits[0].i);
    if (hits.length > 1) return showList(hits, e.lngLat);
    if (liveOn.wx) { const w = map.queryRenderedFeatures(e.point, { layers: ['wx-fill'] })[0]; if (w) return showAlert(w.properties, e.lngLat); }
  });
  map.on('mousemove', e => {
    const layers = PT.filter(id => map.getLayoutProperty(id, 'visibility') !== 'none');
    const hit = layers.length && map.queryRenderedFeatures([[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]], { layers }).length;
    map.getCanvas().style.cursor = hit ? 'pointer' : '';
  });

  /* ── panel: company switches ── */
  function setCo(id, show) {
    coOn[id] = !!show;
    root.querySelector(`[data-layer="${id}"]`)?.setAttribute('aria-checked', String(!!show));
    if (map.getLayer(`pt-${id}`)) map.setLayoutProperty(`pt-${id}`, 'visibility', show ? 'visible' : 'none');
  }
  root.addEventListener('click', e => {
    const b = e.target.closest('[data-layer]'); if (b) return setCo(b.dataset.layer, b.getAttribute('aria-checked') !== 'true');
    const l = e.target.closest('[data-live]'); if (l) return setLive(l.dataset.live, l.getAttribute('aria-checked') !== 'true');
    const t = e.target.closest('[data-tour]'); if (t) { if (narrow()) setPanel(false); return api.tour(t.dataset.tour); }
    const a = e.target.closest('.ag-cap [data-act]'); if (a) return capAct(a.dataset.act);
  });

  /* ── live layers ── */
  let radarT = null, radarIv = 0, clockIv = 0, alertsN = null;
  const setVal = (id, v) => { const el = root.querySelector(`[data-live="${id}"] .ag-rv`); if (el) el.textContent = v; };
  const show = (id, on, props) => {
    if (!map.getLayer(id)) return;
    if (on) map.setLayoutProperty(id, 'visibility', 'visible');
    for (const [k, v] of Object.entries(props)) map.setPaintProperty(id, k, on ? v : 0);
    if (!on) setTimeout(() => { if (!destroyed && map?.getLayer(id) && map.getPaintProperty(id, Object.keys(props)[0]) === 0) map.setLayoutProperty(id, 'visibility', 'none'); }, 800);
  };
  function setLive(id, on) {
    if (!(id in liveOn)) return;
    liveOn[id] = !!on; root.querySelector(`[data-live="${id}"]`)?.setAttribute('aria-checked', String(!!on));
    if (id === 'sat') show('sat', on, { 'raster-opacity': P.dark ? .82 : .9 });
    if (id === 'night') show('night', on, { 'raster-opacity': ['interpolate', ['linear'], ['zoom'], 3, .92, 6, .6, 8, 0] });
    if (id === 'sat' || id === 'night') labels();
    if (id === 'wx') {
      clearInterval(radarIv);
      if (on) { radar(); alerts(); radarIv = setInterval(() => { radar(); alerts(); }, 5 * 60e3); }
      show('radar', on, { 'raster-opacity': .7 });
      show('wx-fill', on, { 'fill-opacity': ['match', ['get', 'sev'], 3, .2, 2, .16, .1] }); show('wx-line', on, { 'line-opacity': .85 });
    }
    clearInterval(clockIv);
    const any = Object.values(liveOn).some(Boolean);
    const tick = () => { $('.ag-utc').textContent = any ? utc(Date.now()) : ''; };
    tick(); if (any) clockIv = setInterval(tick, 15e3);
    credit();
  }
  async function radar() {
    let t;
    try {
      const r = await fetch(RADAR_NEWEST, { cache: 'no-store' }); if (!r.ok) throw new Error(`radar ${r.status}`);
      t = (await r.json())?.features?.[0]?.attributes?.idp_validtime; if (!Number.isFinite(t)) throw new Error('no radar frame');
    } catch (e) { console.warn('[globe] radar', e?.message || e); if (radarT == null) setVal('wx', 'Unavailable'); return; }
    if (destroyed || t === radarT) return;
    radarT = t; setVal('wx', utc(t));
    const s = map.getSource('radar');
    if (s) s.setTiles([radarTiles(t)]);
    else {
      map.addSource('radar', { type: 'raster', tiles: [radarTiles(t)], tileSize: 256, maxzoom: 9, bounds: [-127, 23, -65, 50.5], attribution: ATTR.wx });
      map.addLayer({ id: 'radar', type: 'raster', source: 'radar', layout: { visibility: 'none' }, paint: { 'raster-opacity': 0, 'raster-opacity-transition': { duration: 700 }, 'raster-fade-duration': 200 } }, 'wx-fill');
      if (liveOn.wx) show('radar', true, { 'raster-opacity': .7 });
    }
    credit();
  }
  /** The areas under an active watch, warning or advisory (counties, zones and storm polygons), in one request.
      Asked for when the layer is switched on, then again with the radar when the last answer is over ten minutes old. */
  let alertsAt = 0, alertsBusy = false;
  async function alerts() {
    if (alertsBusy || Date.now() - alertsAt < 10 * 60e3) return;
    alertsBusy = true;
    try {
      const r = await fetch(ALERTS, { cache: 'no-store' }); if (!r.ok) throw new Error(`alerts ${r.status}`);
      const j = await r.json(); if (!Array.isArray(j?.features)) throw new Error('no alert features');
      const feats = j.features.filter(f => f?.geometry).map(f => {
        const p = f.properties || {}, sev = SIG[String(p.sig || '').trim()] || 1, ends = Number(p.ends);
        return { type: 'Feature', geometry: f.geometry, properties: { event: String(p.prod_type || 'Alert').trim(), sev, ends: Number.isFinite(ends) && ends > 0 ? ends : 0 } };
      }).sort((a, b) => a.properties.sev - b.properties.sev);
      if (destroyed) return;
      map.getSource('wx')?.setData(fc(feats));
      alertsAt = Date.now(); alertsN = { areas: feats.length, warnings: feats.filter(f => f.properties.sev === 3).length };
    } catch (e) { console.warn('[globe] alerts', e?.message || e); }
    finally { alertsBusy = false; credit(); }
  }
  /** One short source line under the live layers, for the layers that are on. */
  function credit() {
    const parts = [];
    if (liveOn.sat) parts.push('Imagery: USGS The National Map');
    if (liveOn.night) parts.push('Night lights: NASA GIBS, VIIRS Black Marble 2016');
    if (liveOn.wx) parts.push(`Weather: NOAA NWS${radarT ? ` radar ${utc(radarT)}` : ''}${alertsN ? `, ${alertsN.areas} alert areas` : ''}`);
    $src.hidden = !parts.length; $src.textContent = parts.join(' · ');
  }

  /* ── find a place ── */
  const norm = v => String(v ?? '').toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '');
  const KEYS = { aa: r => [r.name, r.city, r.state], sk: r => [r.code, r.name, r.city, r.state], ar: r => [r.name, r.city, r.state, r.vertical], sl: r => [r.name, r.iata, r.country] };
  /** The places that match a few words: every word must start a word of the name, town, code or country. */
  function search(q, max = 6) {
    const words = norm(q).split(/[^a-z0-9]+/).filter(Boolean); if (!words.length) return [];
    const out = [];
    for (const c of SHOW) rows[c.id].forEach((r, i) => {
      if (!finite(r)) return;
      const hay = KEYS[c.id](r).map(norm).join(' '), toks = hay.split(/[^a-z0-9]+/);
      if (!words.every(w => toks.some(t => t.startsWith(w)))) return;
      const exact = norm(r.name) === words.join(' ') || toks.includes(words[0]) ? 0 : 1;
      out.push({ co: c.id, i, r, score: exact * 1000 + (r.rank || 0) });
    });
    return out.sort((a, b) => a.score - b.score).slice(0, max);
  }
  function goPlace(h) {
    stopTour(); closePop(); hideCaption();
    if (!coOn[h.co]) setCo(h.co, true);
    setFocus([{ co: h.co, i: h.i }]);
    return move({ center: at[`${h.co}:${h.i}`] || [h.r.lng, h.r.lat], zoom: (h.r.geo && h.r.geo !== 'city' ? 4 : 6) + zoff(), pitch: 0 }, 2600)
      .then(() => { if (!destroyed) showRecord(h.co, h.i); });
  }
  const $find = root.querySelector('.ag-find'), $hits = root.querySelector('.ag-hits');
  let hits = [];
  if ($find) {
    const paint = () => {
      hits = search($find.value);
      $hits.hidden = !$find.value.trim();
      $hits.innerHTML = hits.length ? hits.map((h, k) => `<li><button type="button" data-hit="${k}" data-co="${h.co}"><span class="ag-dot" aria-hidden="true"></span><span class="ag-hn">${esc(h.r.name)}</span><span class="ag-hs">${esc(describe(h.co, h.r).sub)}</span></button></li>`).join('')
        : '<li class="ag-none">No place by that name</li>';
    };
    $find.addEventListener('input', paint);
    $find.addEventListener('keydown', e => { if (e.key === 'Enter' && hits[0]) { e.preventDefault(); goPlace(hits[0]); if (narrow()) setPanel(false); } if (e.key === 'Escape') { $find.value = ''; paint(); } });
    $hits.addEventListener('click', e => { const b = e.target.closest('[data-hit]'); if (b) { goPlace(hits[+b.dataset.hit]); if (narrow()) setPanel(false); } });
  }

  /* ── camera ── */
  const ease = k => (k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  function move(cam, ms) {
    return new Promise(res => {
      if (!map) return res();
      const to = { center: cam.center, zoom: cam.zoom, pitch: cam.pitch ?? 0, bearing: cam.bearing ?? 0 };
      if (reduced() || ms === 0) { map.jumpTo(to); return res(); }
      let done = false; const fin = () => { if (!done) { done = true; clearTimeout(t); map.off('moveend', fin); res(); } };
      const t = setTimeout(fin, (ms || 3200) + 2500);
      map.stop(); map.once('moveend', fin);
      map.flyTo({ ...to, duration: ms || 3200, curve: 1.42, essential: true, easing: ease });
    });
  }
  const setFocus = list => {
    const ring = (list || []).map(s => {
      if (Number.isFinite(s?.lng) && Number.isFinite(s?.lat) && s.i == null) return { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [s.lng, s.lat] } };
      const r = rows[s.co]?.[s.i]; if (!r) return null; return { type: 'Feature', properties: { co: s.co }, geometry: { type: 'Point', coordinates: at[`${s.co}:${s.i}`] || [r.lng, r.lat] } }; }).filter(Boolean);
    map.getSource('focus')?.setData(fc(ring));
  };
  function caption(n, text, { controls = true } = {}) {
    $cap.hidden = false; $cap.classList.toggle('ag-cap--one', !controls);
    $cap.querySelector('.ag-n').textContent = n || ''; $cap.querySelector('.ag-ct').textContent = text;
    $cap.querySelector('.ag-ct').title = text;
  }
  const hideCaption = () => { $cap.hidden = true; };

  /* ── tours ── */
  const run = { token: 0, tour: null, i: -1, paused: false, done: null, timer: 0 };
  function stopTour() { run.token++; clearTimeout(run.timer); const d = run.done; run.tour = null; run.i = -1; run.paused = false; root.querySelectorAll('.ag-chip[aria-pressed]').forEach(b => b.removeAttribute('aria-pressed')); d?.(); run.done = null; }
  function pauseTour(byUser) { if (!run.tour || run.paused) return; run.paused = true; run.token++; clearTimeout(run.timer); $cap.classList.add('paused'); $cap.querySelector('[data-act="play"]').setAttribute('aria-label', 'Play tour'); if (byUser) map?.stop(); }
  async function goStop(i) {
    const t = run.tour; if (!t) return;
    const tok = ++run.token; clearTimeout(run.timer);
    run.i = i = Math.max(0, Math.min(t.stops.length - 1, i));
    const s = t.stops[i];
    if (t.co && !coOn[t.co]) setCo(t.co, true);
    if (t.id === 'overview') for (const c of COS) if (!coOn[c.id]) setCo(c.id, true);
    closePop();
    caption(`${i + 1}/${t.stops.length}`, s.cap);
    setFocus(s.focus || (s.co ? [{ co: s.co, i: s.i }] : []));
    await move({ center: s.center, zoom: s.zoom + zoff(), pitch: s.pitch ?? (s.co ? 28 : 0), bearing: s.bearing ?? 0 }, s.co ? 3400 : 3800);
    if (tok !== run.token || destroyed) return;
    if (s.co && s.r && !narrow()) showRecord(s.co, s.i);
    if (run.paused) return;
    run.timer = setTimeout(() => {
      if (tok !== run.token || destroyed || run.paused) return;
      if (i + 1 < t.stops.length) goStop(i + 1); else endTour();
    }, s.hold || HOLD);
  }
  function endTour() { const t = run.tour; stopTour(); if (t) caption('', `${t.name} · end of tour`, { controls: false }); setTimeout(() => { if (!run.tour && $cap.classList.contains('ag-cap--one')) hideCaption(); }, 4000); }
  function capAct(a) {
    if (a === 'close') { stopTour(); closePop(); hideCaption(); setFocus([]); return; }
    if (!run.tour) return;
    if (a === 'prev' || a === 'next') { run.paused = false; $cap.classList.remove('paused'); $cap.querySelector('[data-act="play"]').setAttribute('aria-label', 'Pause tour'); goStop(run.i + (a === 'next' ? 1 : -1)); return; }
    if (a === 'play') { if (run.paused) { run.paused = false; $cap.classList.remove('paused'); $cap.querySelector('[data-act="play"]').setAttribute('aria-label', 'Pause tour'); goStop(run.i); } else pauseTour(true); }
  }
  for (const ev of ['mousedown', 'touchstart', 'wheel']) map.on(ev, () => pauseTour(true));

  /* ── theme ── */
  function applyTheme() {
    P = palette(root, theme);
    for (const [id, prop, v] of themed(P)) if (map.getLayer(id)) { try { map.setPaintProperty(id, prop, v); } catch { } }
    try { map.setSky(P.sky); } catch { }
    if (liveOn.sat) map.setPaintProperty('sat', 'raster-opacity', P.dark ? .82 : .9);
    labels();
  }
  /** Over imagery or night lights the names read light on a dark halo, in either theme. */
  function labels() {
    const dim = liveOn.sat || liveOn.night, d = PAL.dark;
    const set = (id, c, h) => { if (map.getLayer(id)) { map.setPaintProperty(id, 'text-color', c); map.setPaintProperty(id, 'text-halo-color', h); } };
    const halo = dim ? 'rgba(8,9,11,.86)' : P.halo;
    set('places-country', dim ? d.ink2 : P.label, halo);
    set('places-state', dim ? d.mute : mix(P.label, P.halo, .25), halo);
    set('places-city', dim ? d.ink : P.ink2, halo);
    for (const c of COS) if (map.getLayer(`pt-${c.id}`)) map.setPaintProperty(`pt-${c.id}`, 'circle-stroke-color', ['case', ['get', 'approx'], P.co[c.id], dim ? d.bg : P.halo]);
  }

  /* ── resize ── */
  ro = new ResizeObserver(() => { try { map?.resize(); } catch { } });
  ro.observe(root);

  function start(t) {
    stopTour(); $cap.classList.remove('paused', 'ag-cap--fly');
    root.querySelector(`.ag-chip[data-tour="${t.id}"]`)?.setAttribute('aria-pressed', 'true');
    run.tour = t; const p = new Promise(res => { run.done = res; });
    goStop(0);
    return p;
  }

  /* ── the public face ── */
  Object.assign(api, {
    /** Fly to a point; with a label, a one-line caption and a ring at the point. */
    fly({ lat, lng, zoom, label } = {}) {
      if (!Number.isFinite(+lat) || !Number.isFinite(+lng)) return Promise.resolve();
      stopTour(); closePop();
      map.getSource('focus')?.setData(fc(label ? [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [+lng, +lat] } }] : []));
      if (label) caption('', String(label), { controls: false }); else hideCaption();
      $cap.classList.add('ag-cap--fly');
      return move({ center: [+lng, +lat], zoom: Number.isFinite(+zoom) && zoom != null ? +zoom : 6, pitch: 0 }, 3000);
    },
    /** Run a prepared tour by id; resolves when it ends or is stopped. */
    tour(id) {
      const t = tours.find(x => x.id === id); if (!t) return Promise.resolve();
      return start(t);
    },
    /** Run a one-off tour: { name, stops: [{ lat, lng, zoom, cap, pitch, bearing, hold, co }], marks: [{ lat, lng }] }.
        A stop on a portfolio record (same company, same point) opens that record's popup when it lands. */
    play({ name, stops = [], marks = [] } = {}) {
      const ring = marks.filter(m => Number.isFinite(+m?.lat) && Number.isFinite(+m?.lng)).map(m => ({ lat: +m.lat, lng: +m.lng }));
      const list = stops.filter(s => Number.isFinite(+s?.lat) && Number.isFinite(+s?.lng)).map(s => {
        const lat = +s.lat, lng = +s.lng, co = rows[s.co] ? s.co : null;
        const i = co ? rows[co].findIndex(r => Math.abs(r.lat - lat) < 1e-4 && Math.abs(r.lng - lng) < 1e-4) : -1;
        const stop = { center: [lng, lat], zoom: Math.min(Number.isFinite(+s.zoom) ? +s.zoom : 6, 8), cap: String(s.cap || ''), pitch: s.pitch ?? 0, bearing: s.bearing ?? 0, hold: s.hold, focus: [{ lat, lng }, ...ring] };
        return i >= 0 ? { ...stop, co, i, r: rows[co][i], focus: [{ co, i }, ...ring] } : stop;
      });
      if (!list.length && ring.length) {
        const c = ring.reduce((a, m) => [a[0] + m.lng / ring.length, a[1] + m.lat / ring.length], [0, 0]);
        list.push({ center: c, zoom: 3.2, cap: String(name || 'Places'), focus: ring });
      }
      if (!list.length) return Promise.resolve();
      return start({ id: 'cmd', name: String(name || 'Places'), stops: list });
    },
    /** The places that match the text (name, town, code, country), best first: [{ co, name, lat, lng }]. */
    find(q, max) { return search(q, max).map(h => ({ co: h.co, i: h.i, name: h.r.name, lat: h.r.lat, lng: h.r.lng, sub: describe(h.co, h.r).sub })); },
    setTheme(t) { theme = t === 'light' ? 'light' : 'dark'; root.dataset.theme = theme; if (map) requestAnimationFrame(() => { if (!destroyed && map) applyTheme(); }); },
    resize() { try { map?.resize(); } catch { } },
    destroy() {
      if (destroyed) return; destroyed = true; stopTour(); clearInterval(radarIv); clearInterval(clockIv); ro?.disconnect(); closePop();
      try { map?.remove(); } catch { } map = null; root.remove();
    },
    /** For checks: the MapLibre map (null before load or after destroy). */
    get _map() { return map; },
    /** For checks: what the globe is showing. */
    state() {
      return { theme, companies: { ...coOn }, live: { ...liveOn }, radar: radarT, alerts: alertsN, tour: run.tour?.id || null, stop: run.i, paused: run.paused,
        caption: $cap.hidden ? null : $cap.querySelector('.ag-ct').textContent, popup: popup ? popup.getElement()?.innerText : null,
        camera: map ? { lng: +map.getCenter().lng.toFixed(3), lat: +map.getCenter().lat.toFixed(3), zoom: +map.getZoom().toFixed(2), projection: map.getProjection?.()?.type } : null };
    },
  });
  // follow the page's theme switch too, when the page has one (setTheme from the hub does the same thing)
  try { window.ATLTheme?.onChange?.(t => { if (!destroyed) api.setTheme(t); }); } catch { }
  return api;
}
export default { mountGlobe };
