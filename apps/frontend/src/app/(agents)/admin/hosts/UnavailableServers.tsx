'use client';

// The servers that cannot take work and the host records of removed ones, in a
// closed disclosure under the inventory. A removed host's record can be
// forgotten from here.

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
    <details className="group text-sm text-secondary">
      <summary className="ui-focus-ring -ml-2 inline-flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-lg px-2 transition-colors hover:text-foreground [&::-webkit-details-marker]:hidden">
        <svg
          aria-hidden="true"
          viewBox="0 0 10 10"
          className="h-2.5 w-2.5 transition-transform duration-snappy ease-spring-snappy group-open:rotate-90"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="m3.75 2.5 2.5 2.5-2.5 2.5" />
        </svg>
        Unavailable servers and removed Host records
      </summary>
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
              disabled={busy}
              onClick={() => onForget(host.host)}
              className={buttonClass}
            >
              Forget {host.host}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}
