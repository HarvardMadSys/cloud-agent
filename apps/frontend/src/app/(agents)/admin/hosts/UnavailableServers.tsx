'use client';

// The servers that cannot take work and the host records of removed ones, in a
// closed disclosure under the inventory. A removed host's record can be
// forgotten from here.

import { Disclosure } from '@/components/ui/Disclosure';
import type { AgentRunnerHost } from '@/lib/api/admin';

import { buttonClass } from './compute-ui';

interface ServerGroup {
  name: string;
  host?: AgentRunnerHost;
  members: AgentRunnerHost[];
}

export default function UnavailableServers({
  servers,
  hosts,
  busy,
  onForget,
}: {
  servers: ServerGroup[];
  hosts: AgentRunnerHost[];
  busy: boolean;
  onForget: (host: string) => void;
}) {
  const inactive = servers.filter((server) => !server.host || server.host.status === 'disabled');
  const disabled = hosts.filter((host) => host.status === 'disabled');
  if (inactive.length === 0 && disabled.length === 0) return null;
  return (
    <Disclosure
      className="text-sm text-secondary"
      summary="Unavailable servers and removed Host records"
      summaryClassName="min-h-11 transition-colors"
    >
      <ul className="mt-1 space-y-2">
        {inactive
          .filter((server) => !server.members.some((host) => host.status === 'disabled'))
          .map((server) => (
            <li key={server.name}>
              {server.name} — {server.host?.status ?? 'unavailable'}
            </li>
          ))}
        {disabled.map((host) => (
          <li key={host.host} className="flex flex-wrap items-center gap-3">
            <span>{host.host} — disabled</span>
            <button
              type="button"
              aria-disabled={busy}
              onClick={() => {
                if (!busy) onForget(host.host);
              }}
              className={`${buttonClass} ui-button-held`}
            >
              Forget {host.host}
            </button>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}
