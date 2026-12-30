import { useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import {
  saveComputeConnection,
  validateComputeConnection,
  type ComputeConnection,
} from '@/lib/api/compute';

import { WARNING_TEXT } from '../../../console';
import { PublicKey } from '../../../hosts/SshKeyFacts';
import type { ServerSetup } from '../../../reads/serverSetup';
import { hostKeyProblem, knownHostsName } from './setupIntent';

const FIELD = 'known_hosts';

const savedText = (key: ComputeConnection | undefined) => {
  const known = key?.configuration[FIELD];
  return typeof known === 'string' ? known : '';
};

/**
 * The key a prepare run signs in with, and the host keys that were typed for it. The run knows the
 * control plane's machine by them, so a key that has none for it is not sent before it gets them.
 */
export function useSetupKey(
  { connections }: ServerSetup,
  keyId: string | undefined,
  address: string,
  port: number,
) {
  /** As the last save or check here left it, which the list may not show yet. */
  const [kept, setKept] = useState<ComputeConnection | null>(null);
  const [typed, setTyped] = useState<{ id: string; text: string } | null>(null);
  const key = kept && kept.id === keyId ? kept : connections.find(({ id }) => id === keyId);
  const own = typed !== null && typed.id === keyId ? typed.text : null;
  const changed = own !== null && own.trim() !== '' && own.trim() !== savedText(key).trim();
  const problem = hostKeyProblem(key, address, port);

  return {
    key,
    problem,
    /** There is what a run needs, or it has been typed. */
    ready: key === undefined || problem === null || changed,
    asked: problem !== null || own !== null,
    text: own ?? savedText(key),
    type: (text: string) => keyId && setTyped({ id: keyId, text }),
    /** Something was saved or checked here. */
    touched: kept !== null,
    /** Saves what was typed and checks the key. Whether the run can use it. */
    prepare: async () => {
      if (!key) return true;
      let current = key;
      if (changed) {
        const { connection } = await saveComputeConnection(
          {
            name: key.name,
            provider_id: key.provider_id,
            configuration: { [FIELD]: own.trim() },
            expected_revision: key.revision,
          },
          key.id,
        );
        setKept(connection);
        if (hostKeyProblem(connection, address, port)) return false;
        current = connection;
      }
      if (current.status !== 'verified')
        setKept((await validateComputeConnection(current.id)).connection);
      return true;
    },
  };
}

/** Which key signs in, what its machine has to hold, and the host keys it lacks. */
export function SetupKey({
  setup,
  setupKey: { key, problem, asked, text, type, touched },
  first,
  machine,
  sending,
}: {
  setup: ServerSetup;
  setupKey: ReturnType<typeof useSetupKey>;
  /** Nothing was prepared before, so the machine may not hold the key yet. */
  first: boolean;
  machine: { address: string; port: number };
  sending: boolean;
}) {
  const publicKey = key?.configuration.public_key;
  const install = (first || asked) && typeof publicKey === 'string' ? publicKey : null;
  const field = setup.catalog.providers
    .find(({ id }) => id === 'existing_ssh')
    ?.connection_fields.find((item) => item.key === FIELD);
  return (
    <>
      <p className="text-sm leading-6 text-secondary">
        It signs in with the SSH key{' '}
        <span className="font-medium text-foreground">
          {key?.name ?? 'that the last run started with'}
        </span>
        {install ? ', whose public key has to be in ~/.ssh/authorized_keys there' : ''}.
      </p>
      {key && install ? <PublicKey name={key.name} value={install} /> : null}
      {problem ? (
        <p role={touched ? 'alert' : undefined} className={WARNING_TEXT}>
          {problem}
        </p>
      ) : null}
      {asked ? (
        <FormField
          label={field?.label ?? 'Verified SSH host keys'}
          about={field?.description}
          hint={`One to a line, such as ${knownHostsName(machine)} ssh-ed25519 AAAA…`}
        >
          <textarea
            className="ui-input ui-input-code w-full"
            rows={3}
            required
            readOnly={sending}
            spellCheck={false}
            autoComplete="off"
            value={text}
            onChange={(event) => type(event.target.value)}
          />
        </FormField>
      ) : null}
    </>
  );
}
