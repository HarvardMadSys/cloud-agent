'use client';

import { useEffect, useState } from 'react';

import { Select } from '@/components/ui/Select';
import { setComputeSshKey, type ComputeConnection } from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';

import { primaryClass } from '../hosts/compute-ui';
import SshKeyFacts from '../hosts/SshKeyFacts';
import SshKeyName from '../hosts/SshKeyName';
import type { ReviewOutcome } from './ReviewChangesDialog';
import { OpenReview, useReview } from './ReviewedEditing';
import { FieldRow } from './settingRows';

/**
 * The one saved SSH key new servers sign in with. A new cloud node is given its public half; an
 * existing machine must hold it already, so it is shown to install.
 */
export default function SshKeySetting({
  current,
  keys,
  onSaved,
}: {
  current: string | null;
  keys: ComputeConnection[];
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState(current ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  // A key named elsewhere, as Server setup names one it adds, replaces the draft.
  useEffect(() => setDraft(current ?? ''), [current]);
  const chosen = keys.find((key) => key.id === draft);
  const review = useReview<string>();
  const changed = draft !== '' && draft !== (current ?? '');
  const nameOf = (id: string | null) =>
    id ? (keys.find((key) => key.id === id)?.name ?? 'A key that is no longer saved') : 'None';

  async function save(id: string): Promise<ReviewOutcome> {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await setComputeSshKey(id);
      setSaved(true);
      onSaved();
      return { saved: true };
    } catch (reason) {
      const message = getErrorMessage(reason);
      setError(message);
      return { saved: false, refusal: message };
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (busy || !changed) return;
          review.open(
            [
              {
                key: 'ssh_key',
                label: 'SSH key new servers sign in with',
                current: nameOf(current),
                next: nameOf(draft),
                note: 'Servers already added keep the key they were added with.',
              },
            ],
            draft,
          );
        }}
      >
        <FieldRow
          label="SSH key"
          hint={
            keys.length
              ? 'Add or generate keys under Accounts & SSH keys below.'
              : 'Add or generate one under Accounts & SSH keys below, or let Server setup add one.'
          }
          was={changed ? nameOf(current) : null}
        >
          <Select
            id="compute-setting-ssh_connection_id"
            aria-label="SSH key new servers sign in with"
            className="ui-input w-full"
            value={draft}
            onValueChange={(next) => {
              setDraft(next);
              setSaved(false);
            }}
            options={[
              {
                value: '',
                label: keys.length ? 'Select a saved SSH key' : 'No SSH key is saved yet',
              },
              ...(draft && !chosen
                ? [{ value: draft, label: 'A key that is no longer saved' }]
                : []),
              ...keys.map((key) => ({ value: key.id, label: key.name })),
            ]}
          />
        </FieldRow>
        {chosen && (
          <div className="space-y-3">
            <SshKeyName sshKey={chosen} />
            <SshKeyFacts connection={chosen} />
          </div>
        )}
        {error && (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        )}
        {saved && (
          <p role="status" className="text-sm text-secondary">
            New servers now sign in with {chosen?.name ?? 'this key'}. Servers already added keep
            their key.
          </p>
        )}
        <div className="flex items-center justify-end">
          <button type="submit" className={`${primaryClass} px-5`} disabled={busy || !changed}>
            Review change
          </button>
        </div>
      </form>
      <OpenReview
        review={review}
        busy={busy}
        description="New servers, and Server setup’s machine, sign in with this key. Check the change before applying."
        save={save}
      />
    </>
  );
}
