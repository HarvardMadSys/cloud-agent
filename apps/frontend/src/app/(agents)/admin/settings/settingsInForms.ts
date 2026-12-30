// The settings that today's forms save, and where each is. It goes with those forms, once rows
// replace them.
import { SERVER_SETUP } from './servers/addresses';
import { subjectHref } from './subjects';

/**
 * Stored documents whose settings still have forms of their own, under Servers and Auto-scaling.
 * They get no rows, so that no value is on a page twice.
 */
export const IN_FORMS: ReadonlySet<string> = new Set(['compute', 'autoscaling']);

const SETUP = 'server_setup.';

/** Where a setting of these documents is. The form that prepares servers has a page of its own. */
export const hrefInForms = (subject: string, key: string) =>
  key.startsWith(SETUP) ? `${SERVER_SETUP}#${key}` : subjectHref(subject, key);

/** Where a setting is, by its document and the key of its subject. */
export const settingHref = (document: string, subject: string, key: string) =>
  (IN_FORMS.has(document) ? hrefInForms : subjectHref)(subject, key);

/** The one setting that has a form to itself, which a search finds by more words. */
export const NEW_SERVER_KEY = hrefInForms('servers', 'ssh_connection_id');

/** The fields of the form that prepares servers, by what follows `server_setup.` in the key. */
const SETUP_FIELDS: Record<string, string | undefined> = {
  slots: 'slots',
  chat_network_pool: 'pool',
  dns_server: 'dns',
  protected_cidrs: 'blocked',
  'control.username': 'username',
  'control.address': 'address',
  'control.port': 'port',
};

/** The field of that form that the address on screen names, as the form calls it. */
export function addressedSetupField() {
  const { hash } = window.location;
  if (!hash.startsWith(`#${SETUP}`)) return undefined;
  return SETUP_FIELDS[hash.slice(SETUP.length + 1)];
}

/** The setting in the address on screen. A new object each time that a link leads to it. */
export interface Addressed {
  subject: string;
  key: string;
}

/** The subject that is a form from top to bottom, so that an address in it is never of a row. */
export const IN_ONE_FORM = 'auto-scaling';

/** The id of the section with the form that has it. */
export function sectionOf({ subject, key }: Addressed) {
  if (subject === IN_ONE_FORM) return 'compute-setting-autoscaling';
  return `compute-setting-${key === 'ssh_connection_id' ? 'ssh-key' : key.split('.')[0]}`;
}
