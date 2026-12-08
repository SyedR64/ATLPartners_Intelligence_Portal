/* Globe: placeholder from the shell worker so the menu and every address work. The value creation worker replaces this file
   (keep the id 'globe'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Globe', sub: 'Being built.' }); };

export default {
  id: 'globe', name: 'Globe', tag: 'Map', color: 'var(--sys-brand)',
  views: [{ id: 'view', name: 'Overview', icon: '◇', render }],
};
