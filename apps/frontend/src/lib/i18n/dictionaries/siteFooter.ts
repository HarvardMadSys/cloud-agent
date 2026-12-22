// The site footer's links, the /team page they lead to, About in the account
// menu, which shows the footer's facts on the app's own pages, and the notice
// of a newer deployment. Kept beside the landing page's strings, the other
// public pages, so they are translated together. The members themselves come
// from the deployment's site files.

export const siteFooterEn = {
  // Before "Harvard SEAS · MaDSys", which stay as written in every language
  // (`components/ProjectCredit.tsx`).
  'credit.builtAt': 'Built at',
  'footer.terms': 'Terms',
  'footer.team': 'Team',
  'about.menuItem': 'About',
  'about.title': 'About {app_name}',
  'about.close': 'Close',
  'about.operatedBy': 'Operated by',
  'team.title': 'Team',
  'team.eyebrow': 'Our team',
  'team.intro': 'Building better ways to work with coding agents.',
  'team.description': 'The people behind {app_name}.',
  'team.none': 'This deployment has not published its team.',
  'team.website': 'Website',
  'team.photoAlt': 'Photo of {name}',
  // The deployment's version and date, in the footer and in About (`DeploymentDetails.tsx`).
  'deployment.version': 'Version',
  'deployment.date': 'Deployed',
  'deployment.unavailable': 'Not available',
  // Above the agents shell when the server runs a newer deployment than the
  // one that rendered the page (`agents/NewVersionNotice.tsx`).
  'deployment.newVersion': 'A new version is available.',
  'deployment.reload': 'Reload',
  'deployment.notNow': 'Not now',
};
