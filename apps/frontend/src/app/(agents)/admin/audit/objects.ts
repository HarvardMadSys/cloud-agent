// What an entry is about: what the rest of the console calls it, and the page that has it.
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { asRecord } from '@/lib/record';
import { shortId } from '@/lib/shortId';

import { adminSandboxHref } from '../adminLinks';
import { agentName } from '../agents/agentNames';
import { serverHref } from '../serverName';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from '../settings/servers/addresses';
import { subjectHref } from '../settings/subjects';
import type { RecordNames } from './recordNames';
import { settingsName } from './savedSettings';

type About = Pick<AdminAuditLogEntry, 'target_type' | 'target_id' | 'target_label' | 'details'>;

export interface AuditObject {
  name: string;
  /** Where it is. One that is gone has no page. */
  href?: string;
  /** The page of all of its kind, for one that may be gone: nothing that is read here says so. */
  page?: { name: string; href: string };
}

/** What names the things that an entry has only the ID of. */
interface Names {
  records: Pick<RecordNames, 'known' | 'gone'>;
  /** The servers that there are now (`useServers`). */
  servers: ReadonlyMap<string, string>;
}

type Told = (about: About & { id: string }, names: Names) => AuditObject | undefined;

/** `Admin token deploy-bot`, or `Admin token …K8W9YZ` for one whose name is not known. */
const named = (kind: string, name: unknown, id: string) =>
  `${kind} ${typeof name === 'string' && name ? name : shortId(id)}`;

const SETUP_PAGE = { name: 'Server setup', href: SERVER_SETUP };
const TOKENS_PAGE = { name: 'Security', href: '/admin/security#admin-tokens' };
const MODELS_PAGE = { name: 'Models', href: '/admin/models' };
const DOMAINS_PAGE = {
  name: 'Sign-in settings',
  href: subjectHref('sign-in', 'accounts.signup_domains'),
};

const server: Told = ({ id, target_type: type, target_label: label, details }, names) => {
  const { host } = asRecord(details);
  const recorded = type === 'host' ? id : (names.records.known.get(String(host))?.name ?? label);
  return {
    name: named('Server', names.servers.get(id) ?? recorded, id),
    href: names.servers.has(id) ? serverHref(id) : undefined,
  };
};

const connection: Told = ({ id }, { records: { known, gone } }) => {
  const own = known.get(id);
  if (own?.kind === 'key') return { name: `SSH key ${own.name}`, href: SSH_KEYS };
  if (own) return { name: `Cloud account ${own.name}`, href: CLOUD_ACCOUNTS };
  const name = named('Cloud account or SSH key', null, id);
  return { name: gone.has(id) ? `${name} (removed)` : name };
};

const DATABASE: Record<string, string | undefined> = {
  pgadmin: 'pgAdmin',
  backup: 'Database backup',
};

/** By the kind that the server records. Undefined for what has no name of its own. */
const OBJECTS: Record<string, Told | undefined> = {
  account: ({ id, target_label: label }) => ({
    name: id === 'all' ? 'Every account' : named('Account', label, id),
  }),
  admin_token: ({ id, details }) => ({
    name:
      id === 'shared' ? 'Shared recovery token' : named('Admin token', asRecord(details).name, id),
    page: TOKENS_PAGE,
  }),
  broadcast: ({ id }) => ({
    name: named('Announcement', null, id),
    href: `/admin/users/announcements/${encodeURIComponent(id)}`,
  }),
  compute_connection: connection,
  compute_operation: ({ id }) => ({ name: named('Server operation', null, id) }),
  compute_profile: ({ id }) => ({ name: named('Server setup', null, id), page: SETUP_PAGE }),
  compute_server: server,
  database: ({ id }) => ({ name: DATABASE[id] ?? 'Database', href: '/admin/database' }),
  host: (about, names) => (about.id === 'any' ? { name: 'Any server' } : server(about, names)),
  measurement: () => ({ name: 'Measurements', href: '/admin/measurements' }),
  model_source: ({ id, details }) => ({
    name: named('Model connection', asRecord(details).name, id),
    page: MODELS_PAGE,
  }),
  runtime: ({ id }) => ({ name: `Agent ${agentName(id)}`, href: '/admin/agents' }),
  sandbox: ({ id }) => ({ name: `Sandbox ${id}`, href: adminSandboxHref(id) }),
  setting: ({ id }) => {
    const name = settingsName(id);
    return name === undefined ? undefined : { name };
  },
  signup_domain: ({ id, details }) => ({
    name: `Sign-up domain ${asRecord(details).wildcard === true ? '*.' : ''}${id}`,
    page: DOMAINS_PAGE,
  }),
};

export const objectOf = (about: About, names: Names): AuditObject | undefined =>
  OBJECTS[about.target_type]?.({ ...about, id: about.target_id }, names);

/** What has its name from an entry about it, or from a read. The ID of others is enough. */
const NAMED_BY: Record<string, 'entry' | 'read' | undefined> = {
  account: 'entry',
  admin_token: 'entry',
  model_source: 'entry',
  signup_domain: 'entry',
  compute_connection: 'read',
  compute_server: 'read',
  host: 'read',
};

/** What the filter for one thing calls it. `entry` is the newest about it, where there is one. */
export function objectFiltered(
  { type, id }: { type: string; id: string },
  entry: AdminAuditLogEntry | undefined,
  names: Names,
) {
  const bare = { target_type: type, target_id: id, target_label: null, details: null };
  return {
    name: objectOf(entry ?? bare, names)?.name ?? `${type} ${id}`,
    namedBy: NAMED_BY[type] ?? 'id',
  };
}
