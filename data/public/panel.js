/* Public records panel for the five tool pages: real FAA, BTS, FMCSA, USAspending and SBA records beside each tool's sample data.
   Loaded by each tool page with <script src="../data/public/panel.js" data-tool="aa" defer></script>. Reads data/public/web/*.json
   (built by data/public/fetch/*.py; every file carries its source, retrieval date and the publisher's as-of date) and adds a
   "Public records" button that opens a drawer with one tab per dataset. Nothing is computed here except sorting and filtering.
   Raw identifiers (certificate, DOT, UEI, award numbers) are never shown. Author: Syed Rahman. */
(function () {
  'use strict';
  const me = document.currentScript;
  const TOOL = me && me.dataset.tool;
  if (!TOOL || document.getElementById('pub-btn')) return;
  const BASE = new URL('./web/', me.src).href;

  const TRADE_FRAME = 'Trade statistics and public lists only: US shipment-level (bill of lading) data is sold, not published, so nothing here names a US importer per shipment.';
  const n0 = v => (v == null || v === '' ? null : Number(v));
  const int = v => (n0(v) == null || isNaN(n0(v)) ? '' : Math.round(n0(v)).toLocaleString('en-US'));
  const usd = v => { const x = n0(v); if (x == null || isNaN(x)) return ''; const a = Math.abs(x);
    return a >= 1e9 ? `$${(x / 1e9).toFixed(1)}B` : a >= 1e6 ? `$${(x / 1e6).toFixed(1)}M` : a >= 1e3 ? `$${(x / 1e3).toFixed(0)}K` : `$${x.toFixed(0)}`; };
  const pct = v => (n0(v) == null || isNaN(n0(v)) ? '' : `${n0(v) > 0 ? '+' : ''}${n0(v).toFixed(1)}%`);
  const txt = v => (v == null ? '' : Array.isArray(v) ? v.join(', ') : String(v));
  const yes = v => (v === true || v === 1 || v === 'Y' || v === 'y' || v === 'true' ? 'Yes' : '');
  const ratings = r => ['accessory', 'airframe', 'instrument', 'limited', 'powerplant', 'propeller', 'radio']
    .filter(k => r['r_' + k] && r['r_' + k] !== '0' && r['r_' + k] !== false).map(k => k[0].toUpperCase() + k.slice(1)).join(', ');

  // one entry per tab: file, label, columns [key | fn, label, format, numeric]
  const VIEWS = {
    aa: [
      { file: 'leads_aa.json', label: 'Buyer leads', cols: [['name', 'Organisation'], [r => r.individual ? 'Individual' : '', 'Registrant'], ['why', 'Why it is listed'], ['size', 'Size signal'], ['trigger_date', 'Trigger date'], ['trigger', 'Trigger'], ['state', 'State'], ['source', 'Source'], ['as_of', 'As of']] },
      { file: 'acquisition_targets.json', label: 'Acquisition targets', seg: 'mro' },
      { file: 'faa_repair_stations.json', label: 'FAA repair stations', cols: [['name', 'Repair station'], ['dba', 'Also known as'], ['city', 'City'], ['state', 'State'], [ratings, 'Ratings']] },
      { file: 'sba_loans.json', label: 'SBA loans', cols: [['name', 'Borrower'], ['city', 'City'], ['state', 'State'], ['program', 'Program'], ['approval_date', 'Approved'], ['gross_approval', 'Amount', usd, 1], ['jobs_supported', 'Jobs', int, 1], ['lender_name', 'Lender']] },
      { file: 'dol_form_5500.json', label: 'Employers (Form 5500)', cols: [['name', 'Employer'], ['city', 'City'], ['state', 'State'], ['plan_year', 'Plan year'], ['active_participants_eoy', 'Active participants (≈ employees, est.)', int, 1], ['active_change', 'Change vs year before', int, 1], ['n_plans', 'Plans', int, 1]] },
      { file: 'faa_part135_operators.json', label: 'Part 121/135 operators', cols: [['name', 'Operator'], ['cfr', 'Rule'], ['aircraft', 'Aircraft', int, 1], ['jets', 'Jets', int, 1], ['turboprops', 'Turboprops', int, 1], ['helicopters', 'Helicopters', int, 1], ['top_types', 'Top types']] },
      { file: 'census_port_hs6_exports_monthly.json', label: 'Aerospace exports by port', cols: [['port', 'Port'], ['state', 'State'], ['month', 'Month'], ['aero_value_usd', 'Aerospace value', usd, 1], ['aero_air_value_usd', 'By air', usd, 1], ['air_share_pct_calc', 'Air share (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['top_partner_country', 'Top partner'], ['aero_value_ytd_usd', 'Year to date', usd, 1], ['all_goods_value_usd', 'All goods', usd, 1], ['all_goods_air_share_pct_calc', 'All goods by air (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'census_port_hs6_imports_monthly.json', label: 'Aerospace imports by port', cols: [['port', 'Port'], ['state', 'State'], ['month', 'Month'], ['aero_value_usd', 'Aerospace value', usd, 1], ['aero_air_value_usd', 'By air', usd, 1], ['air_share_pct_calc', 'Air share (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['top_partner_country', 'Top partner'], ['aero_value_ytd_usd', 'Year to date', usd, 1], ['all_goods_value_usd', 'All goods', usd, 1], ['all_goods_air_share_pct_calc', 'All goods by air (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'exim_authorizations.json', label: 'EXIM-financed exporters', cols: [['name', 'Exporter'], ['city', 'City'], ['state', 'State'], ['deals', 'Deals', int, 1], ['approved_usd', 'Approved', usd, 1], ['aircraft_deals', 'Aircraft deals', int, 1], ['aircraft_approved_usd', 'Aircraft approved', usd, 1], ['latest_decision', 'Latest'], ['products', 'Products']] },
      { file: 'uk_hmrc_traders.json', label: 'UK aerospace traders (reference)', cols: [['name', 'Company'], ['town', 'Town'], ['region', 'Region'], ['direction', 'Trade'], ['products', 'Products'], ['month', 'Month']] },
      { file: 'ca_importers_database.json', label: 'Canada aerospace importers (reference)', cols: [['name', 'Company'], ['city', 'City'], ['province', 'Province'], ['products', 'Products'], ['year', 'Year']] },
      { file: 'treasury_psp.json', label: 'Payroll support (Treasury)', cols: [['name', 'Company'], ['city', 'City'], ['state', 'State'], ['recipient_type', 'Type'], ['total_usd', 'Total support', usd, 1], ['first_agreement_date', 'First agreement']] },
    ],
    ar: [
      { file: 'leads_ar.json', label: 'Buyer leads', cols: [['name', 'Organisation'], [r => r.individual ? 'Individual' : '', 'Registrant'], ['why', 'Why it is listed'], ['size', 'Size signal'], ['trigger_date', 'Trigger date'], ['trigger', 'Trigger'], ['state', 'State'], ['source', 'Source'], ['as_of', 'As of']] },
      { file: 'acquisition_targets.json', label: 'Acquisition targets', seg: 'logistics' },
      { file: 'fmcsa_census.json', label: 'FMCSA carriers', cols: [['name', 'Carrier'], ['city', 'City'], ['state', 'State'], ['power_units', 'Trucks', int, 1], ['drivers', 'Drivers', int, 1], ['mcs150_miles', 'Miles (MCS-150)', int, 1], ['mcs150_year', 'Mileage year'], ['safety_rating', 'Safety rating']] },
      { file: 'sba_loans.json', label: 'SBA loans', cols: [['name', 'Borrower'], ['city', 'City'], ['state', 'State'], ['program', 'Program'], ['approval_date', 'Approved'], ['gross_approval', 'Amount', usd, 1], ['jobs_supported', 'Jobs', int, 1]] },
      { file: 'cbp_border_wait_times.json', label: 'Border waits (live)', live: 'cbp', cols: [['port_name', 'Port'], ['crossing_name', 'Crossing'], ['border', 'Border'], ['commercial_std_delay_min', 'Truck delay (min)', int, 1], ['commercial_std_lanes_open', 'Truck lanes open', int, 1], ['commercial_fast_delay_min', 'FAST delay (min)', int, 1], ['commercial_fast_lanes_open', 'FAST lanes open', int, 1], ['commercial_std_status', 'Status'], ['commercial_update_local', 'Updated']] },
      { file: 'imf_portwatch_daily_ports.json', label: 'Port calls (PortWatch)', cols: [['port_name', 'Port'], ['port_calls_last30_calc', 'Calls, last 30 days', int, 1], ['port_calls_change_pct_calc', 'vs prior 30 (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['container_calls_last30_calc', 'Container', int, 1], ['tanker_calls_last30_calc', 'Tanker', int, 1], ['import_t_last30_calc', 'Imports (t, est.)', int, 1], ['export_t_last30_calc', 'Exports (t, est.)', int, 1]] },
      { file: 'stb_ep724_rail_service.json', label: 'Rail service (STB)', cols: [['railroad', 'Railroad'], ['week', 'Week'], ['train_speed_mph', 'Train speed (mph)', int, 1], ['train_speed_change_pct_calc', 'vs year ago (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['terminal_dwell_h', 'Terminal dwell (h)', x => (n0(x) == null ? '' : n0(x).toFixed(1)), 1], ['cars_online', 'Cars online', int, 1], ['cars_online_change_pct_calc', 'vs year ago (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'faa_cy_all_cargo_airports.json', label: 'All-cargo airports (FAA)', cols: [['locid', 'Code'], ['airport_name', 'Airport'], ['city', 'City'], ['state', 'State'], ['landed_weight_lbs_2025', 'Landed weight 2025 (lb)', int, 1], ['change_pct', 'vs 2024', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'bts_supply_chain_freight_indicators.json', label: 'Freight indicators', cols: [['group', 'Group'], ['indicator', 'Indicator'], ['unit', 'Unit'], ['latest_date', 'Latest'], ['latest_value', 'Value', int, 1], ['year_ago_value', 'Year earlier', int, 1], ['change_pct_calc', 'Change (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'bts_tsi_freight.json', label: 'Freight index (TSI)', cols: [['series', 'Series'], ['unit', 'Unit'], ['latest_month', 'Month'], ['latest_value', 'Value', x => (n0(x) == null ? '' : n0(x).toFixed(1)), 1], ['year_ago_value', 'Year earlier', x => (n0(x) == null ? '' : n0(x).toFixed(1)), 1], ['change_pct_calc', 'Change (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'fmcsa_safety_activity.json', label: 'Largest fleets', cols: [['name', 'Carrier'], ['city', 'City'], ['state', 'State'], ['power_units', 'Trucks', int, 1], ['drivers', 'Drivers', int, 1], ['recent_vmt', 'Recent miles', int, 1], ['recent_vmt_year', 'Miles year'], ['bipd_coverage_usd', 'Liability cover', usd, 1], ['broker_bond_on_file', 'Broker bond', yes]] },
      { file: 'fmcsa_all_carriers.json', label: 'For-hire carriers', cols: [['name', 'Carrier'], ['city', 'City'], ['state', 'State'], ['operation', 'Operation'], ['power_units', 'Trucks', int, 1], ['drivers', 'Drivers', int, 1], ['mcs150_miles', 'Miles (MCS-150)', int, 1], ['first_authority_year', 'Authority since'], ['authority', 'Authority'], ['broker_too', 'Also a broker', yes]] },
      { file: 'fmc_oti.json', label: 'Freight forwarders (FMC)', cols: [['name', 'Company'], ['dba', 'Also known as'], ['city', 'City'], ['state', 'State'], ['type', 'Licence type'], ['first_notice', 'First notice'], ['latest_notice', 'Latest notice']] },
      { file: 'sba_ppp.json', label: 'PPP borrowers', cols: [['name', 'Borrower'], ['city', 'City'], ['state', 'State'], ['jobs_reported_max', 'Jobs reported', int, 1], ['loan_amount_total', 'Loans', usd, 1], ['first_approval', 'First approved']] },
      { file: 'census_port_hs6_imports_monthly.json', label: 'Air cargo imports (aerospace) by port', cols: [['port', 'Port'], ['state', 'State'], ['month', 'Month'], ['aero_value_usd', 'Aerospace value', usd, 1], ['aero_air_value_usd', 'By air', usd, 1], ['air_share_pct_calc', 'Air share (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['top_partner_country', 'Top partner'], ['aero_value_ytd_usd', 'Year to date', usd, 1], ['all_goods_value_usd', 'All goods', usd, 1], ['all_goods_air_share_pct_calc', 'All goods by air (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'freight_flows.json', label: 'Freight by state', cols: [['state_name', 'State'], ['year', 'Year'], ['truck_out_value_musd', 'Truck out ($M)', int, 1], ['truck_in_value_musd', 'Truck in ($M)', int, 1], ['air_out_value_musd', 'Air out ($M)', int, 1], ['three_mode_share_pct_calc', 'Truck/air/mail share (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
      { file: 'census_business_patterns.json', label: 'Industry employment', cols: [['industry', 'Industry'], ['year', 'Year'], ['establishments', 'Establishments', int, 1], ['employment', 'Employment', int, 1], ['avg_annual_pay_usd', 'Average pay', usd, 1], ['employment_yoy_pct', 'vs year before', pct, 1], ['firms_lt20_pct', 'Firms under 20 staff', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1]] },
    ],
    tr: [
      { file: 'leads_tr.json', label: 'Buyer leads', cols: [['name', 'Organisation'], [r => r.individual ? 'Individual' : '', 'Registrant'], ['why', 'Why it is listed'], ['size', 'Size signal'], ['trigger_date', 'Trigger date'], ['trigger', 'Trigger'], ['state', 'State'], ['source', 'Source'], ['as_of', 'As of']] },
      { file: 'acquisition_targets.json', label: 'Acquisition targets', seg: 'defense' },
      { file: 'usaspending_awards.json', label: 'Expiring awards', cols: [['name', 'Recipient'], ['parent_name', 'Parent'], ['state', 'State'], ['sub_agency', 'Agency'], ['psc_desc', 'What'], ['obligated', 'Obligated', usd, 1], ['base_and_all_options', 'With options', usd, 1], ['pop_end', 'Ends'], ['set_aside', 'Set-aside']] },
      { file: 'sam_opportunities.json', label: 'Open bids (SAM.gov)', cols: [['title', 'Notice'], ['type', 'Type'], ['agency', 'Agency'], ['naics', 'NAICS'], ['set_aside', 'Set-aside'], ['state', 'State'], ['posted', 'Posted'], ['deadline', 'Respond by']] },
      { file: 'exim_authorizations.json', label: 'EXIM-financed exporters', cols: [['name', 'Exporter'], ['city', 'City'], ['state', 'State'], ['deals', 'Deals', int, 1], ['approved_usd', 'Approved', usd, 1], ['aircraft_deals', 'Aircraft deals', int, 1], ['aircraft_approved_usd', 'Aircraft approved', usd, 1], ['latest_decision', 'Latest'], ['products', 'Products']] },
      { file: 'sbir_awards.json', label: 'SBIR firms', cols: [['name', 'Firm'], ['city', 'City'], ['state', 'State'], ['agencies', 'Agencies'], ['awards', 'Awards', int, 1], ['total_amount', 'Total', usd, 1], ['latest_award_year', 'Latest'], ['number_employees', 'Employees (stated)', int, 1]] },
      { file: 'dol_form_5500.json', label: 'Employers (Form 5500)', cols: [['name', 'Employer'], ['city', 'City'], ['state', 'State'], ['plan_year', 'Plan year'], ['active_participants_eoy', 'Active participants (≈ employees, est.)', int, 1], ['active_change', 'Change vs year before', int, 1], ['n_plans', 'Plans', int, 1]] },
      { file: 'gleif_relationships_global.json', label: 'Parent groups (GLEIF)', cols: [['parent_name', 'Parent'], ['parent_country', 'Country'], ['us_subsidiaries_nonfund', 'US subsidiaries', int, 1], ['subsidiaries_worldwide', 'Worldwide', int, 1]] },
      { file: 'usaspending_awards.json', label: 'Top recipients', table: 'recipients', cols: [['name', 'Recipient'], ['parent_name', 'Parent'], ['city', 'City'], ['state', 'State'], ['obligated_fy2025', 'FY2025', usd, 1], ['obligated_fy2026', 'FY2026', usd, 1], ['obligated_fy_total', 'FY2024 to date', usd, 1], ['award_count', 'Awards', int, 1]] },
    ],
    sk: [
      { file: 'leads_sk.json', label: 'Buyer leads', cols: [['name', 'Organisation'], [r => r.individual ? 'Individual' : '', 'Registrant'], ['why', 'Why it is listed'], ['size', 'Size signal'], ['trigger_date', 'Trigger date'], ['trigger', 'Trigger'], ['state', 'State'], ['source', 'Source'], ['as_of', 'As of']] },
      { file: 'acquisition_targets.json', label: 'Acquisition targets', seg: 'fueling' },
      { file: 'faa_airports_fuel.json', label: 'Jet-fuel airports', cols: [['name', 'Airport'], ['icao', 'Code'], ['city', 'City'], ['state', 'State'], ['jet_grades', 'Jet fuel'], ['ops_total', 'Operations a year', int, 1], ['ops_air_carrier', 'Air carrier ops', int, 1], ['based_jet', 'Based jets', int, 1]] },
      { file: 'eia_company_level_imports.json', label: 'Jet fuel importers (EIA)', cols: [['name', 'Company'], ['role', 'Role'], ['jet_fuel_kbbl_12m', 'Jet fuel, 12 mo (k bbl)', int, 1], ['all_products_kbbl_12m', 'All products, 12 mo (k bbl)', int, 1], ['ports', 'Ports'], ['origin_countries', 'From'], ['latest_month', 'Latest']] },
      { file: 'state_fuel_licences.json', label: 'Fuel licence holders', cols: [['name', 'Company'], ['dba', 'Also known as'], ['city', 'City'], ['state', 'State'], ['licensed_in', 'Licensed in'], ['current_licence_types', 'Licence types'], ['aviation_fuel', 'Aviation fuel', yes]] },
      { file: 'faa_airport_5010.json', label: 'Airport services (FAA 5010)', cols: [['name', 'Airport'], ['icao', 'Code'], ['city', 'City'], ['state', 'State'], ['jet_grades', 'Jet fuel'], ['ops_total_taf', 'Operations a year (FAA TAF)', int, 1], ['airframe_repair', 'Airframe repair'], ['powerplant_repair', 'Engine repair'], ['transient_storage', 'Storage']] },
      { file: 'eia_jet_fuel.json', label: 'Jet fuel by state (EIA)', cols: [['state_name', 'State'], ['year', 'Year'], ['jet_fuel_million_gal_calc', 'Million gallons (calc.)', x => (n0(x) == null ? '' : n0(x).toFixed(1)), 1], ['share_of_us_pct_calc', 'Share of US (calc.)', x => (n0(x) == null ? '' : `${n0(x).toFixed(1)}%`), 1], ['yoy_pct_calc', 'vs year before (calc.)', pct, 1], ['expenditure_million_usd', 'Spend ($M)', int, 1]] },
      { file: 'bts_t100.json', label: 'Airport traffic', cols: [['airport_code', 'Code'], ['city_name', 'City'], ['state', 'State'], ['departures', 'Departures', int, 1], ['yoy_departures_pct', 'vs year before', pct, 1], ['passengers', 'Passengers', int, 1], ['freight_lbs', 'Freight (lb)', int, 1]] },
    ],
    sl: [
      { file: 'acquisition_targets.json', label: 'Acquisition targets', seg: 'leasing' },
      { file: 'bts_carrier_stats.json', label: 'Airline size (BTS)', cols: [['carrier', 'Airline'], ['op_revenue_usd', 'Operating revenue', usd, 1], ['revenue_period', 'Revenue year'], ['employees_total', 'Employees', int, 1], ['employees_period', 'Employees year'], ['aircraft', 'Aircraft', int, 1], ['avg_aircraft_age_years', 'Average age (yrs)', x => (n0(x) == null ? '' : n0(x).toFixed(1)), 1]] },
      { file: 'faa_part135_operators.json', label: 'Part 121/135 operators', cols: [['name', 'Operator'], ['cfr', 'Rule'], ['aircraft', 'Aircraft', int, 1], ['jets', 'Jets', int, 1], ['turboprops', 'Turboprops', int, 1], ['helicopters', 'Helicopters', int, 1], ['top_types', 'Top types']] },
      { file: 'faa_registry.json', label: 'Fleet owners', cols: [['name', 'Registered owner'], ['city', 'City'], ['state', 'State'], ['jets', 'Jets', int, 1], ['turboprops', 'Turboprops', int, 1], ['aircraft', 'All aircraft', int, 1], ['top_models', 'Top models']] },
      { file: 'bts_t100.json', label: 'Airline traffic', table: 'airlines', cols: [['name', 'Airline'], ['carrier_type', 'Type'], ['departures', 'Departures', int, 1], ['yoy_departures_pct', 'vs year before', pct, 1], ['passengers', 'Passengers', int, 1], ['load_factor_calc', 'Load factor (calc.)', x => (n0(x) == null ? '' : `${(n0(x) * (n0(x) <= 1 ? 100 : 1)).toFixed(1)}%`), 1], ['yoy_asm_calc_pct', 'Seat-miles vs year before (calc.)', pct, 1]] },
    ],
  };
  const views = VIEWS[TOOL];
  if (!views) return;

  const css = `
#pub-btn{position:fixed;right:16px;bottom:16px;z-index:2147483000;display:inline-flex;gap:8px;align-items:center;padding:9px 14px;border-radius:var(--sys-r-pill,999px);
 border:1px solid var(--sys-line-2,#cfd4da);background:var(--sys-surface,#fff);color:var(--sys-ink,#0b0e13);font:600 13px/1 var(--sys-font,system-ui);box-shadow:var(--sys-sh-2,0 8px 24px rgba(0,0,0,.15));cursor:pointer}
#pub-btn:hover{border-color:var(--sys-brand,#2b5ea7)} #pub-btn i{width:8px;height:8px;border-radius:50%;background:var(--sys-good,#15803d)}
#pub-dr{position:fixed;inset:0;z-index:2147483001;display:none;background:rgba(11,14,19,.36)} #pub-dr.on{display:block}
#pub-dr .p{position:absolute;right:0;top:0;bottom:0;width:min(1100px,100%);background:var(--sys-surface,#fff);color:var(--sys-ink,#0b0e13);display:flex;flex-direction:column;font:13px/1.45 var(--sys-font,system-ui);box-shadow:var(--sys-sh-3,0 20px 60px rgba(0,0,0,.3))}
#pub-dr header{display:flex;gap:12px;align-items:center;padding:14px 18px;border-bottom:1px solid var(--sys-line,#e2e5e9)} #pub-dr h2{margin:0;font-size:16px;font-weight:650;flex:1}
#pub-dr .x{border:0;background:none;font-size:22px;line-height:1;cursor:pointer;color:var(--sys-mute,#525a66)}
#pub-dr nav{display:flex;gap:4px;padding:8px 18px 0;flex-wrap:wrap} #pub-dr nav button{border:1px solid var(--sys-line,#e2e5e9);background:var(--sys-surface-2,#fafbfc);color:var(--sys-ink-2,#343b46);padding:6px 10px;border-radius:var(--sys-r-sm,5px);font:inherit;cursor:pointer}
#pub-dr nav button[aria-selected=true]{background:var(--sys-ink,#0b0e13);color:var(--sys-on-ink,#fff);border-color:var(--sys-ink,#0b0e13)}
#pub-dr .bar{display:flex;gap:10px;align-items:center;padding:10px 18px;flex-wrap:wrap} #pub-dr .csv{padding:6px 10px;border:1px solid var(--sys-line-2,#cfd4da);border-radius:var(--sys-r-sm,5px);background:var(--sys-surface,#fff);color:inherit;font:inherit;font-size:12px;cursor:pointer} #pub-dr input{flex:1;min-width:180px;padding:7px 10px;border:1px solid var(--sys-line-2,#cfd4da);border-radius:var(--sys-r-sm,5px);background:var(--sys-surface,#fff);color:inherit;font:inherit}
#pub-dr .chip{display:inline-block;padding:2px 7px;border-radius:var(--sys-r-xs,3px);font-size:11px;font-weight:600;background:color-mix(in srgb,var(--sys-good,#15803d) 14%,transparent);color:var(--sys-good-ink,var(--sys-good,#15803d))}
#pub-dr .chip.est{background:color-mix(in srgb,var(--sys-warn,#b45309) 14%,transparent);color:var(--sys-warn-ink,var(--sys-warn,#b45309))}
#pub-dr .meta{color:var(--sys-mute,#525a66);font-size:12px} #pub-dr .meta a{color:var(--sys-brand,#2b5ea7)}
#pub-dr .tw{flex:1;overflow:auto;padding:0 18px 18px} #pub-dr table{border-collapse:collapse;width:100%} #pub-dr th,#pub-dr td{padding:6px 8px;border-bottom:1px solid var(--sys-line,#e2e5e9);text-align:left;vertical-align:top}
#pub-dr th{position:sticky;top:0;background:var(--sys-surface,#fff);font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--sys-mute,#525a66);cursor:pointer;white-space:nowrap}
#pub-dr td.n,#pub-dr th.n{text-align:right;font-variant-numeric:tabular-nums} #pub-dr .note{padding:0 18px 10px;color:var(--sys-mute,#525a66);font-size:12px} #pub-dr details{margin-top:4px} #pub-dr summary{cursor:pointer}
@media print{#pub-btn,#pub-dr{display:none!important}}`;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  const btn = document.createElement('button');
  btn.id = 'pub-btn'; btn.type = 'button'; btn.innerHTML = '<i></i>Public records';
  const dr = document.createElement('div');
  dr.id = 'pub-dr'; dr.setAttribute('role', 'dialog'); dr.setAttribute('aria-label', 'Public records');
  dr.innerHTML = `<div class="p"><header><h2>Public records</h2><span class="chip">Real data</span><button class="x" type="button" aria-label="Close">×</button></header>
    <nav role="tablist"></nav><div class="bar"><input type="search" placeholder="Filter by name, city or state"><span class="meta cnt"></span><button class="csv" type="button">CSV</button></div>
    <div class="note"></div><div class="tw"><table><thead></thead><tbody></tbody></table></div></div>`;
  document.body.append(btn, dr);
  const $ = s => dr.querySelector(s);
  const cache = {};
  const load = f => (cache[f] = cache[f] || fetch(BASE + f, { cache: 'no-cache' }).then(r => (r.ok ? r.json() : null)).catch(() => null));
  let cur = 0, sortI = -1, sortDir = -1, model = null;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // rows as objects + the columns to show, for one tab
  function shape(v, d) {
    if (!d) return null;
    if (v.seg) {
      const rows = (d.rows || []).filter(r => r.segment === v.seg).map(r => ({ ...r, _sources: (r.sources || []).length }));
      const label = k => (d.signals || []).find(s => s.key === k)?.label || k;
      return { rows, src: d, est: true, cols: [['name', 'Business'], ['city', 'City'], ['state', 'State'], ['score', 'Score (est.)', x => (x == null ? '' : Math.round(x)), 1],
        [r => Object.keys(r.facts || {}).map(label).join(', '), 'Signals on file'], ['_sources', 'Sources', int, 1],
        [r => (r.min_conf != null && r.min_conf < 0.95 ? `${Math.round(r.min_conf * 100)}%` : ''), 'Weakest match']],
        note: d.score_note || '' };
    }
    let cols = d.cols, raw = d.rows;
    if (v.table === 'recipients') { cols = d.recipients_cols; raw = d.recipients_rows; }
    if (v.table === 'airlines') { const t = (d.tables || {}).airlines; if (t) { cols = t.cols; raw = t.rows; } }
    if (!cols || !raw) return { rows: [], cols: [], src: d, note: 'This list is not in the published file.' };
    const rows = raw.map(a => Object.fromEntries(cols.map((c, i) => [c, a[i]])));
    let show = v.cols;
    if (!show) {   // generic: every column except identifiers and coordinates
      const hide = /(^|_)(id|uei|cage|duns|dot|mc|cert|piid|award|lat|lon|lng|hash|code_id|key)(_|$)/i;
      show = cols.filter(c => !hide.test(c)).map(c => [c, c.replace(/_/g, ' ').replace(/^./, m => m.toUpperCase()),
        /pct$/.test(c) ? pct : /(usd|amount|obligat|value)/.test(c) ? usd : null, rows.some(r => typeof r[c] === 'number') ? 1 : 0]);
    }
    const frame = /^(census_port_hs6|eia_company_level|exim_authorizations)/.test(v.file || '') ? TRADE_FRAME + ' ' : '';
    return { rows, cols: show, src: d, note: frame + (d.note || '') };
  }

  function draw() {
    const v = views[cur];
    if (!model) { $('thead').innerHTML = ''; $('tbody').innerHTML = `<tr><td>Not published yet.</td></tr>`; $('.note').textContent = ''; $('.cnt').textContent = ''; return; }
    const q = $('input').value.trim().toLowerCase();
    const cell = (r, c) => (typeof c[0] === 'function' ? c[0](r) : r[c[0]]);
    let rows = model.rows;
    if (q) rows = rows.filter(r => ['name', 'dba', 'city', 'state', 'city_name', 'parent_name', 'airport_code', 'icao', 'carrier', 'title', 'agency', 'industry', 'state_name', 'port', 'crossing', 'port_name', 'crossing_name', 'airport_name', 'railroad', 'indicator', 'town', 'province', 'products', 'why', 'trigger'].some(k => r[k] && String(r[k]).toLowerCase().includes(q)));
    if (sortI >= 0) { const c = model.cols[sortI]; rows = rows.slice().sort((a, b) => { const x = cell(a, c), y = cell(b, c);
      return (x == null || x === '') - (y == null || y === '') || (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))) * sortDir; }); }
    const shown = rows.slice(0, 500);
    $('thead').innerHTML = '<tr>' + model.cols.map((c, i) => `<th class="${c[3] ? 'n' : ''}" data-i="${i}">${esc(c[1])}${i === sortI ? (sortDir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('') + '</tr>';
    $('tbody').innerHTML = shown.map(r => '<tr>' + model.cols.map(c => { const x = cell(r, c), f = c[2] || txt; return `<td class="${c[3] ? 'n' : ''}">${esc(f(x) || '')}</td>`; }).join('') + '</tr>').join('')
      || '<tr><td>No records match.</td></tr>';
    const s = model.src || {};
    const srcs = v.seg ? (s.sources || []).map(x => `<a href="${esc(x.url || '#')}" target="_blank" rel="noopener">${esc(x.title || x.key)}</a> (as of ${esc(x.as_of || x.retrieved || 'not stated')})`).join(' · ')
      : `<a href="${esc(s.source_url || '#')}" target="_blank" rel="noopener">${esc(s.title || 'Source')}</a> · retrieved ${esc(s.retrieved || '')} · as of ${esc(s.source_as_of || 'not stated')}`;
    const first = (model.note.match(/^[^.]*\.(?=\s|$)/) || [model.note])[0].slice(0, 160);
    $('.note').innerHTML = `<div class="meta">${model.est ? '<span class="chip est">est.</span> ' : ''}Source: ${srcs}</div>`
      + (model.note ? `<details><summary>${esc(first)}</summary>${esc(model.note)}</details>` : '');
    $('.cnt').textContent = `${rows.length.toLocaleString('en-US')} records${rows.length > shown.length ? `, first ${shown.length} shown` : ''}`;
    visible = { rows, cell };
  }
  let visible = null;
  // CSV of the rows the filter shows (every one, not only the first 500 drawn), with the columns on screen.
  function csv() {
    if (!model || !visible) return;
    const q = x => { const t = x == null ? '' : String(x); return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
    const lines = [model.cols.map(c => q(c[1])).join(',')].concat(visible.rows.map(r => model.cols.map(c => q(visible.cell(r, c))).join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
    a.download = `${(views[cur].file || 'records').replace(/\.json$/, '')}_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // Border waits: fetched from CBP at view time (the feed allows browser requests); the dated snapshot file is the fallback.
  const CBP = 'https://bwt.cbp.gov/api/bwtnew';
  const mins = v => (v === '' || v == null || isNaN(+v) ? null : +v);
  async function liveCBP() {
    try {
      const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 8000);
      const r = await fetch(CBP, { cache: 'no-store', signal: ctl.signal }); clearTimeout(t);
      if (!r.ok) return null;
      const j = await r.json(); if (!Array.isArray(j) || !j.length) return null;
      const cols = ['port_name', 'crossing_name', 'border', 'commercial_std_delay_min', 'commercial_std_lanes_open', 'commercial_fast_delay_min', 'commercial_fast_lanes_open', 'commercial_std_status', 'commercial_update_local'];
      const rows = j.filter(p => p.commercial_vehicle_lanes && p.commercial_vehicle_lanes.maximum_lanes && p.commercial_vehicle_lanes.maximum_lanes !== 'N/A').map(p => {
        const c = p.commercial_vehicle_lanes, s = c.standard_lanes || {}, f = c.FAST_lanes || {};
        return [p.port_name, p.crossing_name, String(p.border || '').replace(/ Border$/, ''), mins(s.delay_minutes), mins(s.lanes_open),
          mins(f.delay_minutes), mins(f.lanes_open), s.operational_status || p.port_status || '', s.update_time || `${p.date} ${p.time}`];
      });
      const now = new Date();
      return { dataset: 'cbp_border_wait_times', title: 'US land border wait times for commercial trucks (CBP), fetched when you opened this tab',
        source_url: 'https://bwt.cbp.gov/', retrieved: now.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' }),
        source_as_of: 'times as posted by each port (Updated column)', cols, rows,
        note: 'Fetched from U.S. Customs and Border Protection when you opened this tab; ports post updates about hourly. Delay in minutes for commercial standard and FAST lanes. Close and reopen the drawer to refresh.' };
    } catch (e) { return null; }
  }

  async function open(i) {
    cur = i; sortI = -1; model = null;
    $('nav').innerHTML = views.map((v, j) => `<button type="button" role="tab" aria-selected="${j === i}" data-j="${j}">${esc(v.label)}</button>`).join('');
    $('tbody').innerHTML = '<tr><td>Loading…</td></tr>';
    let d = views[i].live === 'cbp' ? await liveCBP() : null;
    if (!d) { d = await load(views[i].file); if (d && views[i].live) d = { ...d, note: `The live feed did not answer, so this is the dated snapshot. ${d.note || ''}` }; }
    if (cur !== i) return;
    model = shape(views[i], d);
    if (model && views[i].seg) sortI = model.cols.findIndex(c => c[0] === 'score');
    draw();
  }
  btn.addEventListener('click', () => { dr.classList.add('on'); open(cur); $('input').focus(); });
  dr.addEventListener('click', e => {
    if (e.target === dr || e.target.closest('.x')) dr.classList.remove('on');
    const t = e.target.closest('nav button'); if (t) open(+t.dataset.j);
    if (e.target.closest('.csv')) csv();
    const h = e.target.closest('th'); if (h) { const i = +h.dataset.i; sortDir = sortI === i ? -sortDir : (model.cols[i][3] ? -1 : 1); sortI = i; draw(); }
  });
  $('input').addEventListener('input', draw);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') dr.classList.remove('on'); });
})();
