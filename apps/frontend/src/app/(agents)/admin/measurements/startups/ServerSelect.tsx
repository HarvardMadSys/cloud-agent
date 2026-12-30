import { Select } from '@/components/ui/Select';

import { useDistinctNames } from '../../serverNames';

const ALL = '';

/** The name of a server whose startups the page is held to. */
export function useServerName(host: string | null): string | null {
  const names = useDistinctNames();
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
  const names = useDistinctNames();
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
