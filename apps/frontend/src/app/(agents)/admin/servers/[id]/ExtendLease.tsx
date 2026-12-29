import { useState } from 'react';
import toast from 'react-hot-toast';

import { AmountField } from '@/components/ui/AmountField';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { amountInWords } from '@/lib/amounts';
import {
  extendComputeAllocation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { useComputeIntent } from '../../hosts/useComputeIntent';
import { Time } from '../../shared';

const HOUR_MS = 3_600_000;
const WEEK_HOURS = 7 * 24;
/** The server reads a year of four digits. */
const LATEST_MS = Date.UTC(9999, 11, 31);

/** What the extension counts from: the end of the lease, or now where that is past or not known. */
const startOf = ({ expires_at }: ComputeAllocation) =>
  Math.max(Date.parse(expires_at ?? '') || 0, Date.now());

function refusalOf(hours: number, end: number): string | null {
  if (!(hours > 0)) return 'Enter a number above 0';
  return end < LATEST_MS ? null : 'This is too far ahead';
}

/** Asks the provider for a longer lease. Whether it agrees is read later, as `Last asked` says. */
export function ExtendLease({
  allocation,
  onAsked,
  onClose,
}: {
  allocation: ComputeAllocation;
  onAsked: (operation: ComputeOperation) => void;
  onClose: () => void;
}) {
  const [hours, setHours] = useState<number | null>(WEEK_HOURS);
  const [reason, setReason] = useState(allocation.policy.reason);
  // Kept until the next edit: after a lost answer, asking again must not add to an end that the
  // first request has already moved.
  const [from, setFrom] = useState(() => startOf(allocation));
  const { busy, error, run, clear } = useAction();
  const { intend, forgetIntent } = useComputeIntent(onAsked);
  const sending = busy !== false;
  const end = hours === null ? Number.NaN : from + hours * HOUR_MS;
  const refusal = hours === null ? null : refusalOf(hours, end);
  const ready = hours !== null && refusal === null && reason.trim() !== '';

  const edited = () => {
    forgetIntent('extend');
    setFrom(startOf(allocation));
    clear();
  };

  return (
    <DialogFrame
      size="md"
      lang="en"
      title={`Extend the lease of ${allocation.name}`}
      closeLabel="Close"
      initialFocus="input"
      busy={sending}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        if (!ready) return;
        void run(async () => {
          await intend('extend', (requestId) =>
            extendComputeAllocation(allocation.id, {
              request_id: requestId,
              target_expires_at: new Date(end).toISOString(),
              reason: reason.trim(),
            }),
          );
          toast.success(`Asked for ${amountInWords(hours, 'hours').replace(' ', ' more ')}`);
          onClose();
        });
      }}
      footer={
        <>
          <Button onClick={onClose} held={sending}>
            Cancel
          </Button>
          <Button type="submit" look="primary" disabled={!ready} busy={sending}>
            Ask for it
          </Button>
        </>
      }
    >
      <fieldset disabled={sending} className="m-0 min-w-0 space-y-4 border-0 p-0">
        <FormField
          label="By"
          error={refusal}
          hint={
            hours !== null &&
            refusal === null && (
              <>
                New end <Time value={new Date(end).toISOString()} />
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
                value={hours}
                onChange={(next) => {
                  setHours(next);
                  edited();
                }}
              />
            </div>
          )}
        </FormField>
        <FormField
          label="Reason"
          mark={<span className="ml-1.5 text-xs text-secondary">shown to the provider</span>}
        >
          <textarea
            className="ui-input w-full"
            rows={3}
            maxLength={2000}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
              edited();
            }}
          />
        </FormField>
      </fieldset>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
