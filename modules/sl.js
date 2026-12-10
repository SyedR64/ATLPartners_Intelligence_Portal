/* SKY Leasing: Overview (reported facts and the tool's sample figures) and the company's tool. Shape: modules/company-links.js. */
import { companyModule } from './company-links.js?v=20261210b';

const watch = r => r.drift === 'Watch' || r.drift === 'Concern';
export default companyModule({
  id: 'sl', name: 'SKY Leasing', tag: 'Aircraft', tagline: 'Commercial aircraft leasing',
  tool: {
    file: 'tools/sky-leasing.html', label: 'Airline placements', record: 'Airline', search: '#search-box',
    sources: [['FAA registry', 'Next-generation narrowbody aircraft (737 MAX and A320neo) and their owner-trustees.'], ['ICAO and BTS T-100', 'The airline universe.']],
    method: 'Lease expiries, credit drift and placement scores are made-up composites for illustration, not forecasts. Placement blends narrowbody share, capacity added, regional growth, whether SKY already leases to the airline, and credit drift.',
  },
  kpis: rows => [
    { label: 'Airlines scored', value: String(rows.length), sub: 'For aircraft placement' },
    { label: 'Current lessees', value: String(rows.filter(r => r.status === 'Current').length), sub: 'Airlines flying SKY aircraft' },
    { label: 'Credit on watch', value: String(rows.filter(watch).length), sub: 'Watch or concern' },
  ],
  flagged: {
    title: 'Credit on watch',
    rows: rows => rows.filter(watch).sort((a, b) => (a.drift === 'Concern' ? 0 : 1) - (b.drift === 'Concern' ? 0 : 1) || b.score - a.score),
    line: r => ({ name: r.name, sub: `${r.country} · ${r.status}`, value: r.drift, tone: r.drift === 'Concern' ? 'bad' : 'warn' }),
  },
});
