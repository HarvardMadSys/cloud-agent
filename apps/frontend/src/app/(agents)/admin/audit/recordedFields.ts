// What the fields of an entry are: settings, or what the page of its object has words for.
import type { AdminAuditLogEntry } from '@/lib/api/admin';

import type { NamedSetting } from './changes';
import { documentsOf } from './savedSettings';

const choices = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));

/** What an account may do, as Users has it. */
const ACCOUNT: NamedSetting[] = [
  {
    key: 'admission',
    label: 'Access',
    choices: choices({
      pending: 'Waiting',
      approved: 'Approved',
      rejected: 'Declined',
      revoked: 'Withdrawn',
      not_applied: 'Not applied',
    }),
  },
  {
    key: 'status',
    label: 'Account',
    choices: choices({ active: 'Active', suspended: 'Suspended', deleted: 'Closed' }),
  },
  { key: 'is_admin', label: 'Administrator', choices: choices({ true: 'Yes', false: 'No' }) },
  {
    key: 'running_turns',
    label: 'Running turns',
    choices: choices({ default: 'Default', 'no limit': 'No limit' }),
  },
];

/** By the kind of what the entry is about. */
const FIELDS: Record<string, NamedSetting[] | undefined> = {
  account: ACCOUNT,
  runtime: [{ key: 'version', label: 'Version', unset: 'Default' }],
};

/** What earlier releases stored and none does now. */
const FORMER: NamedSetting[] = ['cloudlab', 'chameleon'].map((provider) => ({
  key: `${provider}.host_key_source`,
  label: 'SSH host-key checking',
  choices: choices({
    registration: 'Registered by the node at first boot',
    known_hosts: 'Verified keys saved on the SSH key',
  }),
}));

/** The documents that only the page of a server has. */
const OF_ONE_SERVER = ['server', 'lease'];

/**
 * What the fields of an entry are called. Other documents have settings with the same keys: Renew
 * automatically of a lease, Auto-scaling and Archive to S3 are all `enabled`.
 */
export function fieldsOf(entry: AdminAuditLogEntry, definitions: NamedSetting[]): NamedSetting[] {
  const own = FIELDS[entry.target_type];
  if (own) return own;
  const documents = documentsOf(entry);
  const theirs = definitions.filter(
    ({ document }) =>
      document === undefined ||
      (documents ? documents.includes(document) : !OF_ONE_SERVER.includes(document)),
  );
  return [...theirs, ...FORMER];
}
