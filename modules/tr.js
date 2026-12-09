/* Trident Solutions: Overview (reported facts and the tool's sample figures) and the company's tool. Shape: modules/company-links.js. */
import { companyModule, day } from './company-links.js?v=20261209f';

export default companyModule({
  id: 'tr', name: 'Trident Solutions', tag: 'Defense', tagline: 'Engineering and technology for national security',
  tool: {
    file: 'tools/trident-solutions.html', label: 'Federal opportunities', record: 'Opportunity', search: '#searchbox',
    sources: [['SAM.gov', 'Solicitations posted in the 180 days to Apr 2026.'], ['USASpending.gov and FPDS', 'Award history and incumbents.'], ['SBIR.gov and GAO decisions', 'Small-business awards and protests.']],
    method: "Fit scores and pursue calls are illustrative. They do not reflect Trident's actual priorities.",
  },
  kpis: rows => [
    { label: 'Federal opportunities', value: String(rows.length), sub: 'Posted in the 180 days to Apr 2026' },
    { label: 'Recommended to team', value: String(rows.filter(r => r.rec === 'Team').length), sub: 'The rest are no-go' },
    { label: 'Value screened', value: `$${(rows.reduce((s, r) => s + (r.value_m || 0), 0) / 1000).toFixed(1)}B`, sub: 'All opportunities' },
  ],
  flagged: {
    title: 'Recommended to team',
    rows: rows => rows.filter(r => r.rec === 'Team').sort((a, b) => b.fit - a.fit),
    line: r => ({ name: r.name, sub: `${r.agency} · due ${day(r.due)}`, value: `Fit ${r.fit}` }),
  },
});
