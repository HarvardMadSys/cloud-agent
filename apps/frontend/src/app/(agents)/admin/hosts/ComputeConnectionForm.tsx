'use client';

import { useState } from 'react';

import {
  saveComputeConnection,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { CredentialFields, type CredentialDraft } from './ComputeCredentials';
import { FormEnd, parseFields } from './compute-ui';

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
  const [draft, setDraft] = useState<CredentialDraft>({
    selection: connection.id,
    name: connection.name,
    values: Object.fromEntries(
      Object.entries(connection.configuration).map(([key, value]) => [key, String(value)]),
    ),
    secret: '',
  });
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
          const request: Parameters<typeof saveComputeConnection>[0] = {
            name: draft.name,
            provider_id: formProvider.id,
            ...(draft.secret ? { secret: draft.secret } : {}),
            expected_revision: revision,
          };
          if (!preserveConfiguration) {
            request.configuration = parseFields(formProvider.connection_fields, draft.values);
          }
          const result = await saveComputeConnection(request, connection.id);
          setDraft((current) => ({ ...current, secret: '' }));
          onSaved(result.connection);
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
