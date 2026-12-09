/* Connections: every system the portal reads or could read, by organisation, with an honest state.
     Live           a public feed the portal fetches when it is used (weather, imagery, night lights, the basemap).
     In the portal  data the portal carries itself: the firm record (reported) and each company tool (sample data).
     Not connected  a slot for a company system. None is connected, and which system each company runs is not on file.
   No switch here: nothing can be connected from this screen, and nothing is shown as connected that is not.
   A company role sees its own company and the public feeds; the firm levels see everything. */
import { Session } from '../assets/session.js?v=20261209f';

const V = new URL(import.meta.url).search || '?v=20261209f';
const TOOLS_AS_OF = 'Apr 2026';
const STATES = { live: ['Live', 'sys-chip sys-chip--good'], portal: ['In the portal', 'sys-chip sys-chip--info'], off: ['Not connected', 'sys-chip cx-off'] };
const NOF = 'System not on file';
const slot = (name, cat, reads) => ({ name, cat, reads, state: 'off', note: NOF });
const COMMON = [
  slot('Accounting and ERP', 'Finance', 'Revenue, margin and cash'),
  slot('CRM', 'Sales', 'Accounts, pipeline and wins'),
  slot('Email and calendar', 'Work', 'Meetings and follow-ups'),
];
const GROUPS = [
  { id: 'firm', name: 'ATL Partners', firm: true, rows: [
    { name: 'Firm record', cat: 'Firm', reads: 'Funds, companies, add-ons and exits', state: 'portal', note: 'Reported, with sources' },
    slot('Fund accounting', 'Finance', 'Capital accounts and valuations'),
    slot('CRM and deal pipeline', 'Deals', 'Targets, meetings and stages'),
    slot('Data room', 'Deals', 'Diligence documents'),
    slot('Email and calendar', 'Work', 'Meetings and follow-ups'),
  ] },
  { id: 'aa', co: 'aa', name: 'Aero Accessories', rows: [
    { name: 'Repair-station targets', cat: 'Portal tool', reads: 'Add-on targets and fit', state: 'portal', note: `Sample data, ${TOOLS_AS_OF}` },
    ...COMMON, slot('Repair-station records', 'Operations', 'Work orders and turn times') ] },
  { id: 'ar', co: 'ar', name: 'Arrive Logistics', rows: [
    { name: 'Carrier accounts', cat: 'Portal tool', reads: 'Shipper accounts, spend and tier', state: 'portal', note: `Sample data, ${TOOLS_AS_OF}` },
    ...COMMON, slot('Transport management', 'Operations', 'Loads, lanes and margins') ] },
  { id: 'tr', co: 'tr', name: 'Trident Solutions', rows: [
    { name: 'Federal opportunities', cat: 'Portal tool', reads: 'Bids, fit and go or team calls', state: 'portal', note: `Sample data, ${TOOLS_AS_OF}` },
    ...COMMON, slot('Contract and proposal tracking', 'Operations', 'Bids, awards and backlog') ] },
  { id: 'sk', co: 'sk', name: 'SkyMark + Rampmaster', rows: [
    { name: 'Airport fueling territory', cat: 'Portal tool', reads: 'Airports, scores and next steps', state: 'portal', note: `Sample data, ${TOOLS_AS_OF}` },
    ...COMMON, slot('Fleet and service records', 'Operations', 'Units in service and repairs') ] },
  { id: 'sl', co: 'sl', name: 'SKY Leasing', rows: [
    { name: 'Airline placements', cat: 'Portal tool', reads: 'Lessees, credit drift and expiries', state: 'portal', note: `Sample data, ${TOOLS_AS_OF}` },
    ...COMMON, slot('Lease and asset records', 'Operations', 'Leases, aircraft and payments') ] },
  { id: 'feeds', name: 'Public feeds', feeds: true, rows: [
    { name: 'NOAA National Weather Service', cat: 'Weather', reads: 'Radar and active alerts', state: 'live', note: 'Globe and Local signals', url: 'https://www.weather.gov/documentation/services-web-api' },
    { name: 'USGS The National Map', cat: 'Imagery', reads: 'Satellite imagery', state: 'live', note: 'Globe', url: 'https://www.usgs.gov/programs/national-geospatial-program/national-map' },
    { name: 'NASA GIBS', cat: 'Imagery', reads: 'Night lights, 2016', state: 'live', note: 'Globe', url: 'https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance' },
    { name: 'OpenFreeMap', cat: 'Basemap', reads: 'Map tiles from OpenStreetMap', state: 'live', note: 'Globe', url: 'https://openfreemap.org' },
  ] },
];

async function overview(ctx) {
  const { el, esc, ui, app, params } = ctx;
  if (!document.getElementById('css-connect')) { const l = document.createElement('link'); l.id = 'css-connect'; l.rel = 'stylesheet'; l.href = `modules/connect.css${V}`; document.head.appendChild(l); }
  const co = Session.co();
  const gs = GROUPS.filter(g => co ? g.co === co || g.feeds : true);
  const all = gs.flatMap(g => g.rows);
  const n = s => all.filter(r => r.state === s).length;
  let filter = STATES[params?.state] ? params.state : '';

  el.innerHTML = `${ui.pageHead({ title: 'Connections', sub: `${n('off')} company systems, none connected. ${n('portal')} data sets in the portal, ${n('live')} public feeds.` })}
    <div class="sys-chips cx-filter" role="group" aria-label="Filter by state"></div>
    <div class="cx-groups"></div>
    <section data-method>
      <ul class="sys-card-list">
        <li><b>Live</b>: a public feed the portal fetches when a screen uses it.</li>
        <li><b>In the portal</b>: data the portal carries itself. The firm record is reported; company tools hold sample data (${TOOLS_AS_OF}).</li>
        <li><b>Not connected</b>: a place for a company system. Which system each company runs is not on file.</li>
      </ul>
    </section>
    <section data-src><ul class="sys-card-list">${GROUPS.find(g => g.feeds).rows.map(r => `<li><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.name)}</a></li>`).join('')}</ul></section>`;
  const fbox = el.querySelector('.cx-filter'), gbox = el.querySelector('.cx-groups');

  const row = r => `<li class="cx-row" data-state="${r.state}"><span class="cx-name">${esc(r.name)}</span><span class="cx-cat">${esc(r.cat)}</span><span class="cx-reads">${esc(r.reads)}</span><span class="cx-st"><span class="${STATES[r.state][1]}">${STATES[r.state][0]}</span></span><span class="cx-note">${esc(r.note || '')}</span></li>`;
  const draw = () => {
    fbox.innerHTML = [['', 'All', all.length], ...Object.entries(STATES).map(([k, v]) => [k, v[0], n(k)])]
      .map(([v, l, c]) => `<button type="button" class="sys-chip" data-filter="${v}" aria-pressed="${filter === v}">${esc(l)} <span class="sys-num">${c}</span></button>`).join('');
    gbox.innerHTML = gs.map(g => {
      const rows = g.rows.filter(r => !filter || r.state === filter);
      if (!rows.length) return '';
      return `<section class="cx-group" aria-labelledby="cx-h-${g.id}"${g.co ? ` data-co="${g.co}"` : ''}>
        <h2 class="sys-card-label cx-group-head" id="cx-h-${g.id}"><span class="sys-dot" aria-hidden="true"></span>${esc(g.name)} <span class="sys-num">${rows.length}</span></h2>
        <ul class="sys-table-wrap cx-list">${rows.map(row).join('')}</ul></section>`;
    }).join('');
  };
  el.onclick = e => {
    const f = e.target.closest('[data-filter]'); if (!f) return;
    filter = f.dataset.filter; draw();
    fbox.querySelector(`[data-filter="${CSS.escape(filter)}"]`)?.focus({ preventScroll: true });
  };
  draw();
  ui.setAsOf(`${TOOLS_AS_OF} · sample`);
  app.index(gs.flatMap(g => g.rows.map(r => ({ label: r.name, sub: `${g.name} · ${STATES[r.state][0]}`, href: '#/connect/overview', kind: 'Connection', color: g.co ? `var(--co-${g.co})` : 'var(--sys-brand)' }))));
  return () => { el.onclick = null; };
}

export default {
  id: 'connect', name: 'Connections', tag: 'Connections', color: 'var(--sys-brand)',
  tagline: 'What the portal reads, and what is not connected',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render: overview }],
};
