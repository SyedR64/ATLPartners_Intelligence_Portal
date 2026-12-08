/* Deal record: placeholder from the shell worker so the menu and every address work. The firm pages worker replaces this file
   (keep the id 'deal'; the menu group and position come from modules/registry.js). */
const render = ({ el, ui }) => { el.innerHTML = ui.pageHead({ title: 'Deal record', sub: 'Being built.' }); };

export default {
  id: 'deal', name: 'Deal record', tag: 'Deals', color: 'var(--sys-brand)',
  views: [{ id: 'overview', name: 'Overview', icon: '◇', render }],
};
