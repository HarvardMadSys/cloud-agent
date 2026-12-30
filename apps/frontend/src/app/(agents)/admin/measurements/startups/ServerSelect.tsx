import { useMemo } from 'react';

import { Select } from '@/components/ui/Select';

import { useAdminView } from '../../adminKept';
import { computeServers } from '../../reads/servers';
import { serverName } from '../../serverName';
import { useAdminRead } from '../../useAdminRead';

const ALL = '';
/** The page's own reads say so. */
const ignoreDenied = () => {};

/** The servers by host ID, each named as the rows name it. Empty until they are read. */
function useServers(): Map<string, string> {
  const { data } = useAdminRead(useAdminView(computeServers), 0, ignoreDenied);
  return useMemo(() => {
    const hosts = data?.hosts ?? [];
    const names = hosts.map(({ host, physical_host }) => serverName(host, physical_host));
    const isTwice = (name: string) => names.indexOf(name) !== names.lastIndexOf(name);
    return new Map(
      hosts.map(({ host }, at) => [
        host,
        isTwice(names[at]) ? `${names[at]} · ${host}` : names[at],
      ]),
    );
  }, [data]);
}

/** The name of a server whose startups the page is held to. */
export function useServerName(host: string | null): string | null {
  const names = useServers();
  return host === null ? null : (names.get(host) ?? host);
}

/** Holds the page to the startups of one server. */
export function ServerSelect({
  host,
  onChange,
}: {
  /** The server's host ID, or null for all of them. */
  host: string | null;
  onChange: (host: string | null) => void;
}) {
  const names = useServers();
  const servers = [...names].map(([value, label]) => ({ value, label }));
  // An address may name one that is gone.
  if (host !== null && !names.has(host)) servers.push({ value: host, label: host });
  servers.sort((a, b) => a.label.localeCompare(b.label));
  return (
    <Select
      aria-label="Server"
      title={host ?? 'Where the turns started'}
      value={host ?? ALL}
      onValueChange={(next) => onChange(next || null)}
      options={[{ value: ALL, label: 'All servers' }, ...servers]}
      searchable={servers.length > 8}
      className="ui-input w-[8.25rem] shrink-0 px-2.5 text-[13px]"
    />
  );
}
