import Link from 'next/link';
import type { ReactNode } from 'react';

import { Button, buttonClass } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';

import { WARNING_TEXT } from '../../console';
import { DialogChoice, NameDialog } from './NameDialog';
import { COVERED, goneStatement, type Refusal, type Statement } from './removal';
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
  const { busy, first, gone, refusal, agreed, setAgreed } = steps;
  const allocation = removal.records?.allocation ?? null;
  const statement = gone && goneStatement(allocation, removal.source, sandboxes);
  const now = cutsShort(first);
  const turns = removal.hosts.reduce((total, host) => total + host.slots_used, 0);

  return (
    <NameDialog
      title={`Remove ${node ? 'node ' : ''}${name}${now ? ' now' : ''}?`}
      name={name}
      confirm={confirmation(steps)}
      busy={busy}
      blocked={steps.blocked}
      onConfirm={steps.remove}
      onClose={onClose}
      after={
        <>
          {refusal && (
            <Callout role="alert" className="space-y-2 text-sm leading-6">
              <p>{refusal.words}</p>
              <Lead
                lead={refusal.lead}
                host={removal.hosts.length === 1 ? removal.hosts[0].host : null}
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
        sandboxes={onIt(sandboxes, first.some((stop) => !stop.now) ? 'moved first' : '')}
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

/** Whether it ends work that is still going on. */
function cutsShort(stops: Steps['first']): boolean {
  return stops.some((stop) => stop.now && !stop.silent);
}

function confirmation({ first, refusal }: Steps): string {
  if (cutsShort(first)) return 'Remove now';
  const quiet = first.length > 0 && first.every((stop) => stop.silent);
  return quiet || refusal?.agree ? 'Remove anyway' : 'Remove';
}

function turnsEnd(stops: Steps['first']): string {
  if (stops.length === 0) return '';
  if (stops.every((stop) => stop.now)) return 'ended now';
  return stops.some((stop) => stop.now) ? '' : 'waited for';
}

/** What follows from a yes, by what the server does now and what is stated of its machine. */
function Says({
  steps: { first, gone },
  removal: { records, source },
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
      <Silent first={first} sandboxes={sandboxes} />
      {!ended && !statement?.known && <p>{stays}</p>}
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

function Silent({ first, sandboxes }: { first: Steps['first']; sandboxes: number | null }) {
  const quiet = first.filter((stop) => stop.silent);
  if (quiet.length === 0) return null;
  const who =
    quiet.length === first.length ? 'It does' : `${quiet.map((stop) => stop.host).join(', ')} does`;
  return (
    <p className={WARNING_TEXT}>
      {who} not answer.{sandboxes !== 0 && ` ${COVERED} The others wait until it returns.`}
    </p>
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
  onElsewhere: () => void;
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
    automatic: { label: 'Start new sandboxes on any server', act: onElsewhere },
  };
  const choice = lead && button[lead];
  if (!choice) return null;
  return <Button onClick={choice.act}>{choice.label}</Button>;
}
