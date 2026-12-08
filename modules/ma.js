/* Acquisition engine: placeholder from the shell worker so the menu and every address work. The firm pages worker replaces this file
   (keep the id 'ma'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Acquisition engine', sub: 'Being built.' }); };

export default {
  id: 'ma', name: 'Acquisition engine', tag: 'M&A', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
