import Link from 'next/link';

export const SERVERS_HREF = '/admin/servers';
export const ADD_SERVER_HREF = `${SERVERS_HREF}/add`;
const OPERATIONS = 'operations';
const AUTO_SCALING = 'auto-scaling';
/** The list of servers with Operations open over it. */
export const OPERATIONS_HREF = `${SERVERS_HREF}?${OPERATIONS}`;
/** The list of servers with what auto-scaling does open over it. */
export const AUTO_SCALING_HREF = `${SERVERS_HREF}?${AUTO_SCALING}`;
type Query = { has: (name: string) => boolean } | null;
/** Whether an address asks for {@link OPERATIONS_HREF}. */
export const asksForOperations = (query: Query) => query?.has(OPERATIONS) ?? false;
/** Whether an address asks for {@link AUTO_SCALING_HREF}. */
export const asksForAutoScaling = (query: Query) => query?.has(AUTO_SCALING) ?? false;

/** The tabs of a server's page, by the last part of its address; the first has none. */
export type ServerTab = 'overview' | 'settings' | 'lease' | 'history';
export const SERVER_TABS: readonly ServerTab[] = ['overview', 'settings', 'lease', 'history'];
/** Whether a tab has settings to change. */
export const hasSettings = (tab: ServerTab) => tab === 'settings' || tab === 'lease';

/**
 * One server's page. `id` is what the control plane knows the server by, or any of its hosts, which
 * the page finds the server from.
 */
export function serverHref(id: string, tab: ServerTab = 'overview'): string {
  const page = `${SERVERS_HREF}/${encodeURIComponent(id)}`;
  return tab === 'overview' ? page : `${page}/${tab}`;
}

/** The `id` of a page's address; one that is typed wrong names no server. */
export function serverId(part: string): string {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

/** The physical server name the host reported, else its host ID. */
export function serverName(host: string, reported?: unknown): string {
  return typeof reported === 'string' && reported.trim() ? reported.trim() : host;
}

/** The names, then the host IDs that are not already shown as one. */
export function serverTitle(names: readonly string[], hosts: readonly string[]): string {
  const ids = hosts.filter((host) => !names.includes(host));
  const shown = names.join(', ');
  if (!ids.length) return shown;
  return `${shown} · host ID${ids.length === 1 ? '' : 's'} ${ids.join(', ')}`;
}

/** One server, named as the Servers page names it, with its host ID on hover. */
export function ServerName({
  host,
  given,
  reported,
  link = false,
  className = '',
}: {
  host: string;
  /** Its name in `useHostNames`, once that is read. */
  given?: string;
  /** The machine's own name, which stands in for it. */
  reported?: string | null;
  link?: boolean;
  className?: string;
}) {
  const name = given ?? serverName(host, reported);
  const title = serverTitle([name], [host]);
  if (!link) {
    return (
      <span className={className} title={title}>
        {name}
      </span>
    );
  }
  return (
    <Link href={serverHref(host)} className={`hover:underline ${className}`} title={title}>
      {name}
    </Link>
  );
}
