/* Acquisition model: placeholder from the shell worker so the menu and every address work. The firm pages worker replaces this file
   (keep the id 'model'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Acquisition model', sub: 'Being built.' }); };

export default {
  id: 'model', name: 'Acquisition model', tag: 'Model', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
