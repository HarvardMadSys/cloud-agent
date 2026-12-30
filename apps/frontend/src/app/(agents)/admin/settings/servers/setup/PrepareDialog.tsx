'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { SECTION_HEADING } from '@/components/ui/Section';
import {
  createAutomaticComputeSetup,
  type AutomaticSetupParameters,
  type ComputeConnection,
} from '@/lib/api/compute';
import { clearSetupDraft, keepSetupDraft, readSetupDraft } from '@/lib/serverSetupDraft';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';

import { WARNING_TEXT } from '../../../console';
import { setupStatus, type ServerSetup } from '../../../reads/connections';
import { ChangedMeanwhile } from './ChangedMeanwhile';
import { SetupKey, useSetupKey } from './HostKeys';
import {
  changedFields,
  fieldsOf,
  typed,
  valuesSignature,
  type ChangedFields,
  type Field,
} from './setupFields';
import {
  isSetupParameters,
  readSavedSetup,
  setupSignature,
  type SavedAutomaticSetup,
} from './setupIntent';

const INPUT = 'ui-input w-full';

/** The saved settings: what the last run had, or what was saved before there was one. */
const savedOf = ({ defaults, machine_defaults: first }: ServerSetup['status']) => defaults ?? first;
/** The same, as a run says which of them it was made from. */
const reviewedOf = (status: ServerSetup['status']) => ({
  revision: status.revision,
  values: valuesSignature(savedOf(status)),
});

/** What the form holds for a run, and what it takes to go on with that run. */
function resumed(requestId: string, parameters: AutomaticSetupParameters) {
  const keyId = parameters.control.connection_id || null;
  return { parameters, unfinished: { requestId, signature: setupSignature(parameters), keyId } };
}

/**
 * What the form starts from: the run that did not finish, or else the saved settings. A run that
 * the control plane does not know comes first only while these are the ones it was made from.
 * Otherwise it is `kept`, and nothing of it is used unless it is asked for.
 */
function startOf({ status }: ServerSetup, account: string | undefined) {
  const { defaults, pending_request_id: pending } = status;
  if (pending && isSetupParameters(defaults)) return { ...resumed(pending, defaults), kept: null };
  const saved = { parameters: savedOf(status), unfinished: null, kept: null };
  const lost = readSavedSetup(account, status);
  if (!lost) return saved;
  const run = resumed(lost.request_id, lost.parameters);
  // Where nothing was saved, the form had the address of the control plane alone.
  const address = status.machine_defaults?.control.address;
  const madeFrom = lost.made_from ?? valuesSignature({ control: { address } });
  const now = savedOf(status);
  const holds =
    [madeFrom, valuesSignature(lost.parameters)].includes(valuesSignature(now)) ||
    // As a page of the release before kept it.
    (now && madeFrom === setupSignature(now));
  return holds ? { ...run, kept: null } : { ...saved, kept: run };
}

/**
 * A prepare run that began and did not finish, here or as the control plane knows it. The form
 * goes on with it, or it was set aside and the form asks whether to.
 */
export function unfinishedRun(setup: ServerSetup, account: string | undefined) {
  const { unfinished, kept } = startOf(setup, account);
  if (unfinished) return 'resumed';
  return kept ? 'aside' : null;
}

/** The key that new servers accept, with which a run signs in to the control plane's machine. */
export function signInKey({ catalog, connections }: ServerSetup): ComputeConnection | undefined {
  return connections.find(({ id }) => id === catalog.ssh_connection_id);
}

/** What became of the last run, over the form, and what can be done about it. */
function LastRun({
  action,
  onAction,
  children,
}: {
  action: string;
  onAction: () => void;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm leading-6 text-secondary">
      <p className="min-w-0 flex-[1_1_16rem]">{children}</p>
      <Button size="sm" onClick={onAction}>
        {action}
      </Button>
    </div>
  );
}

/**
 * Asks once for what a prepare run needs, with what the last one had, and runs it. The dialog stays
 * until the run ends, which takes minutes. A run that failed is resumed by the same request.
 */
export function PrepareDialog({
  setup,
  again,
  field,
  onDone,
  onClose,
}: {
  setup: ServerSetup;
  /** Servers were prepared before. */
  again: boolean;
  /** The field to start at, in place of the first. */
  field?: string;
  onDone: (prepared: number) => void;
  onClose: () => void;
}) {
  const account = useSignedInAccount();
  const [start] = useState(() => startOf(setup, account));
  const [fields, setFields] = useState(() => fieldsOf(start.parameters));
  const [unfinished, setUnfinished] = useState<ReturnType<typeof resumed>['unfinished'] | null>(
    start.unfinished,
  );
  const [kept, setKept] = useState(start.kept);
  /** The runs that may still be on their way: the same values again are the same run. */
  const [begun, setBegun] = useState(() =>
    [start.unfinished, start.kept?.unfinished].filter((one) => one != null),
  );
  /** The saved values that the form was made from, or that it has asked about since. */
  const [reviewed, setReviewed] = useState(() => reviewedOf(setup.status));
  const lastRun = useRef(start.unfinished?.requestId);
  const [changed, setChanged] = useState<ChangedFields>({});
  const asked = Object.keys(changed).length > 0;
  const body = useRef<HTMLDivElement>(null);
  const { busy, error, run, clear } = useAction();
  const sending = busy !== false;
  const mounted = useMountedRef();

  // Resuming keeps the key that the run began with, so that it stays the same request.
  const keyId = unfinished?.keyId ?? signInKey(setup)?.id;
  const machine = { address: fields.address.trim(), port: Number(fields.port) };
  const setupKey = useSetupKey(setup, keyId, machine.address, machine.port);

  // The next question, or the button that waited for the last answer.
  const wasAsked = useRef(false);
  useEffect(() => {
    if (asked) body.current?.querySelector<HTMLElement>('button[data-answer]')?.focus();
    else if (wasAsked.current)
      body.current?.closest('form')?.querySelector<HTMLElement>('button[type="submit"]')?.focus();
    wasAsked.current = asked;
  }, [asked, changed]);

  /**
   * The saved values as they are now, where the form knows them. What its own last run has saved is
   * reviewed too. A control plane of the release before compares nothing, and refuses to be asked.
   */
  const readNow = async (own = lastRun.current) => {
    const status = await setupStatus.retry(account).catch(() => null);
    const known =
      status?.revision === reviewed.revision || (own && status?.pending_request_id === own);
    const { compares_revision: compares } = status ?? setup.status;
    return { from: status && known ? reviewedOf(status) : reviewed, compares };
  };

  const prepare = async () => {
    if (asked || !keyId || !setupKey.ready || !(await setupKey.prepare())) return;
    const { from, compares } = await readNow();
    // Its account may have signed out in another tab meanwhile, which forgets what was typed.
    if (!mounted.current) return;
    const parameters: AutomaticSetupParameters = {
      control: {
        connection_id: keyId,
        ...machine,
        username: fields.username.trim(),
      },
      chat_network_pool: fields.pool.trim(),
      dns_server: fields.dns.trim(),
      protected_cidrs: fields.blocked.split(/[\s,]+/).filter(Boolean),
      slots: Number(fields.slots),
    };
    const signature = setupSignature(parameters);
    const requestId =
      begun.find((one) => one.signature === signature)?.requestId ?? crypto.randomUUID();
    const before = readSetupDraft(account);
    if (setup.status.deployment_sha)
      keepSetupDraft(account, {
        deployment_sha: setup.status.deployment_sha,
        request_id: requestId,
        parameters,
        made_from: from.values,
      } satisfies SavedAutomaticSetup);
    try {
      const { profiles } = await createAutomaticComputeSetup({
        ...parameters,
        request_id: requestId,
        ...(compares ? { reviewed_revision: from.revision } : {}),
      });
      clearSetupDraft(account);
      onDone(profiles.length);
    } catch (cause) {
      const fields = changedFields(cause);
      if (fields) {
        // Nothing began, so an earlier run is again the last one. An account that has signed out
        // meanwhile, or began another run on another page, no longer has this one's draft.
        if ((readSetupDraft(account) as SavedAutomaticSetup | null)?.request_id === requestId) {
          if (before) keepSetupDraft(account, before);
          else clearSetupDraft(account);
        }
        setReviewed({ ...from, revision: Object.values(fields)[0].revision });
        setChanged(fields);
        return;
      }
      const sent = { requestId, signature, keyId };
      setKept(null);
      setUnfinished(sent);
      setBegun([...begun, sent]);
      setReviewed(from);
      lastRun.current = requestId;
      // What it saved is known before somebody else can save more.
      void readNow(requestId).then(({ from: saved }) =>
        setReviewed((known) => (saved.revision > known.revision ? saved : known)),
      );
      throw cause;
    }
  };

  /** What somebody else saved for `field` meanwhile, until it is answered. */
  const question = (field: Field, label: string) => {
    const one = changed[field];
    if (!one) return null;
    const answered = () => setChanged(({ [field]: _, ...others }) => others);
    return (
      <ChangedMeanwhile
        label={label}
        changed={one}
        onMine={answered}
        onTheirs={() => {
          setFields((current) => ({ ...current, [field]: typed(one) }));
          answered();
        }}
      />
    );
  };

  const input = (key: Field) => ({
    'data-field': key,
    className: INPUT,
    required: true,
    readOnly: sending,
    value: fields[key],
    onChange: (event: { target: { value: string } }) =>
      setFields((current) => ({ ...current, [key]: event.target.value })),
  });

  return (
    <DialogFrame
      size="xl"
      lang="en"
      title={again ? 'Prepare again?' : 'Prepare servers'}
      description={
        again
          ? 'Servers in use keep what they have. New servers get the new setup. It takes some minutes.'
          : 'It takes some minutes.'
      }
      closeLabel="Close"
      initialFocus={field ? `[data-field="${field}"]` : 'input'}
      busy={sending}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        void run(prepare);
      }}
      footer={
        <>
          <Button onClick={onClose} held={sending}>
            Cancel
          </Button>
          <Button
            type="submit"
            look="primary"
            busy={sending}
            held={asked || !keyId || !setupKey.ready}
          >
            {sending ? 'Preparing…' : unfinished ? 'Try again' : 'Prepare'}
          </Button>
        </>
      }
    >
      <div ref={body} className="space-y-6">
        {unfinished && !sending ? (
          <LastRun
            action="Start over"
            onAction={() => {
              setUnfinished(null);
              setBegun([]);
              clearSetupDraft(account);
              clear();
            }}
          >
            The last run did not finish. Try again goes on with it.
          </LastRun>
        ) : null}
        {kept && !sending ? (
          <LastRun
            action="Use that run’s values"
            onAction={() => {
              setFields(fieldsOf(kept.parameters));
              setUnfinished(kept.unfinished);
              setKept(null);
              clear();
            }}
          >
            The settings changed since the last run, which did not finish. These are the saved ones.
          </LastRun>
        ) : null}
        <fieldset className="m-0 min-w-0 space-y-4 border-0 p-0">
          <legend className={`mb-3 ${SECTION_HEADING}`}>New servers</legend>
          <FormField label="Servers prepared for" hint="2 allows a server and a spare.">
            <input {...input('slots')} type="number" min={1} max={8} />
          </FormField>
          {question('slots', 'Servers prepared for')}
          <FormField
            label="Sandbox networks"
            hint="An IPv4 range that no host and no site network overlaps."
          >
            <input {...input('pool')} />
          </FormField>
          {question('pool', 'Sandbox networks')}
          <FormField label="DNS server" hint="The IPv4 address of the resolver sandboxes use.">
            <input {...input('dns')} />
          </FormField>
          {question('dns', 'DNS server')}
          <FormField
            label="Blocked networks"
            hint="IPv4 ranges that sandboxes cannot reach, with commas or one to a line."
          >
            <textarea {...input('blocked')} rows={3} />
          </FormField>
          {question('blocked', 'Blocked networks')}
        </fieldset>
        <fieldset className="m-0 min-w-0 space-y-4 border-0 p-0">
          <legend className={`mb-3 ${SECTION_HEADING}`}>Control plane server</legend>
          <FormField label="SSH user" hint="Needs sudo without a password.">
            <input {...input('username')} autoComplete="off" />
          </FormField>
          {question('username', 'SSH user')}
          <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_8rem]">
            <FormField label="SSH address">
              <input {...input('address')} autoComplete="off" />
            </FormField>
            <FormField label="SSH port">
              <input {...input('port')} type="number" min={1} max={65535} />
            </FormField>
          </div>
          {question('address', 'SSH address')}
          {question('port', 'SSH port')}
          {keyId ? (
            <SetupKey
              setup={setup}
              setupKey={setupKey}
              first={!again}
              machine={machine}
              sending={sending}
            />
          ) : (
            // Only a run that was set aside opens the form without one.
            <p className={WARNING_TEXT}>New servers have no SSH key to accept yet.</p>
          )}
        </fieldset>
      </div>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
