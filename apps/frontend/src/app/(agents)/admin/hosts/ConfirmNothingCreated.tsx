'use client';

import { useState } from 'react';

import { confirmComputeOperationAbsent, type ComputeOperation } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { SECTION_HEADING } from '@/components/ui/Section';

import { Notice } from '../console';
import { buttonClass, CHECK_ROW } from './compute-ui';

/**
 * Close an acquisition whose provider result is unknown or never arrived, once
 * an administrator found nothing for it in the provider's portal. Only that
 * portal can tell, so the statement is theirs; the provider is not contacted.
 */
export default function ConfirmNothingCreated({
  operation,
  onConfirmed,
}: {
  operation: ComputeOperation;
  onConfirmed: (operation: ComputeOperation) => void;
}) {
  const [checked, setChecked] = useState(false);
  const { busy, error, run } = useAction();

  return (
    <form
      className="mt-6 space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!checked) return;
        void run(async () =>
          onConfirmed((await confirmComputeOperationAbsent(operation.id)).operation),
        );
      }}
    >
      <h3 className={`border-b border-border pb-2 ${SECTION_HEADING}`}>Nothing was created?</h3>
      <p className="text-sm leading-6 text-secondary">
        Closes a request the provider portal shows no experiment for. It is never retried, and the
        server can then be removed.
      </p>
      <label className={CHECK_ROW}>
        <input
          type="checkbox"
          className="mt-1"
          checked={checked}
          disabled={busy}
          onChange={(event) => setChecked(event.target.checked)}
        />
        I checked the provider portal, and it has no experiment for this request.
      </label>
      <Notice error className="my-3">
        {error}
      </Notice>
      <button
        className={`${buttonClass} ui-button-held`}
        type="submit"
        disabled={!checked}
        aria-disabled={busy}
      >
        {busy ? 'Closing request…' : 'Nothing was created'}
      </button>
    </form>
  );
}
