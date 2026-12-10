/* Aero Accessories: Overview (reported facts and the tool's sample figures) and the company's tool. Shape: modules/company-links.js. */
import { companyModule } from './company-links.js?v=20261210b';

export default companyModule({
  id: 'aa', name: 'Aero Accessories', tag: 'MRO', tagline: 'Independent repair for aircraft components',
  tool: {
    file: 'tools/aero-accessories.html', label: 'Repair-station targets', record: 'Repair station', search: '#search',
    sources: [['EASA list of US Part 145 repair stations', 'Dual FAA and EASA certified stations: name, city, state, approval.'], ['Illustrative overlays', 'Ratings from name keywords, employee counts and ownership.']],
    method: "Fit blends rating overlap with Aero Accessories' focus (accessories, instruments, avionics), size, ownership and how well a station fills a gap in its footprint (Florida, New York, Pennsylvania).",
  },
  kpis: rows => [
    { label: 'Repair-station targets', value: String(rows.length), sub: 'Independent Part 145 stations' },
    { label: 'Fit 80 or higher', value: String(rows.filter(r => r.fit >= 80).length), sub: 'Of the targets scored' },
    { label: 'States covered', value: String(new Set(rows.map(r => r.state)).size), sub: 'Where the targets are' },
  ],
  flagged: {
    title: 'Best fit',
    rows: rows => rows.slice().sort((a, b) => b.fit - a.fit),
    line: r => ({ name: r.name, sub: `${r.city}, ${r.state}`, value: `Fit ${r.fit}` }),
  },
});
