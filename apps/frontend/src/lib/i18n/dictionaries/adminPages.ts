import { english } from '../english';

/** What else the pages of the admin console are looked for by, for its search. Never on screen. */
export const adminPagesEn = english({
  'adminPages.overview': 'home dashboard status attention start',
  'adminPages.users': 'people accounts members approval waitlist sign-ups',
  'adminPages.teams': 'groups members',
  'adminPages.announcements': 'email mail message newsletter recipients',
  'adminPages.usage': 'tokens cost spend price statistics report export',
  'adminPages.audit': 'history changes log record who did what',
  'adminPages.servers': 'machines hosts nodes runners capacity lease',
  'adminPages.sandboxes': 'containers workspaces kata',
  'adminPages.agents': 'Claude Code Codex versions packages runtimes',
  'adminPages.models': 'providers connections API keys prices budgets',
  'adminPages.activity': 'tasks turns runs sessions conversations failures errors',
  'adminPages.measurements': 'startup time latency speed performance',
  'adminPages.database': 'PostgreSQL backup tables storage pgAdmin',
  'adminPages.security': 'checks administrators admin tokens',
  'adminPages.settings': 'configuration options preferences',
});
