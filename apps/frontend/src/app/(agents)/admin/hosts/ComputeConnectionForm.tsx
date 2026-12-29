'use client';

import { useState } from 'react';

import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { CredentialFields, saveCredential, savedCredential } from './ComputeCredentials';
import { FormEnd } from './compute-ui';

export default function ComputeConnectionForm({
  catalog,
  connection,
  onSaved,
  onCancel,
  preserveConfiguration = false,
}: {
  catalog: ComputeCatalog;
  connection: ComputeConnection;
  onSaved: (connection: ComputeConnection) => void;
  onCancel?: () => void;
  preserveConfiguration?: boolean;
}) {
  const provider = catalog.providers.find((item) => item.id === connection.provider_id);
  const formProvider =
    preserveConfiguration && provider ? { ...provider, connection_fields: [] } : provider;
  const [draft, setDraft] = useState(() => savedCredential(connection));
  // The revision belongs to the draft, even when inventory polling returns a newer record.
  const [revision] = useState(connection.revision);
  const { busy, error, run } = useAction();

  if (!catalog.secret_store_configured || !formProvider) {
    return <p className="text-sm text-secondary">Credential editing is unavailable.</p>;
  }

  return (
    <form
      className="border-t border-border/60"
      onSubmit={(event) => {
        event.preventDefault();
        void run(async () => {
          const saved = await saveCredential(formProvider, connection.id, revision, draft, {
            configuration: !preserveConfiguration,
          });
          setDraft((current) => ({ ...current, secret: '' }));
          onSaved(saved);
        });
      }}
    >
      <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
        <CredentialFields provider={formProvider} value={draft} onChange={setDraft} editing />
      </fieldset>
      <FormEnd busy={busy && 'Saving…'} error={error} onCancel={onCancel}>
        Save changes
      </FormEnd>
    </form>
  );
}
