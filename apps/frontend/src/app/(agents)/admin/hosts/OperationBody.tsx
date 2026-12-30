'use client';

import { useState } from 'react';

import { Button } from '@/components/ui/Button';
import { Disclosure } from '@/components/ui/Disclosure';
import { Fact, Facts } from '@/components/ui/Facts';
import { FormField } from '@/components/ui/FormField';
import { resolveComputeOperation, type ComputeOperation } from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';
import { useAction } from '@/lib/useAction';

import { Notice } from '../console';
import { ago, Time } from '../shared';
import { elapsedSince, inputClass, Reasons } from './compute-ui';
import ConfirmNothingCreated from './ConfirmNothingCreated';
import OperationActions from './OperationActions';
import { isInProgress, operationState, words } from './operationWords';

/** When it began, or what came of it and when. */
export function OperationTime({ operation }: { operation: ComputeOperation }) {
  const { state, created_at, updated_at } = operation;
  if (isInProgress(state))
    return (
      <Time value={created_at}>
        Started <LiveText read={() => elapsedSince(created_at)} /> ago
      </Time>
    );
  return (
    <Time value={updated_at || created_at} fallback="Not observed">
      {operationState(operation)} <LiveText read={() => ago(updated_at || created_at)} />
    </Time>
  );
}

/** Ended as it was asked to: there is nothing to explain. */
const isSettled = (state: ComputeOperation['state']) =>
  state === 'succeeded' || state === 'cancelled';

/** What an operation waits for or why it stopped, what can be done about it, and its details. */
export function OperationBody({
  operation,
  titleId,
  server,
  open = false,
  onOperation,
  onRefused,
}: {
  operation: ComputeOperation;
  /** The element that names it, for its buttons. */
  titleId: string;
  /** The name of its server, where that has a record. */
  server?: string;
  /** Its details start unfolded. */
  open?: boolean;
  onOperation: (operation: ComputeOperation) => void;
  /** Read the operation again. */
  onRefused: () => void;
}) {
  const { state, message, step, blocked_reasons: reasons, allowed_actions: allowed } = operation;
  return (
    <>
      {!isSettled(state) && (
        <div aria-live="polite" className="mt-1 text-[13px] leading-5 [overflow-wrap:anywhere]">
          <p>{message || words(step)}</p>
          <Reasons reasons={reasons.filter((reason) => reason.message !== message)} />
        </div>
      )}
      <OperationActions
        operation={operation}
        titleId={titleId}
        server={server}
        onOperation={onOperation}
        onRefused={onRefused}
      />
      {allowed.includes('resolve') && (
        <UseExperiment operation={operation} onOperation={onOperation} />
      )}
      {allowed.includes('confirm_absent') && (
        <ConfirmNothingCreated operation={operation} onConfirmed={onOperation} />
      )}
      <Disclosure
        summary="Details"
        open={open}
        className="mt-1.5 text-[13px] leading-5 text-secondary"
        bodyClassName="pt-2"
      >
        <OperationFacts operation={operation} />
      </Disclosure>
    </>
  );
}

function OperationFacts({ operation }: { operation: ComputeOperation }) {
  const { state, step, message, created_at, updated_at, request_id, result } = operation;
  const time = (value: unknown) => (typeof value === 'string' ? value : null);
  const [asked, seen] = [time(result?.target_expires_at), time(result?.actual_expires_at)];
  const checks = result?.checks;
  return (
    <Facts look="plain">
      <Fact label="Step">{words(step)}</Fact>
      {isSettled(state) && message && <Fact label="Message">{message}</Fact>}
      <Fact label="Started">
        <Time value={created_at} />
      </Fact>
      <Fact label="Last update">
        <Time value={updated_at} fallback="Not observed" />
      </Fact>
      {asked && (
        <Fact label="Requested expiry">
          <Time value={asked} />
        </Fact>
      )}
      {seen && (
        <Fact label="Observed expiry">
          <Time value={seen} />
        </Fact>
      )}
      {Object.entries(checks && typeof checks === 'object' ? checks : {}).map(([key, value]) => (
        <Fact key={key} label={words(key)}>
          {typeof value === 'string' ? value : value ? 'Passed' : 'Not ready'}
        </Fact>
      ))}
      <Fact label="Request">
        <span className="break-all">{request_id}</span>
      </Fact>
    </Facts>
  );
}

/** Goes on with an experiment that the provider made for a request whose answer was lost. */
function UseExperiment({
  operation,
  onOperation,
}: {
  operation: ComputeOperation;
  onOperation: (operation: ComputeOperation) => void;
}) {
  const [externalId, setExternalId] = useState('');
  const { busy, error, run } = useAction();
  return (
    <Disclosure summary="Use this experiment" className="mt-1.5 text-[13px] leading-5">
      <form
        className="space-y-3 pb-2 pt-1"
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () =>
            onOperation((await resolveComputeOperation(operation.id, externalId)).operation),
          );
        }}
      >
        <FormField
          label="Experiment UUID"
          hint="From the provider’s portal. No other machine is requested."
        >
          <input
            className={inputClass}
            required
            value={externalId}
            onChange={(event) => setExternalId(event.target.value)}
          />
        </FormField>
        <Button type="submit" busy={busy !== false}>
          Use this experiment
        </Button>
        <Notice error>{error}</Notice>
      </form>
    </Disclosure>
  );
}
