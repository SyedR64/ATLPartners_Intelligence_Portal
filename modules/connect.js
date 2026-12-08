/* Connections: placeholder from the shell worker so the menu and every address work. The value creation worker replaces this file
   (keep the id 'connect'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Connections', sub: 'Being built.' }); };

export default {
  id: 'connect', name: 'Connections', tag: 'Apps', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
