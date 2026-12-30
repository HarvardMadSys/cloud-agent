'use client';

import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type ReactNode,
} from 'react';
import toast from 'react-hot-toast';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeConnection } from '@/lib/api/compute';

import { useAdminView } from '../../adminKept';
import { EMPTY_VALUE } from '../../console';
import { ReadNotice } from '../../ReadNotice';
import { serverSetup, type ServerSetup } from '../../reads/connections';
import { useAdminRead } from '../../useAdminRead';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from './addresses';
import { tokensNeeded } from './connectionStates';
import { FirstKey } from './FirstKey';
import { KeyNames } from './KeyNames';
import { PageRow, type RowBox } from './PageRow';
import { PrepareDialog, signInKey, unfinishedRun } from './setup/PrepareDialog';

const SETUP =
  'Preparing gives new servers their environment and their tunnel credentials. A change of the ' +
  'values below, or of the control plane server, takes effect at the next Prepare.';

const names = (items: ComputeConnection[]) =>
  items.map(({ name }) => name).join(', ') || <span className={EMPTY_VALUE}>None</span>;
const isKey = ({ provider_id }: ComputeConnection) => provider_id === 'existing_ssh';

interface RowProps {
  setup: ServerSetup | null;
  /** In place of what is not read yet, and nothing where it could not be. */
  waits: ReactNode;
}

/** Where the two buttons of a first key are to stand, so that they move nothing. */
const FIRST_KEY_OUTLINE = (
  <>
    <Bone className="h-8 w-20" />
    <Bone className="h-8 w-24" />
  </>
);

/**
 * Keeps the keyboard in a row whose button goes with what it did: the row's next control has the
 * focus then. What it answers is for the box of the row, which may be another one by then.
 */
function useFocusKept(): RowBox {
  const ref = useRef<HTMLDivElement>(null);
  const focused = useRef<Element | null>(null);
  useLayoutEffect(() => {
    if (!focused.current || focused.current.isConnected) return;
    focused.current = null;
    if (document.activeElement !== document.body) return;
    const next = ref.current?.querySelector<HTMLElement>('button:not(:disabled), a');
    next?.focus({ preventScroll: true });
  });
  const onFocus = useCallback(({ target }: FocusEvent) => {
    focused.current = target;
  }, []);
  return { ref, onFocus };
}

/** The saved keys. While new servers have none to accept, a key is made or taken here. */
function KeysRow({
  setup,
  waits,
  isChosen,
  onChanged,
  onDenied,
}: RowProps & { isChosen: boolean; onChanged: () => void; onDenied: (cause: unknown) => void }) {
  const row = { label: 'SSH keys', href: SSH_KEYS, box: useFocusKept() };
  const missing = 'New servers have no key to accept yet.';
  if (!setup) {
    const outline = waits && !isChosen ? { note: missing, actions: FIRST_KEY_OUTLINE } : {};
    return (
      <PageRow {...row} {...outline}>
        {isChosen ? waits : null}
      </PageRow>
    );
  }
  const { catalog, connections } = setup;
  const keys = connections.filter(isKey);
  const named = keys.length ? <KeyNames keys={keys} onDenied={onDenied} /> : names(keys);
  if (catalog.ssh_connection_id) return <PageRow {...row}>{named}</PageRow>;
  // The row under these chooses one of several.
  if (keys.length > 1) {
    return (
      <PageRow {...row} note={missing}>
        {named}
      </PageRow>
    );
  }
  return (
    <FirstKey
      catalog={catalog}
      connections={connections}
      onChanged={onChanged}
      row={(buttons, error) => (
        <PageRow {...row} note={missing} error={error} actions={buttons}>
          {keys.length ? named : null}
        </PageRow>
      )}
    />
  );
}

/** Whether the setup of new servers is as the settings say. */
function stateOf({ setups, status }: ServerSetup, unfinished: boolean): ReactNode {
  const ready = setups.filter((one) => one.ready).length;
  const warning = (words: string) => (
    <StatusText tone="warning" className="text-left">
      {words}
    </StatusText>
  );
  if (unfinished) return warning('Not finished');
  if (!ready) return warning('Not prepared');
  return status.values_changed ? warning('Values changed since') : `${ready} prepared`;
}

function SetupRow({ setup, waits, onPrepare }: RowProps & { onPrepare: () => void }) {
  const account = useSignedInAccount();
  const row = { label: 'Server setup', about: SETUP, href: SERVER_SETUP };
  if (!setup) return <PageRow {...row}>{waits}</PageRow>;
  // What keeps it from being prepared is said on its page.
  const offered =
    setup.status.values_changed && !setup.status.blocked_reasons.length && signInKey(setup);
  return (
    <PageRow
      {...row}
      actions={
        offered ? (
          <Button size="sm" className="shrink-0" onClick={onPrepare}>
            Prepare
          </Button>
        ) : null
      }
    >
      {stateOf(setup, unfinishedRun(setup, account) !== null)}
    </PageRow>
  );
}

/** The accounts, keys and setups that new servers are made with, over the settings of these. */
export function NewServersRows({
  revision,
  hasKey,
  unread,
  onChanged,
  onDenied,
}: {
  /** Of the settings of new servers: another one may ask for another setup. */
  revision: number;
  /** One key is chosen in the settings. */
  hasKey: boolean;
  /** Why the SSH key of the settings cannot be named. */
  unread: string | null;
  /** The keys or the setups are others, which the settings name. */
  onChanged: () => void;
  onDenied: (cause: unknown) => void;
}) {
  const view = useAdminView(serverSetup);
  const { data, error, stale, retry } = useAdminRead(view, revision, onDenied);
  const [preparing, setPreparing] = useState(false);
  const changed = () => {
    retry();
    onChanged();
  };
  const accounts = data?.connections.filter((one) => !isKey(one));
  const waits = error === null ? <Bone className="h-2.5 w-24" /> : null;
  return (
    <>
      <ReadNotice error={error ?? unread} stale={stale} onRetry={changed} className="py-3" />
      <PageRow
        label="Cloud accounts"
        href={CLOUD_ACCOUNTS}
        note={accounts && tokensNeeded(accounts)}
      >
        {accounts ? names(accounts) : waits}
      </PageRow>
      <KeysRow
        setup={data}
        waits={waits}
        isChosen={hasKey}
        onChanged={changed}
        onDenied={onDenied}
      />
      <SetupRow setup={data} waits={waits} onPrepare={() => setPreparing(true)} />
      {data && preparing ? (
        <PrepareDialog
          setup={data}
          again
          onDone={(prepared) => {
            setPreparing(false);
            toast.success(`${prepared} ${prepared === 1 ? 'setup' : 'setups'} prepared`);
            changed();
          }}
          onClose={() => {
            setPreparing(false);
            // A run that failed left its state on the control plane.
            changed();
          }}
        />
      ) : null}
    </>
  );
}
