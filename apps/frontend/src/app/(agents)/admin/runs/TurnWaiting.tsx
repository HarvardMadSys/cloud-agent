import Link from 'next/link';
import type { ReactNode } from 'react';

import type { AdminRun, AdminTurnWait } from '@/lib/api/adminRuns';
import { clockTime } from '@/components/features/admin/dates';
import { Callout } from '@/components/ui/Callout';
import { WarningIcon } from '@/components/ui/icons';

import { AccountName } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { agentName } from '../agents/agentNames';
import { DETAIL_LINK as LINK } from '../console';
import { settingHref } from '../settings/subjects';
import { SERVERS_HREF, ServerName } from '../serverName';
import { useHostNames } from '../serverNames';
import { Time } from '../shared';

type Cause = AdminTurnWait['cause'];

/** What a cause is said of. */
interface Waiting {
  wait: AdminTurnWait;
  run: Pick<AdminRun, 'user_id' | 'runtime'>;
}

function Server({ wait: { host, physical_host: name } }: Waiting) {
  const servers = useHostNames();
  if (!host) return <>A server</>;
  return <ServerName host={host} given={servers.get(host)} reported={name} link className={LINK} />;
}

function Owner({ run }: Waiting) {
  return <AccountName id={run.user_id} />;
}

function Servers({ children }: { children: ReactNode }) {
  return (
    <Link href={SERVERS_HREF} className={LINK}>
      {children}
    </Link>
  );
}

function Sandbox({ wait }: Waiting) {
  if (!wait.sandbox_id) return <>sandbox</>;
  return (
    <Link href={adminSandboxHref(wait.sandbox_id)} className={LINK}>
      sandbox
    </Link>
  );
}

type ServerCause = Extract<Cause, `server_${string}` | 'restore_failed'>;

/** The places taken; a limit that was lowered can be below them. */
function places({ slots_used: used, slots, said_of: of }: AdminTurnWait): string {
  if (used == null || slots == null) return '';
  if (used <= slots) return `, with ${used} of ${slots} places taken`;
  return `, with ${used} places taken, and ${of === 'every' ? 'their' : 'its'} limit is ${slots}`;
}

/** What keeps a server from the turn, said of one server or of every one. */
const KEEPS: Record<ServerCause, (wait: AdminTurnWait) => string> = {
  server_removed: () => 'was removed. The turn starts if the server is added back',
  server_without_isolation: () => 'has no virtual machine isolation (Kata), which the turn needs',
  server_offline: () => 'is offline',
  server_outdated: () => 'has to be updated first',
  server_held: () => 'is kept from new turns by its lease or by an operation on it',
  server_provider_not_ready: () => 'is not ready at its cloud provider',
  server_provider_not_read: () =>
    'takes no new sandbox while its state at the cloud provider is not known',
  server_draining: () => 'is paused, being updated or being removed',
  server_not_ready: () => 'is not ready yet',
  restore_failed: () => 'failed to restore the sandbox, and waits a while',
  server_short_of_room: () => 'is short of storage or memory',
  server_full: (wait) => `is full${places(wait)}`,
};

/** What says it better of every server than the words for one. */
const OF_EVERY: Partial<Record<ServerCause, ReactNode>> = {
  server_without_isolation: (
    <>
      This turn needs a <Servers>server</Servers> with virtual machine isolation (Kata), and there
      is none.
    </>
  ),
  server_offline: (
    <>
      <Servers>No server</Servers> that can run this turn is online.
    </>
  ),
  server_outdated: (
    <>
      <Servers>No server</Servers> that is online runs the current version, which a new sandbox
      needs.
    </>
  ),
};

/** Of the one server that can run the turn, of every one that could, or of the nearest of them. */
function ofServers(cause: ServerCause) {
  return function OfServers(of: Waiting) {
    const keeps = KEEPS[cause](of.wait);
    if (of.wait.said_of === 'only') {
      return (
        <>
          Only <Server {...of} /> can run this turn, and it {keeps}.
        </>
      );
    }
    if (of.wait.said_of === 'nearest') {
      return (
        <>
          <Servers>No server</Servers> can take this turn now. The nearest is <Server {...of} />,
          which {keeps}.
        </>
      );
    }
    return (
      OF_EVERY[cause] ?? (
        <>
          <Servers>Every server</Servers> that could run this turn {keeps}.
        </>
      )
    );
  };
}

const LeavesRestore = ofServers('restore_failed');

function RestoreFailed(of: Waiting) {
  // One server leaves the next restore to the others, which cannot take it.
  if (of.wait.said_of === 'nearest') return <LeavesRestore {...of} />;
  return (
    <>
      The last restore of its <Sandbox {...of} /> failed. The next one waits a while.
    </>
  );
}

function AccountLimit(of: Waiting) {
  const { running_turns: running, turn_limit: limit, own_limit: own } = of.wait;
  return (
    <>
      <Owner {...of} /> is running {running === 1 ? '1 turn' : `${running} turns`}, and{' '}
      {own ? (
        `this account may run ${limit} at once`
      ) : (
        <Link href={settingHref('turns.max_running_per_user')} className={LINK}>
          an account may run {limit} at once
        </Link>
      )}
      .
    </>
  );
}

function Earlier({ wait }: Waiting) {
  if (!wait.earlier) return null;
  const { id, turn_no: number, state } = wait.earlier;
  return (
    <>
      <Link href={`/admin/runs/${encodeURIComponent(id)}`} className={LINK}>
        Turn {number}
      </Link>{' '}
      of this task {state === 'running' ? 'is still running' : 'comes first, and waits too'}.
    </>
  );
}

/** Why a server gave the turn back, by the code that it sends. */
const SERVER_GAVE_BACK: Record<string, string> = {
  control_plane_unavailable: 'the control plane did not answer it',
  launch_failed: 'it could not start the turn’s process',
  sandbox_busy: 'the sandbox was busy',
  sandbox_checkpoint_invalid: 'it found the sandbox’s checkpoint invalid',
  sandbox_disk_full: 'it has no disk space to save the task’s files',
  sandbox_manager_timeout: 'it did not load the environment’s snapshot in time',
  sandbox_manager_unavailable: 'its sandbox service did not answer',
  sandbox_out_of_processes: 'the sandbox had no process left for it',
  sandbox_restore_failed: 'it could not restore the sandbox',
  sandbox_stopped: 'the sandbox was not running',
  source_stopped: 'the download of its repository was stopped',
};

/** Why the control plane took the turn back from a server, which did nothing wrong. */
const CONTROL_PLANE_GAVE_BACK: Record<string, string> = {
  claim_failed: 'it could not prepare the turn for a server',
  credential_unavailable: 'something the turn needs, such as a credential, was not available',
  fork_in_progress: 'the task was being forked',
  host_not_online: 'the server had stopped taking new tasks',
};

function GivenBack(of: Waiting) {
  const reason = of.wait.reason ?? '';
  const before = 'gave this turn back before it began';
  if (SERVER_GAVE_BACK[reason]) {
    return (
      <>
        <Server {...of} /> {before}: {SERVER_GAVE_BACK[reason]}.
      </>
    );
  }
  if (CONTROL_PLANE_GAVE_BACK[reason]) {
    return (
      <>
        The control plane {before}: {CONTROL_PLANE_GAVE_BACK[reason]}.
      </>
    );
  }
  return <>This turn was given back before it began{reason && ` (${reason})`}.</>;
}

function HandedBack(of: Waiting) {
  const { retry_at: until } = of.wait;
  return (
    <>
      <GivenBack {...of} />{' '}
      {until ? (
        <>
          It is offered again at <Time value={until}>{clockTime(until)}</Time>.
        </>
      ) : (
        'It is offered to the servers again.'
      )}
    </>
  );
}

/** Each cause in words, with a link to what an administrator would open next. */
const WORDS: Record<Exclude<Cause, 'unknown'>, (of: Waiting) => ReactNode> = {
  not_set_up: () => (
    <>
      No turn can start: the{' '}
      <Link href={settingHref('control_signing_secret')} className={LINK}>
        server signing key
      </Link>{' '}
      is empty.
    </>
  ),
  account_out_of_use: (of) => (
    <>
      <Owner {...of} /> may not use agents any more, so this turn will be cancelled.
    </>
  ),
  handed_back: HandedBack,
  earlier_turn: Earlier,
  account_limit: AccountLimit,
  server_removed: ofServers('server_removed'),
  server_without_isolation: ofServers('server_without_isolation'),
  server_offline: ofServers('server_offline'),
  server_outdated: ofServers('server_outdated'),
  server_held: ofServers('server_held'),
  server_provider_not_ready: ofServers('server_provider_not_ready'),
  server_provider_not_read: ofServers('server_provider_not_read'),
  server_draining: ofServers('server_draining'),
  server_not_ready: ofServers('server_not_ready'),
  server_short_of_room: ofServers('server_short_of_room'),
  server_full: ofServers('server_full'),
  sandbox_left_server: (of) => (
    <>
      Its <Sandbox {...of} /> was moved away from <Server {...of} />, which cannot take it back, and
      there is no other server that can run this turn.
    </>
  ),
  sandbox_busy: (of) => (
    <>
      Its <Sandbox {...of} /> is being stopped, deleted, copied or restored.
    </>
  ),
  archives_off: (of) => (
    <>
      Its <Sandbox {...of} /> is only in its S3 checkpoint, and{' '}
      <Link href="/admin/settings/sandboxes#enabled" className={LINK}>
        Sandbox archives
      </Link>{' '}
      is off.
    </>
  ),
  restore_failed: RestoreFailed,
  sign_in: (of) => (
    <>
      <Owner {...of} /> has to sign in to {agentName(of.run.runtime)} first.
    </>
  ),
  restoring: (of) => (
    <>
      <Server {...of} /> is restoring its <Sandbox {...of} />.
    </>
  ),
  starting: (of) => (
    <>
      <Server {...of} /> is starting it.
    </>
  ),
};

/** What passes without an administrator. Every other cause is a warning. */
const ORDINARY: ReadonlySet<Cause> = new Set<Cause>([
  'earlier_turn',
  'account_limit',
  'server_full',
  'sandbox_busy',
  'sign_in',
  'restoring',
  'starting',
]);

/**
 * Why a turn has not begun, where a failed one says why it failed. Nothing is said of a cause that
 * is not known, or that this release has no words for. `lead` comes first where the page is not the
 * turn's own.
 */
export function TurnWaiting({ wait, run, lead }: Waiting & { lead?: ReactNode }) {
  const Words = wait.cause === 'unknown' ? undefined : WORDS[wait.cause];
  if (!Words) return null;
  const words = (
    <>
      {lead}
      <Words wait={wait} run={run} />
    </>
  );
  if (ORDINARY.has(wait.cause)) {
    return (
      <p
        role="group"
        aria-label="Why it waits"
        className="text-sm leading-5 text-secondary [overflow-wrap:anywhere]"
      >
        {words}
      </p>
    );
  }
  return (
    <Callout
      role="group"
      aria-label="Why it waits"
      className="flex items-start gap-2.5 text-sm leading-5"
    >
      <WarningIcon size={14} className="mt-[3px] shrink-0 text-status-warning" />
      <p className="min-w-0 [overflow-wrap:anywhere]">{words}</p>
    </Callout>
  );
}
