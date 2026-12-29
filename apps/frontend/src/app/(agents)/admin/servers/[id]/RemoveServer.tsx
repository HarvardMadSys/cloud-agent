import Link from 'next/link';
import type { ReactNode } from 'react';

import { Button, buttonClass } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';

import type { AgentRunnerHost } from '@/lib/api/admin';

import { WARNING_TEXT } from '../../console';
import { formatAge } from '../../shared';
import { DialogChoice, NameDialog } from './NameDialog';
import { COVERED, goneStatement, missed, type Refusal, type Statement } from './removal';
import { onIt, ServerFacts } from './ServerFacts';
import { useRemoval, type Removal } from './useRemoval';

type Steps = ReturnType<typeof useRemoval>;

/** Asks before a server, or one node of it, is taken out of use or off the list. */
export function RemoveServer({
  name,
  node = false,
  sandboxes,
  onRelease,
  onHistory,
  onClose,
  ...removal
}: Removal & {
  name: string;
  /** `name` is a node of the server, which keeps its others. */
  node?: boolean;
  /** How many are on it; null where that was not read. */
  sandboxes: number | null;
  /** Where the server can be released. */
  onRelease?: () => void;
  onHistory: () => void;
  onClose: () => void;
}) {
  const steps = useRemoval(removal);
  const { busy, reading, first, gone } = steps;
  const allocation = removal.records?.allocation ?? null;
  const statement = gone && goneStatement(allocation, removal.source, sandboxes);
  const now = cutsShort(first);
  const movesFirst = removal.hosts.some(
    (host) => !missed(host) && first.some((stop) => stop.host === host.host && stop.how === 'wait'),
  );
  const turns = removal.hosts.reduce((total, host) => total + host.slots_used, 0);

  return (
    <NameDialog
      title={`Remove ${node ? 'node ' : ''}${name}${now ? ' now' : ''}?`}
      name={name}
      confirm={confirmation(steps)}
      busy={busy}
      blocked={steps.blocked}
      held={reading}
      times={steps.changed.times}
      onConfirm={steps.remove}
      onClose={onClose}
      after={
        <Answers steps={steps} removal={removal} onRelease={onRelease} onHistory={onHistory} />
      }
    >
      <Says
        steps={steps}
        removal={removal}
        node={node}
        now={now}
        sandboxes={sandboxes}
        statement={statement}
      />
      <ServerFacts
        hosts={removal.hosts.map((host) => host.host)}
        sandboxes={onIt(sandboxes, movesFirst ? 'moved first' : '', reading)}
        turns={onIt(turns, turnsEnd(first))}
        expiresAt={node ? undefined : (allocation?.expires_at ?? null)}
      />
      {gone && statement && (
        <DialogChoice checked={gone.agreed} busy={busy} onChange={gone.agree}>
          {statement.label}
        </DialogChoice>
      )}
    </NameDialog>
  );
}

/** Under the name: what changed, why the last try was refused, and the way on. */
function Answers({
  steps,
  removal: { hosts, records, source },
  onRelease,
  onHistory,
}: {
  steps: Steps;
  removal: Removal;
  onRelease?: () => void;
  onHistory: () => void;
}) {
  const { busy, changed, refusal, release, agreed, setAgreed } = steps;
  return (
    <>
      {changed.words && (
        <Callout role="alert" className="text-sm leading-6">
          {changed.words} Check what happens now, and type its name again.
        </Callout>
      )}
      {release && !refusal && (
        <Callout className="space-y-2 text-sm leading-6">
          <p>
            {records?.allocation?.provider_id === 'existing_ssh'
              ? 'Release it first.'
              : `Its machine is still at ${source}, and is billed until you release it.`}
          </p>
          <Lead lead="release" host={null} {...{ onRelease, onHistory }} />
        </Callout>
      )}
      {refusal && (
        <Callout role="alert" className="space-y-2 text-sm leading-6">
          <p>{refusal.words}</p>
          <Lead
            lead={refusal.lead}
            host={hosts.length === 1 ? hosts[0].host : null}
            onRelease={onRelease}
            onHistory={onHistory}
            onElsewhere={steps.startElsewhere}
          />
          {refusal.agree && (
            <DialogChoice checked={agreed} busy={busy} onChange={setAgreed}>
              {refusal.agree.label}
            </DialogChoice>
          )}
        </Callout>
      )}
    </>
  );
}

/** Whether it ends work that is still going on. */
function cutsShort(stops: Steps['first']): boolean {
  return stops.some((stop) => stop.how === 'now');
}

function confirmation({ first, refusal }: Steps): string {
  if (cutsShort(first)) return 'Remove now';
  const quiet = first.length > 0 && first.every((stop) => stop.quiet);
  return quiet || refusal?.agree ? 'Remove anyway' : 'Remove';
}

function turnsEnd(stops: Steps['first']): string {
  if (stops.length === 0) return '';
  if (stops.every((stop) => stop.how !== 'wait')) return 'ended now';
  return stops.some((stop) => stop.how !== 'wait') ? '' : 'waited for';
}

/** What follows from a yes, by what the server does now and what is stated of its machine. */
function Says({
  steps: { first, gone },
  removal: { hosts, records, source },
  node,
  now,
  sandboxes,
  statement,
}: {
  steps: Steps;
  removal: Removal;
  node: boolean;
  now: boolean;
  sandboxes: number | null;
  statement: Statement | null;
}) {
  const allocation = records?.allocation;
  const ended = allocation?.state === 'terminated' || allocation?.state === 'absent';
  let stays = 'The machine and its files stay as they are.';
  if (node) stays = 'The server and its other nodes stay.';
  else if (allocation && allocation.provider_id !== 'existing_ssh')
    stays = `The machine and its lease stay at ${source}. Release it to give them back.`;
  const asItIs = (
    <>
      <Silent first={first} hosts={hosts} sandboxes={sandboxes} />
      {!ended && !statement?.known && (
        <p>
          {stays}
          {first.length > 0 &&
            ' Once removed it cannot come back by itself: to use it again, set it up again.'}
        </p>
      )}
    </>
  );
  return (
    <>
      {first.length === 0 && (
        <p>
          No agent of it is at work. It goes off the list with its settings and history, and these
          cannot be recovered. Conversations, run history and shared credentials stay.
        </p>
      )}
      {now && (
        <p>
          It is being removed, and waits for what it still runs. Removed now, its turns end: their
          work is started once more, or a chat whose turn may already have run is marked lost.
          Environment tests and prebuilds fail. Sandboxes not yet moved stay on it.
        </p>
      )}
      {statement?.known && <p>{statement.follows}</p>}
      {statement && gone && !statement.known ? (
        // Both take the room of the longer one, so that ticking the box moves nothing.
        <div className="grid" aria-live="polite">
          <OneOfTwo shown={!gone.agreed}>{asItIs}</OneOfTwo>
          <OneOfTwo shown={gone.agreed}>
            <p className={WARNING_TEXT}>{statement.follows}</p>
          </OneOfTwo>
        </div>
      ) : (
        asItIs
      )}
    </>
  );
}

function Silent({
  first,
  hosts,
  sandboxes,
}: {
  first: Steps['first'];
  hosts: AgentRunnerHost[];
  sandboxes: number | null;
}) {
  const quiet = first.filter((stop) => stop.quiet);
  const late = hosts.filter(
    (host) => missed(host) && first.some((stop) => stop.host === host.host),
  );
  const alone = first.length === 1;
  return (
    <>
      {late.map((host) => (
        <p key={host.host} className={WARNING_TEXT}>
          {alone ? 'It' : host.host}{' '}
          {host.last_heartbeat_at === null ? 'registered' : 'last reported'}{' '}
          {formatAge(host.seconds_since_seen)}, and may be back in a moment. Its turns are waited
          for. After 10 minutes without a report it can be removed without waiting.
        </p>
      ))}
      {quiet.length > 0 && (
        <p className={WARNING_TEXT}>
          {quiet.length === first.length
            ? 'It does'
            : `${quiet.map((stop) => stop.host).join(', ')} does`}{' '}
          not answer.{sandboxes !== 0 && ` ${COVERED} The others wait until it is set up again.`}
        </p>
      )}
    </>
  );
}

function OneOfTwo({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <div aria-hidden={!shown} className={`space-y-4 [grid-area:1/1] ${shown ? '' : 'invisible'}`}>
      {children}
    </div>
  );
}

/** The way to what holds the removal. */
function Lead({
  lead,
  host,
  onRelease,
  onHistory,
  onElsewhere,
}: {
  lead: Refusal['lead'];
  host: string | null;
  onRelease?: () => void;
  onHistory: () => void;
  onElsewhere?: () => void;
}): ReactNode {
  if (lead === 'sandboxes') {
    const query = new URLSearchParams({ state: 'all', ...(host && { host }) });
    return (
      <Link className={buttonClass('secondary')} href={`/admin/sandboxes?${query}`}>
        Open sandboxes
      </Link>
    );
  }
  const button = {
    release: onRelease && { label: 'Release server', act: onRelease },
    history: { label: 'Open history', act: onHistory },
    automatic: onElsewhere && {
      label: 'Start new sandboxes on any server',
      act: onElsewhere,
    },
  };
  const choice = lead && button[lead];
  if (!choice) return null;
  return <Button onClick={choice.act}>{choice.label}</Button>;
}
