/* Home: the first screen for every level, and the agent inside the shell.
   The Overview is a placeholder from the shell worker; the firm pages worker replaces it (keep the 'agent' view as it is:
   it frames agent.html through modules/embed.js and follows the role in view). */
import { embedView } from './embed.js?v=20261208';
import { Session } from '../assets/session.js?v=20261208';

const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = s => { const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})/); return m ? `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}` : ''; };

async function overview(ctx) {
  const { el, ui, data } = ctx;
  el.innerHTML = ui.pageHead({ title: 'ATL Partners', sub: 'Being built.' });
  const m = await data.manifest().catch(() => null);
  if (m?.firm?.as_of) ui.setAsOf(day(m.firm.as_of));
}

/* The agent inside the shell: agent.html in its embedded form, following the role in view. */
async function agentView(ctx) {
  await Session.ready();   // the role list must be in before the address is built, or the page opens as the default role
  return embedView(ctx, 'agent.html', { title: 'Agent' });
}

export default {
  id: 'home', name: 'Home', tag: 'ATL', color: 'var(--sys-brand)',
  tagline: 'Today, by role',
  views: [
    { id: 'overview', name: 'Overview', icon: '◉', render: overview },
    { id: 'agent', name: 'Agent', icon: '◍', flush: true, render: agentView },
  ],
};
