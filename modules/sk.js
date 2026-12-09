/* SkyMark + Rampmaster: Overview (reported facts and the tool's sample figures) and the company's tool. Shape: modules/company-links.js. */
import { companyModule } from './company-links.js?v=20261209l';

export default companyModule({
  id: 'sk', name: 'SkyMark + Rampmaster', tag: 'Ground support', tagline: 'Aviation refuelers and ground support equipment',
  tool: {
    file: 'tools/skymark-rampmaster.html', label: 'Airport fueling territory', record: 'Airport', search: '#search',
    sources: [['FAA Airport Master Record', 'Public-use airports and their operations.'], ['NATA FBO directory, ICAO and BTS T-100', 'Operators and traffic.']],
    method: 'Fuel demand is a proxy from traffic. Fleet age and recommendations are illustrative.',
  },
  kpis: rows => [
    { label: 'Airports scored', value: String(rows.length), sub: 'US commercial and cargo airports' },
    { label: 'Pursue now', value: String(rows.filter(r => String(r.rec).startsWith('Pursue')).length), sub: 'Highest opportunity score' },
    { label: 'Committed to electric equipment', value: String(rows.filter(r => r.egse === 'Committed').length), sub: 'Ground-equipment signal' },
  ],
  flagged: {
    title: 'Pursue now',
    rows: rows => rows.filter(r => String(r.rec).startsWith('Pursue')).sort((a, b) => b.score - a.score),
    line: r => ({ name: `${r.code} · ${r.name}`, sub: `${r.city}, ${r.state}`, value: `Score ${r.score}` }),
  },
});
