'use client';

import { useState } from 'react';

import { Button } from '@/components/ui/Button';
import { Disclosure } from '@/components/ui/Disclosure';
import { confirmComputeOperationAbsent, type ComputeOperation } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { Notice } from '../console';
import { CHECK_ROW } from './compute-ui';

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
    <Disclosure summary="Nothing was created" className="mt-1.5 text-[13px] leading-5">
      <form
        className="space-y-3 pb-2 pt-1"
        onSubmit={(event) => {
          event.preventDefault();
          if (!checked) return;
          void run(async () =>
            onConfirmed((await confirmComputeOperationAbsent(operation.id)).operation),
          );
        }}
      >
        <p className="text-secondary">
          Closes the request. It is never tried again, and the server can then be removed.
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
        <Button type="submit" disabled={!checked} busy={busy !== false}>
          Close the request
        </Button>
      </form>
    </Disclosure>
  );
}
