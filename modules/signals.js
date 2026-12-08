/* Local signals: placeholder from the shell worker so the menu and every address work. The value creation worker replaces this file
   (keep the id 'signals'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Local signals', sub: 'Being built.' }); };

export default {
  id: 'signals', name: 'Local signals', tag: 'Signals', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
