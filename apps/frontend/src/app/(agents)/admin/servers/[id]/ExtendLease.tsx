import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { AmountField } from '@/components/ui/AmountField';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { Fact, Facts } from '@/components/ui/Facts';
import { FormField } from '@/components/ui/FormField';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';

import { AuditActor } from '../../audit/AuditActor';
import { operationTone } from '../../hosts/compute-ui';
import { operationState } from '../../hosts/operationWords';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { ago, Time } from '../../shared';
import { localMinute, needsReason, reasonOf, type Extension, type LostRequest } from './extension';
import { noEnd } from './LeaseFacts';
import { useExtension, type News } from './useExtension';

const HELD =
  'Nothing was sent, because the end of the lease has changed. Check the new end, then ask again.';

const CAME_TO: Partial<Record<ComputeOperation['state'], string>> = {
  failed: 'The request failed.',
  blocked: 'The request was stopped.',
  cancelled: 'The request was cancelled.',
};

function cameTo(operation: ComputeOperation): string {
  const words = CAME_TO[operation.state] ?? 'It is not known what came of the request.';
  return `${words} ${reasonOf(operation)} Asking again makes a new request.`;
}

/** Asks the provider for a longer lease. Whether it agrees is read later, as `Last asked` says. */
export function ExtendLease({
  allocation,
  inventory: { operations, operationsRead, keepOperation },
  lost,
  onLost,
  onClose,
}: {
  allocation: ComputeAllocation;
  inventory: ServerInventory;
  lost: LostRequest | null;
  onLost: (request: LostRequest | null) => void;
  onClose: () => void;
}) {
  const extension = useExtension({
    allocation,
    operations,
    lost,
    onLost,
    onAsked: keepOperation,
    onClose,
  });
  const { lease, typed, edit, target, news, answer, sending } = extension;
  const wrong = extension.held ? HELD : (extension.error ?? (answer && cameTo(answer)));

  return (
    <DialogFrame
      size="md"
      lang="en"
      title={`Extend the lease of ${allocation.name}`}
      closeLabel="Close"
      initialFocus="input"
      busy={sending}
      onClose={extension.close}
      onSubmit={(event) => {
        event.preventDefault();
        extension.submit();
      }}
      footer={
        <>
          <Button onClick={extension.close} held={sending}>
            Cancel
          </Button>
          <Button type="submit" look="primary" disabled={!extension.ready} busy={sending}>
            Request extension
          </Button>
        </>
      }
    >
      <PresentLease
        allocation={lease}
        recent={extension.recent}
        explained={answer !== null}
        unread={operationsRead === 'failed'}
      />
      <EndMoved news={news} end={lease.expires_at} counts={typed.until === null} />
      {lost && !news && !wrong && !extension.arrived && (
        <p className="mb-4 text-sm leading-6">
          No answer came to the last request, for a lease until <Time value={lost.target} />.
          {extension.repeats && ' Asking again repeats it.'}
        </p>
      )}
      <fieldset disabled={sending} className="m-0 min-w-0 space-y-4 border-0 p-0">
        <NewEnd
          allocation={lease}
          typed={typed}
          target={target}
          refusal={extension.refusal}
          onEdit={edit}
        />
        <FormField
          label="Reason"
          mark={
            // Another provider is asked for the new end alone.
            allocation.provider_id === 'cloudlab' && (
              <span className="ml-1.5 text-xs text-secondary">shown to the provider</span>
            )
          }
        >
          <textarea
            className="ui-input w-full"
            rows={3}
            maxLength={2000}
            value={typed.reason}
            onChange={(event) => edit({ reason: event.target.value })}
          />
        </FormField>
      </fieldset>
      {wrong ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {wrong}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}

/** By how much, or until when. */
function NewEnd({
  allocation: { expires_at: end },
  typed: { hours, until, now },
  target,
  refusal,
  onEdit,
}: {
  allocation: ComputeAllocation;
  typed: Extension;
  target: string | null;
  refusal: string | null;
  onEdit: (change: Partial<Extension>) => void;
}) {
  const shown = target ? localMinute(target) : '';
  return (
    <FormField
      label={until === null ? 'By' : 'Until'}
      error={refusal}
      hint={
        target && (
          <>
            New end <Time value={target} />
          </>
        )
      }
    >
      {(control) => (
        <div className="flex">
          <AmountField
            {...control}
            label="the extension"
            unit="hours"
            minimum={1}
            emptyIn="days"
            value={hours}
            onChange={(next) => onEdit({ hours: next, until: null })}
            other={{
              name: 'until a date',
              chosen: until !== null,
              onChoose: (chosen) => onEdit({ until: chosen ? shown : null }),
              field: (
                <input
                  {...control}
                  type="datetime-local"
                  className="ui-input min-w-0 max-[899px]:w-full"
                  min={localMinute(Math.max(Date.parse(end ?? '') || 0, now))}
                  value={until ?? ''}
                  onChange={(event) => onEdit({ until: event.target.value })}
                />
              ),
            }}
          />
        </div>
      )}
    </FormField>
  );
}

function EndMoved({ news, end, counts }: { news: News; end: string | null; counts: boolean }) {
  return (
    <div role="status" className="text-sm leading-6 text-status-warning [&:not(:empty)]:mb-4">
      {news === 'moved' && (
        <>
          The end of the lease moved to <Time value={end} />, and the answer to the last request did
          not come.
        </>
      )}
      {news === 'lasts' && (
        <>
          The lease already lasts until <Time value={end} />.
        </>
      )}
      {news === 'changed' &&
        `The end of the lease changed while this was open${counts ? ', and the new end counts from it' : ''}.`}
    </div>
  );
}

function PresentLease({
  allocation,
  recent,
  explained,
  unread,
}: {
  allocation: ComputeAllocation;
  recent: ComputeOperation | null;
  /** The reason why a request came to nothing stands elsewhere in the dialog. */
  explained: boolean;
  /** The requests could not be read. */
  unread: boolean;
}) {
  const { expires_at: end, extendable_from: from } = allocation;
  return (
    <Facts label="Present lease" look="plain" className="mb-4">
      <Fact label="Ends" tone={end ? 'default' : 'muted'}>
        {end ? <Time value={end} /> : noEnd(allocation)}
      </Fact>
      {from && Date.parse(from) > Date.now() && (
        <Fact label="Can be extended">
          From <Time value={from} />. A request made now waits until then.
        </Fact>
      )}
      {unread && <Fact label="Last asked">Could not be read</Fact>}
      {!unread && recent && (
        <Fact label="Last asked">
          <Recent operation={recent} />
          {needsReason(recent) && !explained && <p className="mt-1">{reasonOf(recent)}</p>}
        </Fact>
      )}
    </Facts>
  );
}

function Recent({ operation }: { operation: ComputeOperation }) {
  const account = useSignedInAccount();
  // A control plane from before this page sends no `extension`.
  const { extension, created_at: asked } = operation;
  const by = extension?.asked_by;
  return (
    <>
      <Time value={asked}>
        <LiveText read={() => ago(asked)} />
      </Time>
      {by && (
        <>
          {' by '}
          <AuditActor
            actor={{ ...by, actor_label: null, actor_deleted: false, actor_erased: false }}
            currentUserId={account}
          />
        </>
      )}
      {extension && !by && ', automatically'}
      {extension && (
        <>
          {', until '}
          <Time value={extension.target_expires_at} />
        </>
      )}{' '}
      <StatusText tone={operationTone(operation.state)} className="ml-1">
        {operationState(operation)}
      </StatusText>
    </>
  );
}
