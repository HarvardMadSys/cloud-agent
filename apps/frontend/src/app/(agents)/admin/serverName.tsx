import Link from 'next/link';

/** Where an admin page sends a click on a server's name: the Servers page. */
export const SERVERS_HREF = '/admin/hosts';

/**
 * The name the admin console gives a host, as the Servers page groups it: the
 * physical server name the host reported, else its host ID. The ID stays what
 * actions and filters use; the name is only shown.
 */
export function serverName(host: string, reported?: unknown): string {
  return typeof reported === 'string' && reported.trim() ? reported.trim() : host;
}

/** Servers' hover text: their names, then the host IDs that are not already shown as one. */
export function serverTitle(names: readonly string[], hosts: readonly string[]): string {
  const ids = hosts.filter((host) => !names.includes(host));
  const shown = names.join(', ');
  if (!ids.length) return shown;
  return `${shown} · host ID${ids.length === 1 ? '' : 's'} ${ids.join(', ')}`;
}

/**
 * One server, named as the Servers page names it, with its host ID on hover.
 * `reported` is the name a read returned beside the ID (`physical_host`).
 */
export function ServerName({
  host,
  reported,
  link = false,
  className = '',
}: {
  host: string;
  reported?: string | null;
  /** Make the name a link to the Servers page. */
  link?: boolean;
  className?: string;
}) {
  const name = serverName(host, reported);
  const title = serverTitle([name], [host]);
  if (!link) {
    return (
      <span className={className} title={title}>
        {name}
      </span>
    );
  }
  return (
    <Link href={SERVERS_HREF} className={`hover:underline ${className}`} title={title}>
      {name}
    </Link>
  );
}
