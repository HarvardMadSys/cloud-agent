'use client';

import Link from 'next/link';
import { useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { SETTING_ROW_BOX } from '@/components/features/admin/values/SettingRowsOutline';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { Button, buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeConnection } from '@/lib/api/compute';

import { useAdminView } from '../../adminKept';
import { EMPTY_VALUE } from '../../console';
import { ReadNotice } from '../../ReadNotice';
import { serverSetup, type ServerSetup } from '../../reads/connections';
import { useKeepsWayBack } from '../../servers/add/fromAddServer';
import { useAdminRead } from '../../useAdminRead';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from './addresses';
import { FirstKey } from './FirstKey';
import { PrepareDialog, signInKey, unfinishedRun } from './setup/PrepareDialog';

const SETUP =
  'Preparing gives new servers their environment and their tunnel credentials. A change of the ' +
  'values below, or of the control plane server, takes effect at the next Prepare.';

/** What stands on a page of its own: how much of it there is, and the way there. */
function PageRow({
  label,
  about,
  href,
  note,
  error,
  actions,
  children,
}: {
  label: string;
  about?: string;
  href: string;
  /** What to know, under the name. */
  note?: ReactNode;
  error?: string | null;
  /** Before the way to the page. */
  actions?: ReactNode;
  children: ReactNode;
}) {
  const keepWayBack = useKeepsWayBack();
  const columns = actions
    ? 'gap-y-2 sm:grid-cols-[minmax(8rem,1fr)_minmax(0,auto)]'
    : 'grid-cols-[auto_minmax(0,1fr)]';
  return (
    <div className={`text-sm ${SETTING_ROW_BOX} ${columns}`}>
      <div className="min-w-0">
        <div className="flex items-center gap-1 leading-5">
          <span className="font-medium">{label}</span>
          {about ? <About name={label}>{about}</About> : null}
        </div>
        {note ? <p className="text-xs leading-4 text-status-warning">{note}</p> : null}
        {error ? <ErrorText>{error}</ErrorText> : null}
      </div>
      <div className={`flex min-w-0 items-center justify-end gap-2 ${actions ? 'flex-wrap' : ''}`}>
        {children ? (
          <span className="min-w-0 text-right leading-5 [overflow-wrap:anywhere]">{children}</span>
        ) : null}
        {actions}
        <Link
          href={keepWayBack(href)}
          aria-label={`Manage ${label}`}
          className={`${buttonClass('secondary', 'sm')} shrink-0`}
        >
          Manage
        </Link>
      </div>
    </div>
  );
}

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

/** The saved keys. While new servers have none to accept, a key is made or taken here. */
function KeysRow({
  setup,
  waits,
  isChosen,
  onChanged,
}: RowProps & { isChosen: boolean; onChanged: () => void }) {
  const row = { label: 'SSH keys', href: SSH_KEYS };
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
  if (catalog.ssh_connection_id) return <PageRow {...row}>{names(keys)}</PageRow>;
  // The row under these chooses one of several.
  if (keys.length > 1) {
    return (
      <PageRow {...row} note={missing}>
        {names(keys)}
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
          {keys.length ? names(keys) : null}
        </PageRow>
      )}
    />
  );
}

/** Whether the setup of new servers is as the settings say. */
function stateOf({ setups, status }: ServerSetup, unfinished: boolean): ReactNode {
  const ready = setups.filter((one) => one.ready).length;
  const warning = (words: string) => <StatusText tone="warning">{words}</StatusText>;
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
  onChanged,
  onDenied,
}: {
  /** Of the settings of new servers: another one may ask for another setup. */
  revision: number;
  /** One key is chosen in the settings. */
  hasKey: boolean;
  /** The keys or the setups are others, which the settings name. */
  onChanged: () => void;
  onDenied: () => void;
}) {
  const view = useAdminView(serverSetup);
  const { data, error, stale, retry } = useAdminRead(view, revision, onDenied);
  const [preparing, setPreparing] = useState(false);
  const changed = () => {
    retry();
    onChanged();
  };
  const waits = error === null ? <Bone className="h-2.5 w-24" /> : null;
  return (
    <>
      <ReadNotice error={error} stale={stale} onRetry={retry} className="py-3" />
      <PageRow label="Cloud accounts" href={CLOUD_ACCOUNTS}>
        {data ? names(data.connections.filter((one) => !isKey(one))) : waits}
      </PageRow>
      <KeysRow setup={data} waits={waits} isChosen={hasKey} onChanged={changed} />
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
