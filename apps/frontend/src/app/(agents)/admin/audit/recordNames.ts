import type { ComputeConnection } from '@/lib/api/compute';
import type { ServerName } from '@/lib/api/serverNames';

interface RecordName {
  name: string;
  kind: 'server' | 'account' | 'key';
}

/**
 * What the console calls the servers, cloud accounts and SSH keys that a record has only the ID of,
 * by that ID. One that was removed since is not in it.
 */
export type RecordNames = ReadonlyMap<string, RecordName>;

export function recordNames(
  servers: ReadonlyMap<string, ServerName>,
  connections: Pick<ComputeConnection, 'id' | 'name' | 'provider_id'>[],
): RecordNames {
  const names = new Map<string, RecordName>();
  for (const [host, { name }] of servers) names.set(host, { name, kind: 'server' });
  for (const { id, name, provider_id: provider } of connections)
    names.set(id, { name, kind: provider === 'existing_ssh' ? 'key' : 'account' });
  return names;
}
