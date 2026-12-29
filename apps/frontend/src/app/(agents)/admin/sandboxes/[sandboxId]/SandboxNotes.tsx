'use client';

import type { ReactNode } from 'react';

import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { WarningIcon } from '@/components/ui/icons';
import type { AdminSandboxHistory } from '@/lib/api/adminSandboxes';
import { useLiveClock } from '@/lib/liveClock';

import { Notice } from '../../console';
import { countOf } from '../../shared';
import { serverNow, silentFor } from '../liveReadings';
import type { SandboxObservation } from '../present';
import type { SandboxAsk } from '../SandboxActionDialog';
import { isRecoverable } from '../sandboxActions';

const UNITS: [name: string, seconds: number][] = [
  ['day', 86_400],
  ['hour', 3_600],
  ['minute', 60],
];

/** `42 minutes`, `3 hours`: an age in words, for a sentence. */
function age(seconds: number): string {
  const [unit, length] = UNITS.find(([, size]) => seconds >= size) ?? UNITS[2];
  return countOf(Math.max(1, Math.floor(seconds / length)), unit, `${unit}s`);
}

/** A line that has to be seen first, with what can be done about it. */
function Warning({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <Callout role="status" className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
      <span className="flex min-w-0 flex-[1_1_18rem] items-baseline gap-2.5">
        <WarningIcon size={14} className="shrink-0 self-center text-status-warning" />
        <span className="min-w-0">{children}</span>
      </span>
      {action}
    </Callout>
  );
}

function SilentServerNote({
  observation,
  name,
  checkpoint,
}: {
  observation: SandboxObservation;
  /** The server's. */
  name: string;
  checkpoint: AdminSandboxHistory['latest_checkpoint'];
}) {
  const line = useLiveClock((nowMs) => {
    const silent = silentFor(observation, nowMs);
    if (silent === null) return null;
    const since = Number.isFinite(silent)
      ? `${name} has not answered for ${age(silent / 1000)}.`
      : `${name} has never answered.`;
    const saved = Date.parse(checkpoint?.captured_at ?? '');
    const kept = Number.isFinite(saved)
      ? `The last checkpoint is ${age((serverNow(observation, nowMs) - saved) / 1000)} old.`
      : 'There is no checkpoint.';
    return `${since} ${kept}`;
  });
  return line ? <Warning>{line}</Warning> : null;
}

/** The states in which a sandbox has nothing on its server that only that one can bring back. */
const NO_SERVER_NEEDED: ReadonlySet<string> = new Set(['cold', 'lost']);

/** What the sandbox's state means where the word alone does not say what comes next. */
export function SandboxNotes({
  observation,
  server,
  checkpoint,
  onAsk,
}: {
  observation: SandboxObservation;
  server: string;
  checkpoint: AdminSandboxHistory['latest_checkpoint'];
  onAsk: (ask: SandboxAsk) => void;
}) {
  const { sandbox } = observation;
  const { state, restore_failures: failures } = sandbox;
  if (sandbox.deletion_state === 'deleted') return null;
  return (
    <>
      {NO_SERVER_NEEDED.has(state) ? null : (
        <SilentServerNote observation={observation} name={server} checkpoint={checkpoint} />
      )}
      {state === 'stopping' ? (
        <Notice warning>
          {sandbox.stop_requested_at ? 'Stop requested.' : 'The container is stopping.'} Waiting for
          the server to confirm that it has stopped.
        </Notice>
      ) : null}
      {state === 'cold' && failures > 0 ? (
        <Notice warning>
          {failures === 1 ? '1 restore' : `${failures} restores`} from its checkpoint failed, the
          last on {server}, whose log says why. A waiting message is tried again when a server can
          take it, on other servers first.
        </Notice>
      ) : null}
      {state === 'cold' && failures === 0 ? (
        <Notice>
          No server holds it now. The next message to any of its tasks restores it from its latest
          checkpoint.
        </Notice>
      ) : null}
      {isRecoverable(sandbox) ? (
        <Warning
          action={
            <Button
              size="sm"
              onClick={() =>
                onAsk({
                  kind: 'recover',
                  targets: [{ id: sandbox.id, title: sandbox.title ?? null }],
                })
              }
            >
              Restore a checkpoint
            </Button>
          }
        >
          Servers reported its checkpoint as missing or damaged, so its tasks cannot continue. If
          the checkpoint is in the archive bucket again, restore the sandbox from it.
        </Warning>
      ) : null}
      {state === 'restoring' ? (
        <Notice warning>{server} is making this sandbox again from its checkpoint.</Notice>
      ) : null}
      {sandbox.archived_at ? <Notice>Removed from the list.</Notice> : null}
    </>
  );
}
