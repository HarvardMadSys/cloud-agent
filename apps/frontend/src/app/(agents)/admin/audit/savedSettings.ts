// The settings that an entry is about: those that are stored together, by its target.
import type { AdminAuditLogEntry } from '@/lib/api/admin';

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

/** What an entry, or a filter for its like, is about. Undefined where that has no name here. */
export const settingsName = (type: string, id: string) =>
  type === 'setting' ? STORED[id]?.name : undefined;

/** Where the setting `key` is that an entry changed. Undefined for one that is none now. */
export function hrefOfChange(
  { target_type: type, target_id: id }: AdminAuditLogEntry,
  key: string,
  definitions: NamedSetting[],
): string | undefined {
  const document = type === 'setting' ? STORED[id]?.document : undefined;
  const setting = definitions.find((one) => one.document === document && one.key === key);
  return document && setting?.page ? settingHref(document, setting.page, key) : undefined;
}
