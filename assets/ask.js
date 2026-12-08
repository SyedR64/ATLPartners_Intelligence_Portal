/* ATL Partners · Ask: the portfolio assistant.
   Two engines behind one panel:
   • From the portfolio data: questions the five tools' records can answer (counts, top targets, a named airport,
     bids due, the airline concern list) are answered here in the browser from data/atl.json. No network, no key.
   • Claude: open questions go to the hosted assistant (backend/, its address in assets/runtime.json "chatEndpoint")
     when it is live, with what is on screen as context; a data answer can be expanded there too. When the hosted
     assistant is off, Ask says so once and keeps answering from the data.
   Local testing: ?backend=http://127.0.0.1:8787 points this page at a local backend (kept in this browser), ?backend=off turns it off. */

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 0) => Number(v).toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d });
const money = m => m >= 1000 ? `$${fmt(m / 1000, 2)}B` : `$${fmt(m, m < 10 ? 1 : 0)}M`;
const num = v => `<span class="ask-num">${v}</span>`;
const OVR = 'atl-backend';
const MAX_HISTORY = 12, MAX_Q = 2000;

const CO = {
  aa: { name: 'Aero Accessories', what: 'Part 145 MRO acquisition targets', rx: /\baero\b|aero accessories|\bmro\b|repair station|part 145/i },
  ar: { name: 'Arrive Logistics', what: 'carrier universe and target accounts', rx: /arrive|carrier|trucking|\b3pl\b|freight/i },
  tr: { name: 'Trident Solutions', what: 'defense program and contract pipeline', rx: /trident|defen[cs]e|\bbids?\b|program|solicitation|opportunit|contract/i },
  sk: { name: 'SkyMark + Rampmaster', what: 'airport fueling territory', rx: /skymark|rampmaster|airport|refuel|fuel|\bgse\b|egse/i },
  sl: { name: 'SKY Leasing', what: 'fleet and airline health', rx: /sky leasing|\bsky\b|airline|lessee|lease|tails?\b/i },
};
const STATES = { alabama: 'AL', alaska: 'AK', arizona: 'AZ', arkansas: 'AR', california: 'CA', colorado: 'CO', connecticut: 'CT', delaware: 'DE', florida: 'FL', georgia: 'GA', hawaii: 'HI', idaho: 'ID', illinois: 'IL', indiana: 'IN', iowa: 'IA', kansas: 'KS', kentucky: 'KY', louisiana: 'LA', maine: 'ME', maryland: 'MD', massachusetts: 'MA', michigan: 'MI', minnesota: 'MN', mississippi: 'MS', missouri: 'MO', montana: 'MT', nebraska: 'NE', nevada: 'NV', 'new hampshire': 'NH', 'new jersey': 'NJ', 'new mexico': 'NM', 'new york': 'NY', 'north carolina': 'NC', 'north dakota': 'ND', ohio: 'OH', oklahoma: 'OK', oregon: 'OR', pennsylvania: 'PA', 'rhode island': 'RI', 'south carolina': 'SC', 'south dakota': 'SD', tennessee: 'TN', texas: 'TX', utah: 'UT', vermont: 'VT', virginia: 'VA', washington: 'WA', 'west virginia': 'WV', wisconsin: 'WI', wyoming: 'WY' };
const AGENCIES = ['Navy', 'Army', 'USAF', 'NASA', 'DISA', 'Space Force', 'IC', 'Other DoD'];
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];

/* ── reading the question ────────────────────────────────────────────────── */
function stateOf(q, raw) {
  for (const [n, c] of Object.entries(STATES)) if (new RegExp(`\\b${n}\\b`, 'i').test(q)) return c;
  const m = raw.match(/\b(?:in|from|near)\s+([A-Z]{2})\b/) || raw.match(/\b([A-Z]{2})\b(?=\s|$|[?.,])/);
  return m && Object.values(STATES).includes(m[1]) ? m[1] : null;
}
function datasetOf(q) {
  if (/\btargets?\b|\bmro\b|repair|station|shop/i.test(q)) return 'aa';
  if (/carrier|trucking|tier\s*[123]/i.test(q)) return 'ar';
  if (/\bbids?\b|program|opportunit|solicitation|contract|pipeline|team on|no-?go|\bdue\b/i.test(q)) return 'tr';
  if (/airport|refuel|fuel/i.test(q)) return 'sk';
  if (/airline|lessee|concern|watch ?list|drift/i.test(q)) return 'sl';
  return Object.keys(CO).find(k => CO[k].rx.test(q)) || null;
}
const nOf = q => { const m = q.match(/\b(top|best|first|highest|largest|biggest)\s+(\d{1,2})\b/i) || q.match(/\b(\d{1,2})\s+(best|top|highest|largest|biggest)\b/i); const w = q.match(/\b(three|five|ten)\b/i); return m ? +(m[2].match(/\d/) ? m[2] : m[1]) : w ? { three: 3, five: 5, ten: 10 }[w[1].toLowerCase()] : null; };

/* ── answers from the data ───────────────────────────────────────────────── */
const tbl = (head, rows, numCols = []) => `<div class="ask-tbl"><table><thead><tr>${head.map((h, i) => `<th class="${numCols.includes(i) ? 'n' : ''}">${h}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, i) => `<td class="${numCols.includes(i) ? 'n' : ''}">${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const links = (...ls) => `<div class="ask-links">${ls.filter(Boolean).map(([h, t]) => `<a class="ask-link" href="${h}">${esc(t)} →</a>`).join('')}</div>`;
const geoLink = r => r.lat != null ? [`#globe?lat=${r.lat}&lng=${r.lng}&zoom=${r.geo ? 4 : 8}&label=${encodeURIComponent(r.name)}`, 'Show on the globe'] : null;

function filterSet(ds, d, q, raw) {
  let rows = d[ds].slice(), notes = [];
  const st = stateOf(q, raw);
  if (st && ['aa', 'ar', 'sk'].includes(ds)) { rows = rows.filter(r => r.state === st); notes.push(`in ${st}`); }
  if (ds === 'tr') {
    const ag = AGENCIES.find(a => new RegExp(`\\b${a.replace(' ', '\\s*')}\\b`, 'i').test(q) || (a === 'USAF' && /air force/i.test(q)));
    if (ag) { rows = rows.filter(r => r.agency === ag); notes.push(ag); }
    if (/team on|teaming|worth teaming|\bteam\b/i.test(q)) { rows = rows.filter(r => r.rec === 'Team'); notes.push('marked Team'); }
    if (/no-?go/i.test(q)) { rows = rows.filter(r => r.rec === 'No-Go'); notes.push('marked No-Go'); }
    const mi = MONTHS.findIndex(m => q.includes(m)); if (mi >= 0) { const mm = String(mi + 1).padStart(2, '0'); rows = rows.filter(r => r.due?.slice(5, 7) === mm); notes.push(`due in ${MONTHS[mi][0].toUpperCase() + MONTHS[mi].slice(1)}`); }
  }
  if (ds === 'ar') { const t = q.match(/tier\s*([123])/i); if (t) { rows = rows.filter(r => r.tier === 'Tier ' + t[1]); notes.push('Tier ' + t[1]); } }
  if (ds === 'sl') { const dr = ['concern', 'watch', 'improving', 'stable'].find(x => q.includes(x)); if (dr) { rows = rows.filter(r => r.drift.toLowerCase() === dr); notes.push(`${dr} credit drift`); } if (/current|custom|lessee/i.test(q)) { rows = rows.filter(r => r.status === 'Current'); notes.push('current SKY lessees'); } }
  if (ds === 'sk') { if (/large hub/i.test(q)) { rows = rows.filter(r => r.hub === 'Large Hub'); notes.push('large hubs'); } if (/committed/i.test(q)) { rows = rows.filter(r => r.egse === 'Committed'); notes.push('eGSE committed'); } }
  return { rows, notes };
}
const SORT = { aa: (a, b) => b.fit - a.fit, ar: (a, b) => a.rank - b.rank, tr: (a, b) => b.fit - a.fit || b.value_m - a.value_m, sk: (a, b) => b.score - a.score, sl: (a, b) => b.score - a.score };
const LIST = {
  // name first, with the place or context as a small second line, so a table fits the 400px panel
  aa: rs => tbl(['Target', 'Ratings', 'Emp', 'Fit'], rs.map(r => [`${esc(r.name)}<small>${esc(r.city)}, ${r.state}</small>`, r.ratings.join(' '), num(r.emp), num(r.fit)]), [2, 3]),
  ar: rs => tbl(['Carrier', 'Tier', 'Est. rev'], rs.map(r => [`${esc(r.name)}<small>${esc(r.city)}, ${r.state}</small>`, r.tier, num(money(r.rev_m))]), [2]),
  tr: rs => tbl(['Program', 'Value', 'Due', 'Fit'], rs.map(r => [`${esc(r.name.length > 70 ? r.name.slice(0, 68) + '…' : r.name)}<small>${esc(r.agency)}</small>`, num(money(r.value_m)), num(r.due), num(r.fit)]), [1, 2, 3]),
  sk: rs => tbl(['Airport', 'Fuel k gal/d', 'Score'], rs.map(r => [`<b>${r.code}</b> ${esc(r.name)}<small>${esc(r.city)}, ${r.state} · ${esc(r.hub)}</small>`, num(fmt(r.fuel_k)), num(r.score)]), [1, 2]),
  sl: rs => tbl(['Airline', 'Fleet', 'SKY a/c', 'Score'], rs.map(r => [`${esc(r.name)}<small>${esc(r.country)} · ${esc(r.drift)}</small>`, num(fmt(r.fleet)), num(r.sky_ac), num(r.score)]), [1, 2, 3]),
};
const NOUN = { aa: ['target', 'targets'], ar: ['carrier', 'carriers'], tr: ['opportunity', 'opportunities'], sk: ['airport', 'airports'], sl: ['airline', 'airlines'] };
const nounN = (ds, n) => `${fmt(n)} ${NOUN[ds][n === 1 ? 0 : 1]}`;

function overview(id, d) {
  const rs = d[id], top = rs.slice().sort(SORT[id]).slice(0, 5);
  const facts = {
    aa: () => `${num(fmt(rs.length))} dual-certified repair stations scored for fit; ${num(rs.filter(r => r.fit >= 85).length)} score 85+, ${num(rs.filter(r => ['FL', 'NY', 'PA'].includes(r.state)).length)} sit in Aero's FL, NY and PA footprint.`,
    ar: () => `${num(fmt(rs.length))} US carriers, ${num(rs.filter(r => r.tier === 'Tier 1').length)} of them Tier 1 (1,000+ power units, named account executive).`,
    tr: () => `${num(fmt(rs.length))} open opportunities worth ${num(money(rs.reduce((s, r) => s + r.value_m, 0)))}; ${num(rs.filter(r => r.rec === 'Team').length)} marked Team. Most are due in April and May 2026.`,
    sk: () => `${num(fmt(rs.length))} airports burning about ${num(fmt(rs.reduce((s, r) => s + r.fuel_k, 0) / 1000, 1) + 'M')} gallons of jet fuel a day; ${num(rs.filter(r => r.score >= 85).length)} score 85+ for new refuelers.`,
    sl: () => `${num(fmt(rs.length))} airlines scored for placement; ${num(rs.filter(r => r.status === 'Current').length)} are current SKY lessees and ${num(rs.filter(r => r.drift === 'Concern').length)} are on the credit concern list.`,
  }[id]();
  const pc = portcoOf(d.firm, id);
  return { html: `<p><b>${CO[id].name}</b>: ${CO[id].what}. ${facts}</p>${pc ? `<p>${portcoLine(pc)}</p>` : ''}<p class="ask-cap">Top 5</p>${LIST[id](top)}${links([`#${id}`, `Open ${CO[id].name}`], id !== 'tr' ? [`#globe?show=${id}`, 'On the globe'] : null)}`,
    text: `${CO[id].name}: ${CO[id].what}.` };
}

function findRecord(q, d) {
  const n = q.toLowerCase().replace(/^(tell me about|what about|who is|what is|show me|show|find|look up|about)\s+/, '').replace(/[?.!]+$/, '').trim();
  if (n.length < 3) return null;
  const pools = [['aa', d.aa, r => r.name], ['sk', d.sk, r => r.name], ['sk', d.sk, r => r.code], ['ar', d.ar, r => r.name], ['sl', d.sl, r => r.name], ['sl', d.sl, r => r.iata], ['tr', d.tr, r => r.name]];
  for (const [ds, rows, key] of pools) { const r = rows.find(x => key(x) && key(x).toLowerCase() === n); if (r) return [ds, r]; }
  if (n.length < 4) return null;
  for (const [ds, rows, key] of pools) { const r = rows.find(x => key(x) && key(x).length > 3 && (key(x).toLowerCase().includes(n) || n.includes(key(x).toLowerCase()))); if (r) return [ds, r]; }
  return null;
}
function recordCard(ds, r, d) {
  const rank = (arr, cmp) => arr.slice().sort(cmp).indexOf(r) + 1;
  const rows = {
    aa: () => [['Place', `${r.city}, ${r.state}`], ['Fit score', `${r.fit} · #${rank(d.aa, SORT.aa)} of ${d.aa.length}`], ['Ratings', r.ratings.join(', ')], ['Employees', fmt(r.emp)], ['Ownership', r.own]],
    ar: () => [['HQ', `${r.city}, ${r.state}`], ['Tier', r.tier], ['Rank', `#${r.rank} of ${d.ar.length}`], ['Est. fleet revenue', money(r.rev_m)], ['Vertical', r.vertical]],
    tr: () => [['Agency', `${r.agency} · ${r.office}`], ['Value', money(r.value_m)], ['Due', r.due], ['Vehicle', r.vehicle], ['Incumbent', r.incumbent], ['Trident role · call', `${r.role} · ${r.rec}`], ['Fit', r.fit]],
    sk: () => [['Place', `${r.city}, ${r.state}`], ['Hub', `${r.hub} · ${r.operator}`], ['Jet fuel', `${fmt(r.fuel_k)}k gal/day`], ['Fleet age (est.)', `${r.fleet_age} yrs`], ['eGSE', r.egse], ['Score', `${r.score} · #${rank(d.sk, SORT.sk)} of ${d.sk.length}`], ['Next step', r.next]],
    sl: () => [['Country', r.country], ['Fleet', `${fmt(r.fleet)} · ${r.nb_pct}% narrowbody`], ['SKY aircraft', r.sky_ac], ['Next SKY expiry', r.expiry || 'none'], ['Credit drift', r.drift], ['Placement score', r.score], ['Status', r.status]],
  }[ds]();
  const name = ds === 'sk' ? `${r.code} · ${r.name}` : r.name;
  const q = ds === 'sk' ? r.code : ds === 'tr' ? r.name.slice(0, 40) : r.name;
  return { html: `<div class="ask-rec" data-co="${ds}"><div class="ask-rec-h"><span class="ask-dot"></span>${esc(name)}</div><dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div>${links([`#${ds}?q=${encodeURIComponent(q)}`, `Open in ${CO[ds].name}`], geoLink(r))}`,
    text: `${name} (${CO[ds].name}): ${rows.map(([k, v]) => `${k} ${v}`).join('; ')}.` };
}

/* ── ATL Partners itself: reported facts from data/firm.json, each with a date and a source ── */
const usd = v => typeof v !== 'number' ? 'undisclosed' : v >= 1e9 ? `$${fmt(v / 1e9, 2)}B` : `$${fmt(v / 1e6, 0)}M`;
const host = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return ''; } };
const srcLink = u => u && /^https:\/\//.test(u) ? ` <a class="ask-inline" href="${esc(u)}" target="_blank" rel="noopener">${esc(host(u))}</a>` : '';
const asOf = f => `<p class="ask-cap">Reported · as of ${esc(f.as_of || '')}</p>`;
const portcoOf = (f, id) => (f?.portcos || []).find(c => { const n = (c.name || '').toLowerCase(); return { aa: /aero accessories/, ar: /arrive/, tr: /trident/, sk: /skymark|rampmaster/, sl: /sky leasing/ }[id]?.test(n); });
const portcoLine = c => c ? `ATL ${c.status && c.status !== 'current' ? `(${esc(c.status)}) ` : ''}invested ${esc(c.invested || '?')}${c.fund ? ` from ${esc(c.fund)}` : ''}${(c.add_ons || []).length ? `; ${num((c.add_ons || []).length)} add-on${c.add_ons.length > 1 ? 's' : ''}` : ''}.${srcLink(c.source)}` : '';

function firmAnswer(q, d) {
  const f = d.firm; if (!f) return null;
  if (/\baum\b|assets under management|how (big|large) is atl|capital (managed|under)|\bfunds?\b(?! of)|fund (i{1,3}|1|2|3)\b|dry powder/.test(q)) {
    const a = f.aum || {}, funds = f.funds || [];
    return { html: `${asOf(f)}${a.value_usd ? `<p>ATL Partners: ${num(usd(a.value_usd))} ${esc(a.kind || 'AUM')}, as of ${esc(a.as_of || '?')}.${srcLink(a.source)}</p>` : '<p>No current AUM figure is on file.</p>'}${funds.length ? tbl(['Fund', 'Vintage', 'Size', 'Status'], funds.map(x => [`${esc(x.name)}${srcLink(x.source)}`, esc(x.vintage ?? ''), num(usd(x.size_usd)), esc(x.status || '')]), [2]) : ''}`,
      text: a.value_usd ? `ATL AUM ${usd(a.value_usd)} (${a.kind || ''}, ${a.as_of || ''}).` : 'No AUM on file.' };
  }
  if (/\b(deals?|acquisitions?|acquired|exits?|exited|add-?ons?|bought|sold|transactions?)\b/.test(q) && !/\bbids?\b|opportunit|contract|targets?\b/.test(q)) {
    const yr = (q.match(/\b(20\d\d)\b/) || [])[1];
    let ds = (f.deals || []).slice().sort((a, b) => String(b.date).localeCompare(String(a.date)));
    if (yr) ds = ds.filter(x => String(x.date).startsWith(yr));
    if (/\bexit/.test(q)) ds = ds.filter(x => /exit/.test(x.type || ''));
    else if (/add-?on/.test(q)) ds = ds.filter(x => /add-on/.test(x.type || ''));
    if (!ds.length) return { html: `${asOf(f)}<p>No ${yr ? yr + ' ' : ''}deals of that kind are on file.</p>`, text: 'None on file.' };
    return { html: `${asOf(f)}<p>${num(ds.length)} deal${ds.length > 1 ? 's' : ''}${yr ? ' in ' + yr : ''}, newest first.</p>${tbl(['Date', 'Deal', 'Value'], ds.slice(0, 12).map(x => [esc(x.date || ''), `${esc(x.company || '')}<small>${esc(x.type || '')}${x.counterparty ? ' · ' + esc(x.counterparty) : ''}${srcLink(x.source)}</small>`, num(usd(x.value_usd))]), [2])}`,
      text: ds.slice(0, 12).map(x => `${x.date} ${x.type} ${x.company}`).join('; ') + '.' };
  }
  if (/portfolio compan|portcos?\b|what does atl own|who does atl own|atl'?s (companies|portfolio)\b|\bholdings\b/.test(q)) {
    const cs = f.portcos || [];
    return { html: `${asOf(f)}<p>${num(cs.filter(c => c.status === 'current').length)} current portfolio companies on file${cs.some(c => c.status !== 'current') ? `, plus ${num(cs.filter(c => c.status !== 'current').length)} partly or fully exited` : ''}.</p>${tbl(['Company', 'Invested', 'Status'], cs.map(c => [`${esc(c.name)}<small>${esc(c.what || '')}${srcLink(c.source)}</small>`, esc(c.invested || '?'), esc(c.status || '')]))}`,
      text: cs.map(c => `${c.name} (${c.status})`).join('; ') + '.' };
  }
  return null;
}

function grounded(raw, d) {
  const q = raw.toLowerCase().trim();
  if (/^(hi|hello|hey|help|what can you do|\?)\b/.test(q)) return { html: `<p>I answer from the five tools' records: Aero's MRO targets, Arrive's carriers, Trident's defense bids, SkyMark's airports and SKY's airlines.</p><p>Try “top 5 targets in Florida”, “Navy bids due in May”, “airports in Texas” or a name like “Ryanair”.</p>`, text: 'Help.' };
  const fa = firmAnswer(q, d); if (fa) return fa;
  // a named company, on its own or "tell me about"
  const coOnly = Object.keys(CO).find(k => new RegExp(`^(tell me about |about |what is |overview of |how is )?(${CO[k].name.replace('+', '\\+')}|${k === 'sk' ? 'skymark|rampmaster' : k === 'sl' ? 'sky leasing|sky' : k === 'aa' ? 'aero' : k === 'ar' ? 'arrive' : 'trident'})( doing| overview)?[?.!]*$`, 'i').test(q));
  if (coOnly) return overview(coOnly, d);
  // a named record
  if (!/\b(how many|top|best|which|list|count)\b/.test(q)) { const hit = findRecord(q, d); if (hit) return recordCard(hit[0], hit[1], d); }
  const ds = datasetOf(q);
  if (!ds) { const hit = findRecord(q, d); return hit ? recordCard(hit[0], hit[1], d) : null; }
  const { rows, notes } = filterSet(ds, d, q, raw);
  const where = notes.length ? ` ${notes.join(', ')}` : '';
  if (/how many|number of|count/.test(q)) {
    const by = { aa: 'state', ar: 'tier', tr: 'agency', sk: 'hub', sl: 'region' }[ds];
    const c = {}; rows.forEach(r => { c[r[by]] = (c[r[by]] || 0) + 1; });
    const top = Object.entries(c).sort((a, b) => b[1] - a[1]).slice(0, 6);
    return { html: `<p>${num(nounN(ds, rows.length))}${esc(where)}.</p>${rows.length && top.length > 1 ? tbl([by[0].toUpperCase() + by.slice(1), 'Count'], top.map(([k, v]) => [esc(k), num(v)]), [1]) : ''}${links([`#${ds}`, `Open ${CO[ds].name}`])}`, text: `${rows.length} ${NOUN[ds][1]}${where}.` };
  }
  // a list only when the question asks for one (list words, a filter that matched, or a bare few words like "Navy bids");
  // anything else ("what is the weather like for bids?") goes to Claude, or gets the honest "beyond the records" reply
  const listy = /\b(top|best|biggest|largest|highest|which|list|show|all|due|soon|ranked?|targets?)\b/.test(q) || notes.length || q.split(/\s+/).length <= 4;
  if (!listy) return null;
  if (!rows.length) return { html: `<p>No ${NOUN[ds][1]}${esc(where)} in ${CO[ds].name}'s data.</p>${links([`#${ds}`, `Open ${CO[ds].name}`])}`, text: `None${where}.` };
  const n = Math.min(nOf(q) || (/\b(list|all|which)\b/.test(q) ? 10 : 5), 15);
  const sorted = ds === 'tr' && /\bdue\b|soon|deadline/.test(q) ? rows.slice().sort((a, b) => (a.due || '').localeCompare(b.due || '')) : rows.slice().sort(SORT[ds]);
  const by = ds === 'tr' && /\bdue\b|soon|deadline/.test(q) ? 'soonest due' : { aa: 'fit score', ar: 'rank', tr: 'fit, then value', sk: 'opportunity score', sl: 'placement score' }[ds];
  const pick = sorted.slice(0, n);
  return { html: `<p>${rows.length > n ? `Top ${num(n)} of ${num(nounN(ds, rows.length))}` : num(nounN(ds, rows.length))}${esc(where)}, by ${by}.</p>${LIST[ds](pick)}${links([`#${ds}`, `Open ${CO[ds].name}`], ds !== 'tr' ? [`#globe?show=${ds}`, 'On the globe'] : null)}`,
    text: `${pick.map(r => r.name).join('; ')}.` };
}

/* ── the hosted assistant ────────────────────────────────────────────────── */
const Backend = {
  endpoint: null, llm: false, checked: false,
  async discover() {
    if (this.checked) return this.llm;
    this.checked = true;
    let ep = null;
    try {
      const q = new URLSearchParams(location.search).get('backend');
      if (q === 'off') { localStorage.removeItem(OVR); return false; }
      if (q && /^https?:\/\/[^\s]+$/i.test(q)) localStorage.setItem(OVR, q.replace(/\/+$/, ''));
      ep = localStorage.getItem(OVR);
    } catch { /* private mode */ }
    if (!ep) { try { const r = await fetch('assets/runtime.json', { cache: 'no-cache' }); ep = r.ok ? (await r.json()).chatEndpoint : null; } catch { ep = null; } }
    if (!ep) return false;
    this.endpoint = String(ep).replace(/\/+$/, '');
    try { const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 6000); const r = await fetch(this.endpoint + '/health', { signal: ctl.signal }); clearTimeout(t); this.llm = r.ok && !!(await r.json()).llm; } catch { this.llm = false; }
    return this.llm;
  },
  async *chat(body) {
    const r = await fetch(this.endpoint + '/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) { let m = 'The assistant is unavailable right now.'; try { m = (await r.json()).message || m; } catch { /* not JSON */ } throw new Error(m); }
    const rd = r.body.getReader(), dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await rd.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i; while ((i = buf.indexOf('\n\n')) >= 0) {
        const ev = buf.slice(0, i); buf = buf.slice(i + 2);
        for (const line of ev.split('\n')) if (line.startsWith('data:')) {
          let m; try { m = JSON.parse(line.slice(5).trim()); } catch { continue; }
          if (m.type === 'text') yield m.text; else if (m.type === 'error') throw new Error(m.message || 'The answer stopped early.'); else if (m.type === 'done') return;
        }
      }
    }
  },
};

/* a small, safe Markdown subset for Claude's answers: escape first, then paragraphs, lists, tables, bold, code, links */
function md(src) {
  const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[([^\]]+)\]\((#[^)\s]+|https:\/\/[^)\s]+)\)/g, (m, t, h) => `<a class="ask-inline" href="${h}"${h.startsWith('#') ? '' : ' target="_blank" rel="noopener"'}>${t}</a>`);
  const lines = String(src).replace(/\r/g, '').split('\n'), out = [];
  for (let i = 0; i < lines.length;) {
    const l = lines[i];
    if (/^\s*\|.*\|\s*$/.test(l) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || '')) {
      const cells = x => x.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
      const head = cells(l); i += 2; const body = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) body.push(cells(lines[i++]));
      out.push(`<div class="ask-tbl"><table><thead><tr>${head.map(h => `<th>${inline(h)}</th>`).join('')}</tr></thead><tbody>${body.map(r => `<tr>${r.map(c => `<td class="${/^[$\d.,%+\-–kKMB ]+$/.test(c) ? 'n' : ''}">${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    } else if (/^\s*([-*]|\d+\.)\s+/.test(l)) {
      const ordered = /^\s*\d+\./.test(l), items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s+/, ''));
      out.push(`<${ordered ? 'ol' : 'ul'}>${items.map(x => `<li>${inline(x)}</li>`).join('')}</${ordered ? 'ol' : 'ul'}>`);
    } else if (/^#{1,4}\s+/.test(l)) { out.push(`<p class="ask-cap">${inline(l.replace(/^#+\s+/, ''))}</p>`); i++; }
    else if (!l.trim()) i++;
    else { const p = [lines[i++]]; while (i < lines.length && lines[i].trim() && !/^\s*([-*]|\d+\.)\s+|^\s*\||^#{1,4}\s/.test(lines[i])) p.push(lines[i++]); out.push(`<p>${p.map(inline).join('<br>')}</p>`); }
  }
  return out.join('');
}

/* ── the panel ───────────────────────────────────────────────────────────── */
const SUGGEST = ['Best 3 acquisition targets for Aero', 'Which Trident bids should we team on?', 'Top airports in Texas', 'Which airlines are on the concern list?', 'How many Tier 1 carriers?'];

function mount({ panel, button, live, data, onOpen, context }) {
  const history = [];
  let open = false, docked = false, busy = false, said = false;
  panel.innerHTML = `
    <div class="side-head"><b>Ask</b><span class="ask-engine" id="ask-engine">Portfolio data</span><button class="sys-btn sys-btn--ghost sys-btn--icon" type="button" data-close aria-label="Close"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="m4 4 8 8M12 4l-8 8"/></svg></button></div>
    <div class="ask-body" aria-live="polite">
      <div class="ask-intro"><p>Ask about the five companies: targets, carriers, bids, airports and airlines.</p>
        <div class="ask-sugg">${SUGGEST.map((s, i) => `<button type="button" class="${i ? 'sys-chip' : 'sys-chip chip-lead'}" data-q="${esc(s)}">${esc(s)}${i ? '' : ' →'}</button>`).join('')}</div></div>
      <div class="ask-thread"></div>
    </div>
    <form class="ask-form"><textarea rows="1" name="q" maxlength="${MAX_Q}" placeholder="Ask about the portfolio" aria-label="Your question"></textarea><button class="sys-btn sys-btn--icon ask-send" aria-label="Send"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg></button></form>
    <p class="ask-foot" id="ask-foot">Answers come from the tools' records. Illustrative model data.</p>`;
  const body = panel.querySelector('.ask-body'), thread = panel.querySelector('.ask-thread'), form = panel.querySelector('.ask-form'), ta = form.q;
  const launch = document.createElement('button');
  launch.type = 'button'; launch.className = 'ask-launch'; launch.innerHTML = '<img src="atl_logo.png" alt=""><span>Ask</span><kbd class="sys-kbd">⌘J</kbd>';
  launch.setAttribute('aria-label', 'Ask about the portfolio'); document.body.appendChild(launch);

  const engine = () => {
    const on = Backend.llm;
    panel.querySelector('#ask-engine').textContent = on ? 'Data + Claude' : 'Portfolio data';
    panel.querySelector('#ask-foot').textContent = on ? 'Data answers come from the tools\' records; open questions go to Claude. Illustrative model data.' : 'Answers come from the tools\' records. Illustrative model data.';
    live.classList.toggle('sys-dot--live', on); live.title = on ? 'Claude is on' : 'Answers from the portfolio data';
  };
  engine();
  Backend.discover().then(engine);

  const sync = () => { launch.hidden = open || docked; button.setAttribute('aria-expanded', open); button.classList.toggle('on', open); panel.classList.toggle('open', open); panel.setAttribute('aria-hidden', !open); document.body.classList.toggle('ask-open', open); };
  sync();
  const scroll = () => { body.scrollTop = body.scrollHeight; };

  function bubble(role, html, cls = '') {
    const el = document.createElement('div'); el.className = `ask-msg ask-${role} ${cls}`; el.innerHTML = html; thread.appendChild(el); panel.querySelector('.ask-intro').hidden = true; scroll(); return el;
  }
  const label = (t, kind) => `<div class="ask-src ask-src--${kind}">${t}</div>`;

  async function viaClaude(q, el, lead = '') {
    const ctx = context?.() || {};
    let out = '';
    el.innerHTML = `${lead}${label('Claude', 'llm')}<div class="ask-md"><span class="ask-typing"><i></i><i></i><i></i></span></div>`;
    const box = el.querySelector('.ask-md');
    try {
      for await (const t of Backend.chat({ question: q.slice(0, MAX_Q), messages: history.slice(-MAX_HISTORY), context: { view: ctx.view || '', screen: (ctx.screen || '').slice(0, 12000) } })) { out += t; box.innerHTML = md(out); scroll(); }
      if (!out) box.innerHTML = '<p>No answer came back. Try again in a moment.</p>';
      return out;
    } catch (e) { box.innerHTML = `<p class="ask-err">${esc(e.message || 'The assistant is unavailable right now.')}</p>`; return ''; }
  }

  async function answer(q) {
    if (busy) return; q = q.trim(); if (!q) return;
    busy = true; form.classList.add('busy');
    bubble('user', esc(q));
    const el = bubble('bot', '<span class="ask-typing"><i></i><i></i><i></i></span>');
    let d = null; try { d = await data(); } catch { /* data later */ }
    await Backend.discover(); engine();
    const g = d ? grounded(q, d) : null;
    let text = '';
    if (g) {
      el.innerHTML = label('From the portfolio data', 'data') + g.html + (Backend.llm ? '<button type="button" class="ask-more">Ask Claude for more</button>' : '');
      text = g.text;
      el.querySelector('.ask-more')?.addEventListener('click', async ev => { ev.target.remove(); const more = bubble('bot', ''); const t = await viaClaude(`${q}\n\n(Expand on this, using the portfolio data.)`, more); if (t) history.push({ role: 'assistant', content: t }); });
    } else if (Backend.llm) {
      text = await viaClaude(q, el);
    } else {
      el.innerHTML = label('From the portfolio data', 'data') + `<p>That one is beyond what the tools' records can answer here.${said ? '' : ' Open questions go to Claude once the hosted assistant is switched on.'}</p><p>Try a company, a name, or “top 5 …”, “how many …”, “… due in May”.</p>`;
      said = true; text = 'No data answer.';
    }
    history.push({ role: 'user', content: q }, { role: 'assistant', content: text || '(no answer)' });
    while (history.length > MAX_HISTORY) history.shift();
    busy = false; form.classList.remove('busy'); scroll();
  }

  form.addEventListener('submit', e => { e.preventDefault(); if (busy) return; /* keep the text until the current answer is done */ const q = ta.value; ta.value = ''; ta.style.height = ''; answer(q); });
  ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  ta.addEventListener('input', () => { ta.style.height = ''; ta.style.height = Math.min(ta.scrollHeight, 140) + 'px'; });
  panel.addEventListener('click', e => {
    const s = e.target.closest('[data-q]'); if (s) return answer(s.dataset.q);
    if (e.target.closest('[data-close]')) api.close();
    const a = e.target.closest('a[href^="#"]'); if (a && matchMedia('(max-width:900px)').matches) api.close();
  });
  button.addEventListener('click', () => api.toggle());
  launch.addEventListener('click', () => api.open());

  const api = {
    open(q) { if (!open) { open = true; onOpen?.(); sync(); } if (q) answer(q); else requestAnimationFrame(() => ta.focus()); },
    close() { open = false; sync(); },
    toggle() { open ? api.close() : api.open(); },
    isOpen: () => open,
    setDocked(v) { docked = !!v; sync(); },
  };
  return api;
}

export const Ask = { mount, grounded, md };
