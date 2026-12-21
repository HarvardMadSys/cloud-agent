// The shell around the signed-in pages: the product navigation, the account and
// help menus, the buttons that fold and unfold the task list, the notice when
// another tab switched accounts, and what a page that failed to render shows in
// its place.

export const appShellEn = {
  'nav.aria': 'Product navigation',
  'nav.skipToWorkspace': 'Skip to workspace',
  'nav.status': 'Status',
  'nav.docs': 'Documentation',
  'nav.agents': 'Tasks',
  'nav.admin': 'Admin',
  'nav.logOut': 'Log out',
  'nav.logOutFailed': 'Could not log out. You are still signed in; try again.',
  'nav.switchAccount': 'Switch account',
  'session.switchedElsewhere':
    'You switched to another account in a different tab, so this tab went back to the start.',
  'nav.account': 'Account menu',
  'nav.help': 'Help',
  'nav.docsNamed': '{name} docs',
  'nav.contact': 'Contact us',
  'nav.expandTaskList': 'Expand task list',
  'nav.collapseTaskList': 'Collapse task list',

  'shell.renderError.title': 'This page could not be displayed',
  'shell.renderError.body':
    'Something on it failed to render. Retry, or open another task or page.',
};
