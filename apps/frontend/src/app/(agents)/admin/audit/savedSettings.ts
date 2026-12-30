// The settings that an entry is about: those that are stored together, by its target.
import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { serverHref } from '../serverName';
import { settingHref } from '../settings/settingsInForms';
import type { NamedSetting } from './changes';

/** What they are of, and the document that they are published with. */
const STORED: Record<string, { name: string; document?: string } | undefined> = {
  application: { name: 'Settings of the service', document: 'application' },
  host_defaults: { name: 'Settings of all servers', document: 'servers' },
  sandbox_archive: { name: 'Sandbox archive', document: 'sandbox-archive' },
  cloudlab_autoscaling: { name: 'Auto-scaling', document: 'autoscaling' },
  cloudlab_defaults: { name: 'CloudLab defaults', document: 'compute' },
  chameleon_defaults: { name: 'Chameleon defaults', document: 'compute' },
  compute_defaults: { name: 'Defaults of new servers', document: 'compute' },
  compute_ssh_key: { name: 'SSH key of new servers', document: 'compute' },
  server_setup: { name: 'Server setup', document: 'compute' },
  alert_webhook_url: { name: 'Alert webhook' },
  github_app: { name: 'GitHub App' },
  pgadmin: { name: 'pgAdmin' },
};

/** What is stored together under `id`. Undefined for what this release does not know. */
export const settingsName = (id: string) => STORED[id]?.name;

/** The documents of the settings that an entry is about. A server has its own of all servers'. */
export function documentsOf({
  target_type: type,
  target_id: id,
}: Pick<AdminAuditLogEntry, 'target_type' | 'target_id'>): string[] | undefined {
  if (type === 'host') return ['server', 'servers'];
  if (type === 'compute_server') return ['lease'];
  const document = type === 'setting' ? STORED[id]?.document : undefined;
  return document === undefined ? undefined : [document];
}

/**
 * Where the setting `key` is that an entry changed: in Settings, or on the page of its server.
 * Undefined for one that is none now, or whose server is gone.
 */
export function hrefOfChange(
  entry: AdminAuditLogEntry,
  key: string,
  definitions: NamedSetting[],
  servers: ReadonlyMap<string, string>,
): string | undefined {
  const documents = documentsOf(entry) ?? [];
  const { document, page } =
    definitions.find((one) => one.key === key && documents.includes(one.document ?? '')) ?? {};
  if (!document) return undefined;
  const { target_type: type, target_id: id } = entry;
  if (type === 'setting') return page && settingHref(document, page, key);
  const tab = document === 'lease' ? 'lease' : 'settings';
  return servers.has(id) ? `${serverHref(id, tab)}#${key}` : undefined;
}
