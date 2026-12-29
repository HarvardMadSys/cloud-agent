import Link from 'next/link';
import type { ReactNode } from 'react';

import { Callout } from '@/components/ui/Callout';

import { WARNING_TEXT } from '../../console';
import { DialogChoice, NameDialog } from './NameDialog';
import type { Refusal } from './removal';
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
  const now = first.some((stop) => stop.now && !stop.silent);
  const quiet = first.length > 0 && first.every((stop) => stop.silent);
  const turns = removal.hosts.reduce((total, host) => total + host.slots_used, 0);
  let confirm = 'Remove';
  if (now) confirm = 'Remove now';
  else if (quiet || refusal?.agree) confirm = 'Remove anyway';

  return (
    <NameDialog
      title={`Remove ${node ? 'node ' : ''}${name}${now ? ' now' : ''}?`}
      name={name}
      confirm={confirm}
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
      <Says steps={steps} removal={removal} node={node} now={now} />
      <ServerFacts
        hosts={removal.hosts.map((host) => host.host)}
        sandboxes={onIt(sandboxes, first.some((stop) => !stop.now) ? 'moved first' : '')}
        turns={onIt(turns, turnsEnd(first))}
        expiresAt={node ? undefined : (allocation?.expires_at ?? null)}
      />
      {gone && (
        <div>
          <DialogChoice checked={gone.agreed} busy={busy} onChange={gone.agree}>
            {gone.label}
          </DialogChoice>
          <p className="mt-1">{gone.cost}</p>
        </div>
      )}
    </NameDialog>
  );
}

function turnsEnd(stops: Steps['first']): string {
  if (stops.length === 0) return '';
  if (stops.every((stop) => stop.now)) return 'ended now';
  return stops.some((stop) => stop.now) ? '' : 'waited for';
}

/** What follows from a yes, by what the server does now. */
function Says({
  steps: { first },
  removal: { records, source },
  node,
  now,
}: {
  steps: Steps;
  removal: Removal;
  node: boolean;
  now: boolean;
}) {
  const cloud = Boolean(records?.allocation && records.allocation.provider_id !== 'existing_ssh');
  const quiet = first.filter((stop) => stop.silent);
  const who =
    quiet.length === first.length ? 'It does' : `${quiet.map((stop) => stop.host).join(', ')} does`;
  let stays = 'The machine and its files stay as they are.';
  if (node) stays = 'The server and its other nodes stay.';
  else if (cloud)
    stays = `The machine and its lease stay at ${source}. Release it to give them back.`;
  if (first.length === 0) return <OffTheList ended={records?.allocation?.state} stays={stays} />;
  return (
    <>
      {quiet.length > 0 && (
        <p className={WARNING_TEXT}>
          {who} not answer, so its sandboxes cannot be archived first. Those without a checkpoint
          wait until it returns.
        </p>
      )}
      {now && (
        <p>
          It is being removed, and waits for what it still runs. Removed now, its turns end: their
          work is started once more, or a chat whose turn may already have run is marked lost.
          Environment tests and prebuilds fail. Sandboxes not yet moved stay on it.
        </p>
      )}
      <p>{stays}</p>
    </>
  );
}

function OffTheList({ ended, stays }: { ended?: string; stays: string }) {
  return (
    <>
      <p>
        No agent of it is at work. It goes off the list with its settings and history, and these
        cannot be recovered. Conversations, run history and shared credentials stay.
      </p>
      {ended !== 'terminated' && ended !== 'absent' && <p>{stays}</p>}
    </>
  );
}

const LEAD = 'ui-button ui-button-secondary ui-button-held';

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
      <Link className={LEAD} href={`/admin/sandboxes?${query}`}>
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
  return (
    <button type="button" className={LEAD} onClick={choice.act}>
      {choice.label}
    </button>
  );
}
