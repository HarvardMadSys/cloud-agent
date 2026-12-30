'use client';

import { useState } from 'react';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import {
  generateComputeSshKey,
  type ComputeConnection,
  type ComputeProvider,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import {
  CredentialFields,
  initialCredential,
  saveCredential,
  savedCredential,
  saveNewCredential,
} from '../../hosts/ComputeCredentials';

/** Adds an account or an SSH key, or edits one. What is saved is checked by the page after it. */
export function ConnectionDialog({
  providers,
  adding,
  connection,
  description,
  keepsConfiguration = false,
  onSaved,
  onClose,
}: {
  /** The kinds that can be added, or the one that is edited. */
  providers: ComputeProvider[];
  /** The kind that is chosen first. */
  adding?: string | null;
  connection?: ComputeConnection;
  description?: string;
  /** Only its name and secret are edited, as for a key that needs no host keys. */
  keepsConfiguration?: boolean;
  onSaved: (connection: ComputeConnection) => void;
  onClose: () => void;
}) {
  const [providerId, setProviderId] = useState(adding ?? providers[0].id);
  const chosen = providers.find(({ id }) => id === providerId) ?? providers[0];
  const provider = keepsConfiguration ? { ...chosen, connection_fields: [] } : chosen;
  const saving = { configuration: !keepsConfiguration };
  const [draft, setDraft] = useState(() =>
    connection ? savedCredential(connection) : initialCredential(provider),
  );
  // The revision belongs to what was typed, also when the list reads a newer one meanwhile.
  const [revision] = useState(connection?.revision ?? 0);
  const { busy, error, run, clear } = useAction();
  const ssh = provider.id === 'existing_ssh';
  const suggested = ssh ? 'SSH key' : `${provider.label} account`;
  const adds = ssh ? 'Add an SSH key' : 'Add a cloud account';
  const sending = busy !== false;

  return (
    <DialogFrame
      size={ssh ? 'xl' : 'md'}
      lang="en"
      title={connection ? `Edit ${connection.name}` : adds}
      description={description}
      closeLabel="Close"
      initialFocus="input, textarea"
      busy={sending}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        void run(async () =>
          onSaved(
            connection
              ? await saveCredential(provider, connection.id, revision, draft, saving)
              : await saveNewCredential(provider, draft, suggested),
          ),
        );
      }}
      footer={
        <>
          <Button onClick={onClose} held={sending}>
            Cancel
          </Button>
          <Button type="submit" look="primary" busy={sending}>
            {connection ? (keepsConfiguration ? 'Save' : 'Save and check') : 'Add and check'}
          </Button>
        </>
      }
    >
      <fieldset disabled={sending} className="m-0 min-w-0 space-y-4 border-0 p-0">
        {!connection && providers.length > 1 ? (
          <SegmentedControl
            kind="radio"
            name="account-provider"
            label="Provider"
            items={providers.map(({ id, label }) => ({ value: id, label }))}
            value={provider.id}
            onChange={(id) => {
              setProviderId(id);
              clear();
              // What was typed for one provider is not sent to another.
              setDraft(initialCredential(providers.find((item) => item.id === id)));
            }}
          />
        ) : null}
        <CredentialFields
          provider={provider}
          value={draft}
          onChange={setDraft}
          editing={connection !== undefined}
          needed={connection?.status === 'needs_token'}
          suggestedName={suggested}
          layout="stacked"
        />
      </fieldset>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}

/** Makes a key pair in the control plane, so that no private key is pasted. */
export function CreateKeyDialog({
  names,
  onSaved,
  onClose,
}: {
  /** The names that keys have already. */
  names: string[];
  onSaved: (connection: ComputeConnection) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(() => {
    let number = 1;
    const next = () => (number === 1 ? 'servers' : `servers ${number}`);
    while (names.includes(next())) number += 1;
    return next();
  });
  const { busy, error, run } = useAction();
  const sending = busy !== false;
  return (
    <DialogFrame
      size="md"
      lang="en"
      title="Create an SSH key"
      closeLabel="Close"
      initialFocus="input"
      busy={sending}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        void run(async () => onSaved((await generateComputeSshKey(name.trim())).connection));
      }}
      footer={
        <>
          <Button onClick={onClose} held={sending}>
            Cancel
          </Button>
          <Button type="submit" look="primary" busy={sending}>
            Create
          </Button>
        </>
      }
    >
      <FormField
        label="Name"
        about="The private key stays encrypted on the control plane and is never shown. A machine you already have accepts the key once its public half is there."
        error={error}
        announceError
      >
        <input
          className="ui-input w-full"
          value={name}
          required
          maxLength={120}
          autoComplete="off"
          readOnly={sending}
          onChange={(event) => setName(event.target.value)}
        />
      </FormField>
    </DialogFrame>
  );
}
