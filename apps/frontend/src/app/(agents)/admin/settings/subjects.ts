// What an address of the settings needs, so that a page with a link to one loads no more.

export const SETTINGS = '/admin/settings';

/** The address of a subject, or of one setting in it. */
export const subjectHref = (subject: string, key?: string) =>
  `${SETTINGS}/${subject}${key ? `#${key}` : ''}`;

/** The address of the setting `key`, whichever subject it is in. */
export const settingHref = (key: string) => `${SETTINGS}#${encodeURIComponent(key)}`;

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

/** A setting as an address names it: Auto-scaling has some of the keys of other subjects again. */
interface Addressed {
  key: string;
  /** Its subject, where the address may be of another one. */
  subject?: string;
}

const SSH_KEY = 'ssh_connection_id';
/** The sections of the former compute forms, each with the setting that stands in its place. */
const FORMER_SECTIONS: Record<string, Addressed> = {
  'ssh-key': { key: SSH_KEY },
  // Over the SSH key stand the rows of these.
  accounts: { key: SSH_KEY },
  keys: { key: SSH_KEY },
  setup: { key: SSH_KEY },
  cloudlab: { key: 'cloudlab.project', subject: 'servers' },
  chameleon: { key: 'chameleon.duration', subject: 'servers' },
  autoscaling: { key: 'enabled', subject: 'auto-scaling' },
};
const FORMER_KEYS: Record<string, string> = {
  'archive-setting-checkpoints': 'checkpoints_enabled',
  'archive-setting-s3_uri': 'bucket',
};

/** The setting that `hash` names, also in an address of the former pages. */
export function settingIn(hash: string): Addressed {
  const section = hash.replace(/^compute-setting-/, '');
  if (section !== hash) return FORMER_SECTIONS[section] ?? { key: section };
  const field = hash.replace(/^cloudlab-setting-/, '');
  if (field !== hash) return { key: `cloudlab.${field}`, subject: 'servers' };
  return { key: FORMER_KEYS[hash] ?? hash.replace(/^(application|host|archive)-setting-/, '') };
}
