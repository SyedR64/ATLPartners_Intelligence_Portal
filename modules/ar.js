/* Arrive Logistics: Overview (reported facts and the tool's sample figures) and the company's tool. Shape: modules/company-links.js. */
import { companyModule } from './company-links.js?v=20261209f';

export default companyModule({
  id: 'ar', name: 'Arrive Logistics', tag: 'Freight', tagline: 'Freight brokerage and truckload services',
  tool: {
    file: 'tools/arrive-logistics.html', label: 'Carrier accounts', record: 'Carrier', search: '#search-box',
    sources: [['FMCSA Company Census File', 'Active US for-hire carriers with 100 to 25,000 trucks, pulled Apr 2026.'], ['MCS-150 filings', 'Annual mileage, operation and cargo classes.']],
    method: 'Score: fleet size rank (50%), estimated revenue band (25%), cargo fit with van, reefer and flatbed (15%), annual mileage (10%). Fleet revenue is trucks × $200K, an estimate, not reported revenue. Verticals come from carrier names and are directional only.',
  },
  kpis: rows => [
    { label: 'Carriers screened', value: String(rows.length), sub: 'Active US for-hire carriers' },
    { label: 'Tier 1 carriers', value: String(rows.filter(r => r.tier === 'Tier 1').length), sub: 'Highest priority' },
    { label: 'Fleet revenue, est.', value: `$${(rows.reduce((s, r) => s + (r.rev_m || 0), 0) / 1000).toFixed(1)}B`, sub: 'Trucks × $200K, not reported' },
  ],
  flagged: {
    title: 'Largest Tier 1 carriers',
    rows: rows => rows.filter(r => r.tier === 'Tier 1').sort((a, b) => b.rev_m - a.rev_m),
    line: r => ({ name: r.name, sub: `${r.city}, ${r.state}`, value: `$${Math.round(r.rev_m).toLocaleString('en-US')}M est.` }),
  },
});
