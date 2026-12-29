import Link from 'next/link';
import type { ReactNode } from 'react';

import type { AdminRun, AdminTurnWait } from '@/lib/api/adminRuns';
import { Callout } from '@/components/ui/Callout';
import { WarningIcon } from '@/components/ui/icons';

import { AccountName } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { agentName } from '../agents/agentNames';
import { DETAIL_LINK as LINK } from '../console';
import { settingHref } from '../overview/security';
import { SERVERS_HREF, ServerName } from '../serverName';
import { dateTime } from '../shared';

type Cause = AdminTurnWait['cause'];

/** What a cause is said of. */
interface Waiting {
  wait: AdminTurnWait;
  run: Pick<AdminRun, 'user_id' | 'runtime'>;
}

function Server({ wait: { host, physical_host: name } }: Waiting) {
  if (!host) return <>A server</>;
  return <ServerName host={host} reported={name} link className={LINK} />;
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

/** Of the one server that can run the turn, or, without one, of all that could. */
function serverCause(one: string, all: ReactNode) {
  return function OfServer(of: Waiting) {
    if (!of.wait.host) return all;
    return (
      <>
        Only <Server {...of} /> can run this turn, and {one}.
      </>
    );
  };
}

function every(rest: string): ReactNode {
  return (
    <>
      <Servers>Every server</Servers> that could run this turn {rest}.
    </>
  );
}

const none = (
  <>
    <Servers>No server</Servers> that can run this turn is online.
  </>
);

function Full(of: Waiting) {
  const { slots_used: used, slots } = of.wait;
  const places = `${used} of ${slots} places taken`;
  return serverCause(`it is full, with ${places}`, every(`is full, with ${places}`))(of);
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

/** Why a server gave the turn back; any other reason is shown by its code. */
const GIVEN_BACK: Record<string, string> = {
  credential_unavailable: 'a credential it needs was not available',
  sandbox_disk_full: 'it has no disk space to save the task’s files',
  sandbox_manager_unavailable: 'its sandbox service did not answer',
  sandbox_restore_failed: 'it could not restore the sandbox',
};

function givenBackFor(reason: string): string {
  const words = GIVEN_BACK[reason];
  return words ? `: ${words}` : ` (${reason})`;
}

function HandedBack(of: Waiting) {
  const { reason, retry_at: until } = of.wait;
  return (
    <>
      <Server {...of} /> gave this turn back before it began{reason ? givenBackFor(reason) : ''}.{' '}
      {until ? `It is offered again at ${dateTime(until)}.` : 'It is offered to the servers again.'}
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
  server_removed: serverCause('it was removed. The turn starts if the server is added back', none),
  server_offline: serverCause('it is offline', none),
  server_outdated: serverCause(
    'it has to be updated first',
    <>
      <Servers>No server</Servers> that is online runs the current version, which a new sandbox
      needs.
    </>,
  ),
  server_held: serverCause(
    'its lease or an operation on it keeps new turns away',
    every('is kept from new turns by its lease or by an operation on it'),
  ),
  server_draining: serverCause(
    'it takes no new turns while it is paused, updated or removed',
    every('is paused, being updated or being removed'),
  ),
  server_not_ready: serverCause('it is not ready yet', every('is not ready yet')),
  server_short_of_room: serverCause(
    'it is short of storage or memory',
    every('is short of storage or memory'),
  ),
  server_full: Full,
  sandbox_busy: (of) => (
    <>
      Its <Sandbox {...of} /> is being stopped, deleted or copied.
    </>
  ),
  archives_off: (of) => (
    <>
      Its <Sandbox {...of} /> is only in its S3 checkpoint, and{' '}
      <Link href="/admin/settings?tab=sandbox" className={LINK}>
        Sandbox archives
      </Link>{' '}
      is off.
    </>
  ),
  restore_failed: (of) => (
    <>
      The last restore of its <Sandbox {...of} /> failed. The next one waits a while.
    </>
  ),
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
      <p role="group" aria-label="Why it waits" className="text-sm leading-5 text-secondary">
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
      <p className="min-w-0">{words}</p>
    </Callout>
  );
}
