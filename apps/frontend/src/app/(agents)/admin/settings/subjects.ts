// What an address of the settings needs, so that a page with a link to one loads no more.

export const SETTINGS = '/admin/settings';

/** The address of a subject, or of one setting in it. */
export const subjectHref = (subject: string, key?: string) =>
  `${SETTINGS}/${subject}${key ? `#${key}` : ''}`;

/** The subjects before the server has published them, so that a page opens with its title. */
export const EXPECTED_SUBJECTS = [
  { key: 'general', title: 'General', section: 'Service' },
  { key: 'sign-in', title: 'Sign-in', section: 'Service' },
  { key: 'messages', title: 'Email and SMS', section: 'Service' },
  { key: 'tasks', title: 'Tasks', section: 'Work' },
  { key: 'models', title: 'Models', section: 'Work' },
  { key: 'integrations', title: 'Integrations', section: 'Work' },
  { key: 'sandboxes', title: 'Sandboxes', section: 'Infrastructure' },
  { key: 'servers', title: 'Servers', section: 'Infrastructure' },
  { key: 'auto-scaling', title: 'Auto-scaling', section: 'Infrastructure' },
  { key: 'security', title: 'Security', section: 'Administration' },
  { key: 'alerts', title: 'Alerts and logs', section: 'Administration' },
];

/** The subject at `pathname`: null at the settings' own page, undefined outside the settings. */
export function subjectAt(pathname: string): string | null | undefined {
  // A trailing slash is the same address.
  const path = pathname.replace(/\/+$/, '');
  if (path === SETTINGS) return null;
  const key = path.startsWith(`${SETTINGS}/`) ? path.slice(SETTINGS.length + 1) : '';
  // Creating the GitHub App is a page of its own under this address.
  return key && !key.includes('/') && key !== 'github-app' ? key : undefined;
}

/** Where the sections of today's compute settings stand, for a link that names one. */
const COMPUTE_SECTION = /^compute-setting-(.+)$/;
export const subjectOfComputeSection = (hash: string) => {
  const section = COMPUTE_SECTION.exec(hash)?.[1];
  return section && (section === 'autoscaling' ? 'auto-scaling' : 'servers');
};
