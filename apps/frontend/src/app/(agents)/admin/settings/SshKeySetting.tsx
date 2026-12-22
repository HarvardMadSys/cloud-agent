'use client';

import { useEffect, useState } from 'react';

import { Select } from '@/components/ui/Select';
import { setComputeSshKey, type ComputeConnection } from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import { primaryClass } from '../hosts/compute-ui';
import SshKeyFacts from '../hosts/SshKeyFacts';
import SshKeyName from '../hosts/SshKeyName';
import { ReviewChangesDialog, type ReviewOutcome } from './ReviewChangesDialog';
import { useReview } from './ReviewedEditing';
import { FieldRow } from './settingRows';

/** The saved key's name while another is chosen, for the row to say what it was. */
function savedKeyIfChanged(
  draft: string,
  current: string | null,
  nameOf: (id: string | null) => string,
): string | null {
  return draft && draft !== (current ?? '') ? nameOf(current) : null;
}

/**
 * The one saved SSH key every machine signs in with: CloudLab, Chameleon and
 * auto-scaled servers, existing SSH servers and this node in Server setup. A
 * new cloud node is given its public half; an existing machine must hold it
 * already, so the key's public half is shown to install. Servers already added
 * keep the key they were added with.
 */
export default function SshKeySetting({
  current,
  keys,
  onSaved,
}: {
  /** The key named now, from the catalog. */
  current: string | null;
  /** The saved SSH keys. */
  keys: ComputeConnection[];
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState(current ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  // A key named elsewhere, as Server setup names one it adds, replaces the draft.
  useEffect(() => setDraft(current ?? ''), [current]);
  const named = keys.some((key) => key.id === draft);
  const chosen = keys.find((key) => key.id === draft);
  const review = useReview<string>();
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
          if (!draft || busy || draft === (current ?? '')) return;
          review.open(
            [
              {
                key: 'ssh_key',
                label: 'SSH key every server signs in with',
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
          was={savedKeyIfChanged(draft, current, nameOf)}
        >
          <Select
            id="compute-setting-ssh_connection_id"
            aria-label="SSH key every server signs in with"
            className="ui-input min-h-11 w-full"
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
              ...(draft && !named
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
          <p role="alert" className="text-sm text-status-error">
            {error}
          </p>
        )}
        {saved && (
          <p role="status" className="text-sm text-secondary">
            Every server now signs in with {chosen?.name ?? 'this key'}.
          </p>
        )}
        <div className="flex items-center justify-end">
          <button
            type="submit"
            className={`${primaryClass} min-h-11 px-5`}
            disabled={busy || !draft || draft === (current ?? '')}
          >
            Review change
          </button>
        </div>
      </form>
      {review.review && (
        <ReviewChangesDialog
          rows={review.review.rows}
          busy={busy || review.applying}
          refusal={review.refusal}
          description="New servers, and Server setup's machine, sign in with this key. Check the change before applying."
          onClose={review.close}
          onConfirm={() => void review.apply(save)}
          returnFocus={review.returnFocus}
        />
      )}
    </>
  );
}
