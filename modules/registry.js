/* Module registry (the same contract as Broad Sky OS). Each module: {id,name,tag,color,group,views:[{id,name,icon,flush,render(ctx)}]}.
   The order of the exported array is the load, search and tour order (home stays first: it is the default screen). The side
   menu and the tab rows are drawn from the flags set at the bottom of this file, sorted and filtered in assets/core.js.
   Which levels see a module or screen is the LEVELS table below; the shell reads it, nothing is deleted. */
import home from './home.js?v=20261210b';
import aa from './aa.js?v=20261210b';
import ar from './ar.js?v=20261210b';
import tr from './tr.js?v=20261210b';
import sk from './sk.js?v=20261210b';
import sl from './sl.js?v=20261210b';
import ma from './ma.js?v=20261210b';
import deal from './deal.js?v=20261210b';
import pe from './pe.js?v=20261210b';
import model from './model.js?v=20261210b';
import signals from './signals.js?v=20261210b';
import fin from './fin.js?v=20261210b';
import techos from './techos.js?v=20261210b';
import mkt from './mkt.js?v=20261210b';
import connect from './connect.js?v=20261210b';
import globe from './globe.js?v=20261210b';
import leads from './leads.js?v=20261210b';

export const modules = [home, aa, ar, tr, sk, sl, ma, deal, pe, model, leads, signals, fin, techos, mkt, connect, globe];

/* ── The firm's side menu: Home, then three groups, one item per module, in this order ──────────
   A group that holds one module of its own name ('Home') is drawn with no heading. A module not listed is off the menu
   (its address, tabs and search entries still work). The company levels use MENUS instead. */
const RAIL = [['Home', ['home']], ['Portfolio', ['aa', 'ar', 'tr', 'sk', 'sl']], ['Deals', ['ma', 'deal', 'pe', 'model']], ['Value creation', ['leads', 'signals', 'fin', 'techos', 'mkt', 'connect', 'globe']]];
const OFF_MENU_GROUP = 'More';
/* Screens with no tab (the address still opens them). */
const NO_TAB = {};
/* Tab order where it differs from the order of the module's views. */
const TAB_ORDER = {};

/* ── Forwarding table: 'module/view' that moved → where it lands (read only on a miss) ── */
export const ALIASES = {
  'globe/overview': 'globe/view',
};

/* ── Who sees what: the five levels (assets/session.js). Navigation, not security: a visitor is "Viewing as" a role.
   · A key is 'module' (every screen of it) or 'module/screen' (that screen only; it wins over the module's key).
   · `to` lists the levels that open it. A module or screen with no key opens for the firm levels only.
   · `own: true` keeps a company level to its own company (a company module opens only for that company's roles).
   · ONLY lists roles that open nothing but the keys named. */
const FIRM = ['firm_leadership', 'firm_team'], LEAD = [...FIRM, 'co_leadership'], OFFICE = [...LEAD, 'co_office'], ALL = [...OFFICE, 'co_field'];
export const COMPANIES = ['aa', 'ar', 'tr', 'sk', 'sl'];
export const LEVELS = {
  'home': { to: ALL },
  'ma': { to: FIRM },
  'deal': { to: FIRM },
  'pe': { to: FIRM },
  'model': { to: FIRM },
  'signals': { to: FIRM },
  'fin': { to: FIRM },
  'techos': { to: FIRM },
  'mkt': { to: FIRM },
  'connect': { to: OFFICE },
  'globe': { to: ALL },
  'leads': { to: FIRM },
};
for (const co of COMPANIES) { LEVELS[co] = { to: OFFICE, own: true }; LEVELS[`${co}/overview`] = { to: OFFICE, own: true }; LEVELS[`${co}/tool`] = { to: OFFICE, own: true }; }
/* the value an own-company parameter takes for a company */
export const OWN_PARAM = { co: co => co };
/* roles that open only these keys, whatever their level says */
export const ONLY = { 'atl-investor-relations': ['home', 'fin', 'deal', 'connect'] };
/* The menus of the company levels, in this order. '<co>' is the viewer's company. */
export const MENUS = {
  co_leadership: ['home', '<co>', 'connect', 'globe'],
  co_office: ['home', '<co>', 'connect'],
  co_field: ['home'],
};
/* names for the screen items of those menus (a module item reads the module's name) */
export const MENU_NAMES = {};

/* Flags only: nothing below reorders `modules` or any module's views. */
RAIL.forEach(([group, ids], g) => ids.forEach((id, i) => { const m = modules.find(x => x.id === id); if (m) { m.group = group; m.railPos = g * 100 + i; } }));
for (const m of modules) {
  if (m.railPos == null) { m.rail = false; m.group = OFF_MENU_GROUP; }
  for (const v of m.views || []) if ((NO_TAB[m.id] || []).includes(v.id)) v.menu = false;
  if (TAB_ORDER[m.id]) m.tabOrder = TAB_ORDER[m.id];
}
