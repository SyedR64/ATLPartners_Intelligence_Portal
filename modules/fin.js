/* Fundamentals: placeholder from the shell worker so the menu and every address work. The value creation worker replaces this file
   (keep the id 'fin'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Fundamentals', sub: 'Being built.' }); };

export default {
  id: 'fin', name: 'Fundamentals', tag: 'Filings', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
