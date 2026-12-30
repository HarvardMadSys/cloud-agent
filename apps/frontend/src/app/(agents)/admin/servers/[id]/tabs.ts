import type { ServerTab } from '../../serverName';

/** What the strip of tabs is called. */
export const TABS_LABEL = 'Server sections';

const TABS: readonly ServerTab[] = ['settings', 'lease', 'history'];

/** The tab an address names after the server; null for one that is not a server's. */
export function serverTab(rest: string[] | undefined): ServerTab | null {
  if (!rest?.length) return 'overview';
  return rest.length === 1 ? (TABS.find((tab) => tab === rest[0]) ?? null) : null;
}
