/* Private equity: placeholder from the shell worker so the menu and every address work. The firm pages worker replaces this file
   (keep the id 'pe'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Private equity', sub: 'Being built.' }); };

export default {
  id: 'pe', name: 'Private equity', tag: 'Competitors', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
