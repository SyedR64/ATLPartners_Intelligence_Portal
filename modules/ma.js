/* Acquisition engine: add-on targets for the five companies with a tool, from public records.
   Real data: data/public/web/acquisition_targets.json (+ sources.json), built by the public-data layer to the agreed contract
   (side notes ACQUISITION_CONTRACT.md). The score is modelled, so it always carries est.; every fact shows its source and
   that source's as-of date; a signal with no data reads "Not on file", never 0; link confidence shows only below 0.95; no raw
   identifiers reach the page. Until that file is published the page falls back to the five tools' own target lists (sample
   data, Apr 2026 build) and says so; it checks for the real file on every visit, so it switches by itself once it lands.
   The page computes nothing: it sorts, filters and picks a segment.
   Test hook (local only): #/ma/overview?acq=<url of a contract-shaped file>, honoured only when this page and that URL are
   both on a local development host; sources.json is read from the same folder. */
import { EST, SAMPLE, field } from './copy.js?v=20261210a';

const injectCss = () => { if (!document.getElementById('css-ma')) { const l = document.createElement('link'); l.id = 'css-ma'; l.rel = 'stylesheet'; l.href = 'modules/ma.css?v=20261210a'; document.head.appendChild(l); } };

const REAL = 'data/public/web/acquisition_targets.json';
const REAL_SOURCES = 'data/public/web/sources.json';
const CO = { aa: 'Aero Accessories', ar: 'Arrive Logistics', tr: 'Trident Solutions', sk: 'SkyMark + Rampmaster', sl: 'SKY Leasing' };
const LOCAL = h => h === 'localhost' || h === '127.0.0.1' || h === '[::1]' || h.endsWith('.localhost') || h.endsWith('.test');
const SHOW_CONF_BELOW = 0.95;

const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(String(s || '')); return !m ? (s ? String(s) : '') : m[3] ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : `${MON[m[2] - 1]} ${m[1]}`; };

/** The test hook's file, when this page and the file are both local; else null. */
function testUrl(params) {
  if (!params?.acq || !LOCAL(location.hostname)) return null;
  try { const u = new URL(params.acq, location.href); return LOCAL(u.hostname) ? u : null; } catch { return null; }
}
async function getJSON(url) { try { const r = await fetch(url, { cache: 'no-cache' }); return r.ok ? await r.json() : null; } catch { return null; } }

/* ── the real file, read as published ── */
const METHOD_WORDS = { name: 'name', zip5: 'ZIP code', zip: 'ZIP code', address: 'street address', addr: 'street address', city: 'city', state: 'state', phone: 'phone number', uei: 'federal entity ID', cage: 'CAGE code', dot: 'DOT number', dot_number: 'DOT number', ein: 'tax ID', lei: 'LEI', faa_cert: 'FAA certificate', fuzzy: 'close name match', exact: 'exact match' };
const methodWords = m => { const parts = String(m || '').split(/[+,&\s]+/).filter(Boolean).map(p => METHOD_WORDS[p.toLowerCase()] || p.replace(/_/g, ' ')); return parts.length ? parts.join(' and ') : 'a records match'; };
const ID_WORDS = {
  uei: () => 'Federal entity ID on file', cage: () => 'CAGE code on file', dot_number: () => 'US DOT number on file', mc_number: () => 'Motor carrier number on file',
  faa_cert: () => 'FAA repair certificate on file', lei: () => 'Legal entity identifier on file',
  n_numbers: n => `${n} aircraft registration${n === 1 ? '' : 's'} on file`, sba_loans: n => `${n} SBA loan record${n === 1 ? '' : 's'} on file`,
  state_ids: v => `State registration on file${Array.isArray(v) && v.length ? ` (${[...new Set(v.map(x => x && x.state).filter(Boolean))].join(', ')})` : ''}`,
};

function realBundle(j, srcFile, fmt) {
  const srcs = Object.fromEntries((j.sources || []).map(s => [s.key, s]));
  const sigs = (j.signals || []).map(s => ({ ...s, keys: String(s.source || '').split(/\s*,\s*/).filter(Boolean) }));
  const sigBy = Object.fromEntries(sigs.map(s => [s.key, s]));
  const segs = (j.segments || []).map(s => ({ key: s.key, label: s.label, co: s.portco || null }));
  const segBy = Object.fromEntries(segs.map(s => [s.key, s]));
  const srcLine = keys => keys.map(k => { const s = srcs[k]; if (!s) return h(k.replace(/_/g, ' ')); const asof = s.as_of || s.retrieved; return `${s.url ? `<a href="${h(s.url)}" target="_blank" rel="noopener">${h(s.title || k)}</a>` : h(s.title || k)}${asof ? ` <span class="dim">· as of ${h(day(asof))}</span>` : ''}`; }).join('; ');
  const srcName = k => srcs[k]?.title || String(k).replace(/_/g, ' ');
  const factText = (key, v) => {
    if (v == null) return null;
    switch (key) {
      case 'faa_ratings': return Array.isArray(v) ? (v.length ? v.join(', ') : null) : String(v);
      case 'fleet': return [v.n != null && `${fmt.num(v.n)} aircraft`, (v.avg_age_yrs_calc ?? v.avg_age_yrs) != null && `average age ${v.avg_age_yrs_calc ?? v.avg_age_yrs} yrs (calculated)`].filter(Boolean).join(', ');
      case 'power_units': return `${fmt.num(v)} trucks`;
      case 'awards': { const ag = Object.entries(v.by_agency || {}).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([a, u]) => `${a} ${fmt.moneyFull(u)}`); return [v.usd != null && fmt.moneyFull(v.usd), v.n != null && `${fmt.num(v.n)} award${v.n === 1 ? '' : 's'}`].filter(Boolean).join(' across ') + (ag.length ? ` (${ag.join(', ')})` : ''); }
      case 'sba': return [v.n != null && `${fmt.num(v.n)} loan${v.n === 1 ? '' : 's'}`, v.usd != null && fmt.moneyFull(v.usd), v.last && `latest ${day(v.last)}`].filter(Boolean).join(', ');
      case 'entity_age': return [v.formed && `Formed ${day(v.formed)}`, v.state && `in ${v.state}`, v.status && `· ${v.status}`].filter(Boolean).join(' ');
      case 'airport': return [v.code, v.miles != null && `${v.miles} miles away`, v.ops != null && `${fmt.num(v.ops)} operations`].filter(Boolean).join(', ');
      case 'employees_est': return v.n != null ? `About ${fmt.num(v.n)} employees (${srcName(v.source)}${v.year ? `, ${v.year}` : ''})` : null;
      case 'eia_imports': return [v.jet_fuel_kbbl_12m ? `${fmt.num(v.jet_fuel_kbbl_12m)} thousand barrels of jet fuel` : null, v.all_products_kbbl_12m ? `${fmt.num(v.all_products_kbbl_12m)} thousand barrels of all products` : null, Array.isArray(v.ports) && v.ports.length ? `via ${v.ports.slice(0, 3).join('; ')}` : null, v.latest && `latest ${v.latest}`].filter(Boolean).join(', ') || null;
      case 'exim': return [v.deals != null && `${fmt.num(v.deals)} EXIM-financed deal${v.deals === 1 ? '' : 's'}`, v.approved_usd ? `${fmt.moneyFull(v.approved_usd)} approved` : null, v.aircraft_deals ? `${fmt.num(v.aircraft_deals)} aircraft-related` : null, v.latest && `latest ${day(v.latest)}`].filter(Boolean).join(', ') || null;
      case 'subcontracts': return [v.total_usd != null && `${fmt.moneyFull(v.total_usd)} in ${fmt.num(v.n)} federal subcontract${v.n === 1 ? '' : 's'}`, Array.isArray(v.top_primes) && v.top_primes.length ? `top payer ${v.top_primes[0].name}${v.top_prime_share_calc != null ? ` (${Math.round(v.top_prime_share_calc * 100)}%)` : ''}` : null, v.by_year && Object.keys(v.by_year).length ? Object.entries(v.by_year).slice(-3).map(([y, x]) => `${y} ${fmt.money(x)}`).join(' · ') : null].filter(Boolean).join(', ') || null;
      case 'contract_ends': return v.n ? `${fmt.num(v.n)} federal contract${v.n === 1 ? '' : 's'} reaching end date${v.obligated_usd ? `, ${fmt.moneyFull(v.obligated_usd)} obligated` : ''}${v.soonest ? `, soonest ${day(v.soonest)}` : ''}` : null;
      case 'headcount_trend': return v.first != null && v.last != null ? `Plan headcount ${fmt.num(v.first)} (${v.first_year}) to ${fmt.num(v.last)} (${v.last_year})${v.change_pct_calc != null ? `, ${v.change_pct_calc > 0 ? '+' : ''}${v.change_pct_calc}%` : ''}${v.esop_standalone ? ', employee-owned (ESOP)' : v.esop ? ', ESOP plan on file' : ''}` : null;
      case 'revenue_est': return v.low_usd ? `Revenue est. ${fmt.money(v.low_usd)} to ${fmt.money(v.high_usd)} (Census ${v.susb_year || ''} receipts per employee)` : null;
      case 'fmcsa_activity': return [v.recent_vmt != null && `${fmt.num(v.recent_vmt)} miles${v.recent_vmt_year ? ` in ${v.recent_vmt_year}` : ''}`, v.liability_cover_usd != null && `${fmt.moneyFull(v.liability_cover_usd)} liability cover on file`, v.broker_bond && 'broker bond on file', v.authority_since && `operating authority since ${day(v.authority_since)}`].filter(Boolean).join(', ') || null;
      default: return typeof v === 'object' ? Object.entries(v).map(([k, x]) => `${field(k)} ${typeof x === 'object' ? JSON.stringify(x) : x}`).join(', ') : String(v);
    }
  };
  const rows = (j.rows || []).map(r => ({
    _r: r, key: r.id, name: r.name || 'Name not on file', individual: +r.individual === 1, place: [r.city, r.state].filter(Boolean).join(', '), state: r.state || '', segment: r.segment,
    score: typeof r.score === 'number' ? r.score : null,
    facts: sigs.filter(s => r.facts && r.facts[s.key] != null).map(s => s.label),
  }));
  const srcList = (j.sources || []);
  const extra = Array.isArray(srcFile) ? srcFile : Array.isArray(srcFile?.datasets) ? srcFile.datasets : [];
  return {
    real: true, title: j.title || 'Acquisition targets from public records', built: j.built, scoreNote: j.score_note, segs, segBy, sigs, sigBy, srcs, srcList, extra, rows,
    scoreCell: r => r.score == null ? '<span class="dim">Not on file</span>' : `${fmt.score(r.score)}${EST}`,
    segLabel: k => segBy[k]?.label || k,
    open(ctx, row) {
      const { ui, inspector } = ctx, r = row._r, seg = segBy[r.segment];
      const parts = Object.entries(r.score_parts || {}).sort((a, b) => b[1] - a[1]);
      const partsHTML = parts.length ? `<ul class="ma-parts">${parts.map(([k, pts]) => { const s = sigBy[k]; return `<li><span class="ma-part-name">${h(s?.label || field(k))}<span class="dim small">${s ? srcLine(s.keys) : ''}</span></span>${fmt.score(pts)}</li>`; }).join('')}</ul>` : '<div class="small dim">Breakdown not on file</div>';
      const factsHTML = `<dl class="kv ma-facts">${sigs.map(s => { const t = factText(s.key, r.facts?.[s.key]); return `<dt>${h(s.label)}</dt><dd>${t ? `${h(t)}${s.est ? EST : ''}<div class="dim small">${srcLine(s.keys)}</div>` : '<span class="dim">Not on file</span>'}</dd>`; }).join('')}</dl>`;
      const ids = Object.entries(r.ids || {}).filter(([, v]) => v != null && v !== '' && !(Array.isArray(v) && !v.length) && v !== 0).map(([k, v]) => (ID_WORDS[k] ? ID_WORDS[k](v) : `${field(k)} on file`));
      const weak = (r.links || []).filter(l => typeof l.confidence === 'number' && l.confidence < SHOW_CONF_BELOW);
      const usedSrcs = (r.sources || []).map(k => srcs[k] ? `<li>${srcLine([k])}${srcs[k].publisher ? ` <span class="dim">· ${h(srcs[k].publisher)}</span>` : ''}</li>` : '').join('');
      inspector.open({ title: h(row.name), sub: h([row.place, seg?.label].filter(Boolean).join(' · ')), color: seg?.co ? `var(--co-${seg.co})` : 'var(--sys-brand)', sections: [
        { label: 'Score and how it is built', html: `${ui.kv({ Score: row.score == null ? 'Not on file' : `${fmt.score(row.score)}${EST}`, 'For': seg?.co ? h(CO[seg.co] || seg.co) : 'Not on file', Place: h(row.place || 'Not on file') })}${partsHTML}${j.score_note ? `<p class="small dim ma-note">${h(j.score_note)}</p>` : ''}` },
        { label: 'Facts from public records', html: factsHTML },
        ids.length ? { label: 'Identifiers', html: `<ul class="ma-ids">${ids.map(t => `<li>${h(t)}</li>`).join('')}</ul>` } : null,
        weak.length ? { label: 'Record matches to check', html: `<ul class="ma-ids">${weak.map(l => `<li>Matched to ${h(srcName(l.source))} by ${h(methodWords(l.method))}: ${Math.round(l.confidence * 100)}% confidence</li>`).join('')}</ul>` } : null,
        usedSrcs ? { label: 'Sources', html: `<ul class="ma-ids">${usedSrcs}</ul>` } : null,
      ].filter(Boolean), actions: seg?.co ? [{ label: `Open ${h(CO[seg.co] || seg.co)}`, href: `#/${seg.co}/overview` }] : [] });
    },
  };
}

/* ── the fallback: the five tools' own lists (sample data) ── */
const TOOL = {
  aa: { score: 'fit', place: r => [r.city, r.state], hide: ['lat', 'lng', 'id', 'geo', 'rank', 'fit'] },
  ar: { score: null, place: r => [r.city, r.state], hide: ['lat', 'lng', 'id', 'geo', 'rank'] },
  tr: { score: 'fit', place: r => [r.office], hide: ['id', 'fit'] },
  sk: { score: 'score', place: r => [r.city, r.state], hide: ['lat', 'lng', 'score'] },
  sl: { score: 'score', place: r => [r.country], hide: ['lat', 'lng', 'geo', 'rank', 'score'] },
};
function sampleBundle(atl, man, fmt) {
  const tools = Object.fromEntries((man?.tools || []).map(t => [t.id, t]));
  const segs = Object.keys(TOOL).map(k => ({ key: k, label: `${CO[k]} · ${tools[k]?.label || 'targets'}`, co: k }));
  const segBy = Object.fromEntries(segs.map(s => [s.key, s]));
  const rows = [];
  for (const k of Object.keys(TOOL)) {
    const t = TOOL[k];
    (atl?.[k] || []).forEach((r, i) => rows.push({ _r: r, _k: k, key: `${k}-${r.id ?? r.code ?? r.iata ?? i}`, name: r.name || '—', place: t.place(r).filter(Boolean).join(', '), state: r.state || r.country || '', segment: k,
      score: t.score && typeof r[t.score] === 'number' ? r[t.score] : null, facts: [r.tier, r.rec, r.status, r.hub].filter(Boolean).slice(0, 1) }));
  }
  return {
    real: false, title: 'Sample targets from the five tools', built: '2026-04', segs, segBy, rows, srcList: [], extra: [],
    scoreCell: r => r.score == null ? '<span class="dim">No score</span>' : `${fmt.score(r.score)}${SAMPLE}`,
    segLabel: k => segBy[k]?.label || k,
    open(ctx, row) {
      const { ui, inspector } = ctx, r = row._r, k = row._k, t = TOOL[k];
      const kv = Object.fromEntries(Object.entries(r).filter(([key, v]) => !t.hide.includes(key) && key !== 'name' && v != null && v !== '').map(([key, v]) => [field(key), h(Array.isArray(v) ? v.join(', ') : v)]));
      inspector.open({ title: h(row.name), sub: h([row.place, segBy[k].label].filter(Boolean).join(' · ')), color: `var(--co-${k})`, sections: [
        { label: 'At a glance', html: ui.kv({ [t.score === 'fit' ? 'Fit' : 'Score']: row.score == null ? 'No score in this tool' : `${fmt.score(row.score)}${SAMPLE}`, ...kv }) },
        { label: 'About this record', html: `<p class="small">${SAMPLE} From the ${h(CO[k])} tool (Apr 2026 build). Sample data, not public records.</p>` },
      ], actions: [{ label: `Open the ${h(CO[k])} tool`, href: `#/${k}/tool` }] });
    },
  };
}

async function overview(ctx) {
  injectCss();
  const { el, ui, data, fmt, params, app } = ctx;
  el.innerHTML = ui.loading('Loading targets…');
  const test = testUrl(params);
  const url = test ? test.href : REAL, srcUrl = test ? new URL('sources.json', test).href : REAL_SOURCES;
  let j = await getJSON(url);
  if (j && !Array.isArray(j.rows)) j = null;
  let B;
  if (j) B = realBundle(j, await getJSON(srcUrl), fmt);
  else { const [atl, man] = await Promise.all([data.research('atl'), data.manifest().catch(() => null)]); B = sampleBundle(atl, man, fmt); }
  if (!el.isConnected) return;

  const want = params.seg && B.segBy[params.seg] ? params.seg : 'all';
  let seg = want, fstate = { q: '', state: '' }, table = null;
  const sources = B.real ? B.srcList : [];
  const strip = B.real
    ? `<div class="ma-strip" role="list" aria-label="Public sources">${sources.map(s => `<span class="sys-chip" role="listitem">${s.url ? `<a href="${h(s.url)}" target="_blank" rel="noopener">${h(s.title || s.key)}</a>` : h(s.title || s.key)}${s.as_of || s.retrieved ? `<span class="dim"> · ${h(day(s.as_of || s.retrieved))}</span>` : ''}</span>`).join('')}</div>`
    : `${ui.note(`${SAMPLE} The public-records target list is not on file yet, so this page shows the five tools' own lists (Apr 2026 build). It switches to public records as soon as that file is published.`, 'warn')}`;

  el.innerHTML = `<div class="ma">
    ${ui.pageHead({ title: 'Acquisition engine', sub: B.real ? 'Add-on targets for the portfolio, from public records.' : 'Add-on targets for the portfolio.', chips: B.real ? `${EST}<span class="sys-chip">Score is modelled</span>` : SAMPLE, actions: `<a class="${ui.btnCls('secondary', 'sm')}" href="#/model/overview">Acquisition model →</a><a class="${ui.btnCls('secondary', 'sm')}" href="#/deal/overview">Deal record →</a>` })}
    ${strip}
    <div class="ma-kpis"></div>
    <div class="ma-seg" aria-label="Segment"></div>
    <section class="ma-top" aria-labelledby="ma-top-h"><div class="sys-sec-head"><h2 id="ma-top-h">Best fit</h2><p class="ma-top-sub"></p></div><div class="ma-cards"></div></section>
    ${ui.panel({ title: 'All targets', body: '<div class="ma-filters"></div><div class="ma-table"></div>', cls: 'ma-all' })}
    ${B.built ? `<span data-asof>${h(B.real ? day(B.built) : 'Apr 2026 · sample')}</span>` : ''}
  </div>`;

  // Sources and Method drawers
  if (B.real) {
    for (const s of sources) ui.addSource(`<div>${s.url ? `<a href="${h(s.url)}" target="_blank" rel="noopener">${h(s.title || s.key)}</a>` : h(s.title || s.key)}${s.publisher ? ` · ${h(s.publisher)}` : ''}${s.as_of ? ` · as of ${h(day(s.as_of))}` : ''}${s.retrieved ? ` · retrieved ${h(day(s.retrieved))}` : ''}</div>`);
    for (const d of B.extra) ui.addSource(`<div>${d.source_url ? `<a href="${h(d.source_url)}" target="_blank" rel="noopener">${h(d.title || d.dataset)}</a>` : h(d.title || d.dataset)}${d.publisher ? ` · ${h(d.publisher)}` : ''}${d.source_as_of ? ` · as of ${h(day(d.source_as_of))}` : ''}${d.retrieved ? ` · retrieved ${h(day(d.retrieved))}` : ''}${d.refresh ? ` · refreshed ${h(d.refresh)}` : ''}${d.licence_short ? ` · ${h(d.licence_short)}` : ''}${d.rows_kept != null ? ` · ${fmt.num(d.rows_kept)} rows kept` : ''}${d.individuals_note ? `<div class="dim small">Individuals: ${h(d.individuals_note)}</div>` : ''}${Array.isArray(d.gaps) && d.gaps.length ? `<div class="dim small">Gaps: ${d.gaps.map(h).join('; ')}</div>` : ''}</div>`);
    ui.addMethod(`<div>${EST} The score is modelled from public records${B.scoreNote ? `: ${h(B.scoreNote)}` : '.'} Each fact shows its source and that source's date. A signal with no record reads "Not on file". A record match is shown only when its confidence is below ${Math.round(SHOW_CONF_BELOW * 100)}%.</div>`);
  } else {
    ui.addSource(`<div>${SAMPLE} The five tools' target lists, Apr 2026 build: <a href="#/aa/tool">Aero Accessories</a>, <a href="#/ar/tool">Arrive Logistics</a>, <a href="#/tr/tool">Trident Solutions</a>, <a href="#/sk/tool">SkyMark + Rampmaster</a>, <a href="#/sl/tool">SKY Leasing</a>.</div>`);
    ui.addMethod(`<div>${SAMPLE} Each list keeps its own tool's score (fit for Aero Accessories and Trident, score for SkyMark and SKY Leasing; Arrive's list has tiers, no score). Scores are not comparable across lists. Public-records targets replace these when data/public/web/acquisition_targets.json is published.</div>`);
  }

  const inSeg = () => seg === 'all' ? B.rows : B.rows.filter(r => r.segment === seg);
  const filtered = () => { const q = fstate.q.trim().toLowerCase(); return inSeg().filter(r => (!q || r.name.toLowerCase().includes(q) || r.place.toLowerCase().includes(q)) && (!fstate.state || r.state === fstate.state) && (!fstate.org || !r.individual)); };
  const byScore = rows => rows.slice().sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || a.name.localeCompare(b.name));

  const paintKpis = () => {
    const rows = inSeg();
    const k = [
      { label: B.real ? 'Targets' : 'Records', value: fmt.num(rows.length), sub: seg === 'all' ? `${B.segs.length} segments` : h(B.segLabel(seg)) },
      B.real ? { label: 'Public sources', value: fmt.num(sources.length), sub: B.built ? `Built ${h(day(B.built))}` : '' } : { label: 'Source', value: 'Sample', sub: 'Tool lists, Apr 2026' },
      { label: 'With a score', value: fmt.num(rows.filter(r => r.score != null).length), sub: B.real ? 'Modelled, est.' : 'Each tool\'s own score' },
    ];
    el.querySelector('.ma-kpis').innerHTML = ui.kpis(k);
  };
  const paintTop = () => {
    // sample lists each keep their own tool's score, which do not compare across lists: "all" takes the top two of each
    const scored = inSeg().filter(r => r.score != null);
    const top = !B.real && seg === 'all' ? B.segs.flatMap(s => byScore(scored.filter(r => r.segment === s.key)).slice(0, 2)) : byScore(scored).slice(0, 10);
    el.querySelector('.ma-top-sub').innerHTML = top.length ? (!B.real && seg === 'all' ? `Top two of each list ${SAMPLE}` : `By score${B.real ? ` ${EST}` : ` ${SAMPLE}`}`) : '';
    const box = el.querySelector('.ma-cards');
    if (!top.length) { box.innerHTML = '<p class="small dim">No scored targets in this segment.</p>'; return; }
    box.innerHTML = `<ol class="ma-list">${top.map((r, i) => { const co = B.segBy[r.segment]?.co; return `<li><button type="button" class="ma-card" data-k="${h(r.key)}"${co ? ` data-co="${h(co)}"` : ''}><span class="ma-rank">${i + 1}</span><span class="ma-card-main"><b>${h(r.name)}</b><span class="dim small">${h([r.place, seg === 'all' ? B.segLabel(r.segment) : ''].filter(Boolean).join(' · '))}</span></span><span class="ma-card-score">${B.scoreCell(r)}</span></button></li>`; }).join('')}</ol>`;
    box.querySelectorAll('.ma-card').forEach(b => { b.onclick = () => { const r = B.rows.find(x => String(x.key) === b.dataset.k); if (r) B.open(ctx, r); }; });
  };
  const cols = () => [
    { key: 'name', label: B.real ? 'Company' : 'Name', fmt: (v, r) => `<b>${h(v)}</b>${r.individual ? ' <span class="sys-chip" title="The registrant reads as a person or sole proprietor, as published">Individual</span>' : ''}`, wrap: true },
    { key: 'place', label: 'Place', fmt: v => h(v || '—') },
    ...(seg === 'all' ? [{ key: 'segment', label: 'Segment', fmt: v => h(B.segLabel(v)), wrap: true }] : []),
    { key: 'score', label: 'Score', num: true, fmt: (v, r) => B.scoreCell(r) },
    { key: 'facts', label: B.real ? 'Facts on file' : 'Tool note', fmt: v => v && v.length ? h(v.join(', ')) : '<span class="dim">Not on file</span>', wrap: true, sort: (a, b) => (a.facts?.length || 0) - (b.facts?.length || 0) },
  ];
  let fbar = null;
  const paintFilters = () => {
    const states = [...new Set(inSeg().map(r => r.state).filter(Boolean))].sort();
    fstate = { q: '', state: '', org: false };
    const hasInd = inSeg().some(r => r.individual);
    fbar = ui.filters(el.querySelector('.ma-filters'), [{ key: 'q', label: 'Search name or place', type: 'search' }, { key: 'state', label: B.real || seg === 'all' || /^(aa|ar|sk)$/.test(seg) ? 'State' : 'Place', type: 'select', options: states }, ...(hasInd ? [{ key: 'org', label: 'Organisations only', type: 'toggle' }] : [])], s => { fstate = { ...s }; paintTable(); });
  };
  const paintTable = () => {
    const rows = filtered();
    fbar?.setCount(`${fmt.num(rows.length)} shown`);
    table = ui.table(el.querySelector('.ma-table'), { columns: cols(), rows, rowKey: r => r.key, pageSize: 25, sortKey: 'score', sortDir: -1, exportName: B.real ? 'acquisition_targets' : 'sample_targets', onRow: r => B.open(ctx, r) });
  };
  const paintAll = () => { paintKpis(); paintTop(); paintFilters(); paintTable(); };
  ui.seg(el.querySelector('.ma-seg'), [{ value: 'all', label: 'All segments' }, ...B.segs.map(s => ({ value: s.key, label: B.real ? s.label : CO[s.key] }))], seg, v => { seg = v; paintAll(); });
  paintAll();
  app.index(byScore(B.rows).slice(0, 300).map(r => ({ label: r.name, sub: `${B.segLabel(r.segment)}${B.real ? '' : ' · sample'}`, href: '#/ma/overview', kind: 'Target', color: B.segBy[r.segment]?.co ? `var(--co-${B.segBy[r.segment].co})` : 'var(--sys-brand)' })));
}

export default {
  id: 'ma', name: 'Acquisition engine', tag: 'M&A', color: 'var(--sys-brand)',
  tagline: 'Add-on targets from public records',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
