import type { ConnectionUses } from '../../reads/connections';

export const NO_USES: ConnectionUses = {
  newServers: false,
  autoscaling: false,
  setup: false,
  servers: [],
};

/** What uses an account or a key besides the servers it is saved with, in words. */
export function otherUses({ newServers, autoscaling, setup }: ConnectionUses): string[] {
  return [
    ...(newServers ? ['New servers'] : []),
    ...(autoscaling ? ['Auto-scaling'] : []),
    ...(setup ? ['Server setup'] : []),
  ];
}

/** The same in one line, with the servers counted. Empty where nothing uses it. */
export function usesLine(uses: ConnectionUses): string {
  const { length } = uses.servers;
  return [
    ...otherUses(uses),
    ...(length ? [`${length} ${length === 1 ? 'server' : 'servers'}`] : []),
  ]
    .join(', ')
    .replace(/, Server setup/, ', server setup')
    .replace(/, Auto-scaling/, ', auto-scaling');
}
