// What a page is called in the browser's tab (`components/DocumentTitle.tsx`),
// for the pages whose title is not a heading they already show. The site's
// name follows each one.

export const pageTitlesEn = {
  // A chat while it loads, before its own title is known.
  'pageTitle.chat': 'Task',
  'pageTitle.setup': 'Administrator setup',
  // An admin page: the section it belongs to, as the admin navigation marks it.
  'pageTitle.admin.overview': 'Overview · Admin',
  'pageTitle.admin.users': 'Users · Admin',
  'pageTitle.admin.servers': 'Servers · Admin',
  'pageTitle.admin.sandboxes': 'Sandboxes · Admin',
  'pageTitle.admin.activity': 'Activity · Admin',
  'pageTitle.admin.usage': 'Usage · Admin',
  'pageTitle.admin.measurements': 'Measurements · Admin',
  'pageTitle.admin.database': 'Database · Admin',
  'pageTitle.admin.audit': 'Audit log · Admin',
  'pageTitle.admin.settings': 'Settings · Admin',
  'pageTitle.admin.githubApp': 'GitHub App · Admin',
  // An admin address that matches no page (`admin/not-found.tsx`).
  'pageTitle.admin.notFound': 'Page not found · Admin',
} as const;
