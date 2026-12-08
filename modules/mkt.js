/* Marketing engine: placeholder from the shell worker so the menu and every address work. The value creation worker replaces this file
   (keep the id 'mkt'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Marketing engine', sub: 'Being built.' }); };

export default {
  id: 'mkt', name: 'Marketing engine', tag: 'Marketing', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
