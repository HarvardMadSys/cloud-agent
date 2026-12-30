'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { LIST_AREA } from '@/components/features/admin/list/listFolds';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { ErrorText } from '@/components/ui/ErrorText';
import { Fact, Facts } from '@/components/ui/Facts';
import { PlusIcon } from '@/components/ui/icons';
import { RowMenu } from '@/components/ui/RowMenu';
import { Section } from '@/components/ui/Section';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { ComputeSetup } from '@/lib/api/compute';
import { useRefocus } from '@/lib/useRefocus';

import { useAdminView } from '../../../adminKept';
import { AuditActor } from '../../../audit/AuditActor';
import { DETAIL_LINK, EMPTY_VALUE, LINK_REACH, PAGE_STACK } from '../../../console';
import { GroupOutline, Outlined, RowsOutline } from '../../../outlines';
import { serverSetup, type ServerSetup } from '../../../reads/connections';
import { serverHref } from '../../../serverName';
import { Time } from '../../../shared';
import { useAdminRead } from '../../../useAdminRead';
import { NEW_SETUP, SERVER_SETUP } from '../addresses';
import { FirstKey } from '../FirstKey';
import { ENCRYPTION_KEY, SIGNING_KEY } from '../missingKeys';
import { ServerSettingsPage } from '../ServerSettingsPage';
import { provideSettingsMove } from '../../moveInSettings';
import { addressedSetupField } from '../../settingsInForms';
import { PrepareDialog, signInKey, unfinishedRun } from './PrepareDialog';
import { RemoveSetup } from './RemoveSetup';

const ABOUT =
  'Servers connect to the machine that runs the control plane. Preparing signs in to it over SSH and makes the environment and the tunnel credentials that new servers get.';

/** A revision as it is told apart at a glance. */
const short = (sha: string) => sha.slice(0, 7);

/** Where what is missing is made, by the control plane's code for it. */
const FIXES: Record<string, string | undefined> = {
  credential_unavailable: ENCRYPTION_KEY,
  host_signing_key_missing: SIGNING_KEY,
};

function MissingPart({
  message,
  error,
  children,
}: {
  message: string;
  error?: string | null;
  children?: ReactNode;
}) {
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <span className="min-w-0 flex-[1_1_16rem]">{message}</span>
        <span className="flex items-center gap-2">{children}</span>
      </div>
      {error ? <ErrorText>{error}</ErrorText> : null}
    </div>
  );
}

/** Why servers cannot be prepared, each with the way to what is missing. */
function MissingParts({
  setup,
  keyless,
  onChanged,
}: {
  setup: ServerSetup;
  keyless: boolean;
  onChanged: () => void;
}) {
  const reasons = setup.status.blocked_reasons;
  if (!keyless && reasons.length === 0) return null;
  return (
    <Callout role="alert" className="space-y-2 text-sm leading-6">
      {reasons.map(({ code, message }) => {
        const href = FIXES[code];
        return (
          <MissingPart key={code} message={message}>
            {href && (
              <Link href={href} className={buttonClass('secondary', 'sm')}>
                Set the key
              </Link>
            )}
          </MissingPart>
        );
      })}
      {keyless && (
        <FirstKey
          catalog={setup.catalog}
          connections={setup.connections}
          onChanged={onChanged}
          row={(buttons, error) => (
            <MissingPart message="New servers have no SSH key to accept yet." error={error}>
              {buttons}
            </MissingPart>
          )}
        />
      )}
    </Callout>
  );
}

function stateOf(setup: ServerSetup, unfinished: boolean): [string, StatusTone] {
  if (unfinished) return ['Not finished', 'warning'];
  if (!setup.setups.some(({ ready }) => ready)) return ['Not prepared', 'neutral'];
  return ['Ready', 'success'];
}

function SetupState({ setup, unfinished }: { setup: ServerSetup | null; unfinished: boolean }) {
  // Its line is there from the start, so that the page does not move when it is known.
  if (!setup) return <span>&nbsp;</span>;
  const [word, tone] = stateOf(setup, unfinished);
  return <StatusText tone={tone}>{word}</StatusText>;
}

function Release({ setup }: { setup: ServerSetup }) {
  const service = setup.status.deployment_sha;
  // Those of a run have one release. The newest is last.
  const prepared = setup.setups.filter(({ automatic }) => automatic).at(-1)?.deployment_sha;
  const sha = (value: string) => (
    <span className="font-mono" title={value}>
      {short(value)}
    </span>
  );
  if (!prepared) return service ? <>This service runs {sha(service)}</> : <>Not known</>;
  return (
    <>
      {sha(prepared)}
      {service &&
        (service === prepared ? (
          ', the same as this service'
        ) : (
          <>, this service runs {sha(service)}</>
        ))}
    </>
  );
}

/** In the place of the facts and the list. */
const OUTLINE = (
  <div className={PAGE_STACK}>
    <div className="grid grid-cols-1 gap-x-12 lg:grid-cols-2">
      <RowsOutline rows={2} row="h-[41px]" />
      <RowsOutline rows={2} row="h-[41px]" />
    </div>
    <GroupOutline rows={3} row="h-[59px]" />
  </div>
);

function SetupFacts({ setup }: { setup: ServerSetup }) {
  const { setups, prepared, status } = setup;
  const used = setups.filter(({ servers }) => servers.length > 0).length;
  const control = status.defaults?.control;
  const address = control?.address ?? status.machine_defaults?.control.address;
  return (
    <Facts look="columns">
      <Fact label="Last prepared">
        {prepared ? (
          <>
            <Time value={prepared.created_at} /> by{' '}
            <AuditActor actor={prepared} currentUserId={null} />
          </>
        ) : (
          <span className={EMPTY_VALUE}>
            {setups.some(({ automatic }) => automatic) ? 'Not recorded' : 'Never'}
          </span>
        )}
      </Fact>
      <Fact label="Prepared">
        {setups.length}, {used} in use
      </Fact>
      <Fact label="Release">
        <Release setup={setup} />
      </Fact>
      <Fact label="Control plane server">
        {address ? (
          <span className="font-mono">
            {control?.username ? `${control.username}@` : ''}
            {address}
            {control && control.port !== 22 ? `:${control.port}` : ''}
          </span>
        ) : (
          <span className={EMPTY_VALUE}>Not set</span>
        )}
      </Fact>
    </Facts>
  );
}

/** What the next run goes on with, and whether there is what it needs. */
function nextRun(setup: ServerSetup | null, account: string | undefined) {
  if (!setup) return { left: null, keyless: false, ready: false };
  const left = unfinishedRun(setup, account);
  // A run goes on with the key it began with.
  const keyless = !signInKey(setup) && left !== 'resumed';
  const ready = setup.status.blocked_reasons.length === 0 && (!keyless || left === 'aside');
  return { left, keyless, ready };
}

function UsedBy({ setup }: { setup: ComputeSetup }) {
  if (setup.servers.length > 0)
    return (
      <>
        {setup.servers.map(({ id, name }, at) => (
          <span key={id}>
            {at > 0 && ', '}
            <Link href={serverHref(id)} className={`${DETAIL_LINK} ${LINK_REACH}`}>
              {name}
            </Link>
          </span>
        ))}
      </>
    );
  if (setup.autoscaling) return <>Auto-scaling</>;
  if (setup.pending) return <>Being prepared</>;
  return <span className={EMPTY_VALUE}>{setup.ready ? 'Free' : 'Not finished'}</span>;
}

const RELEASE: ListColumn<ComputeSetup> = {
  key: 'release',
  label: 'Release',
  width: 'w-[25%]',
  folds: 'phone',
  cell: ({ deployment_sha: sha }) =>
    sha ? (
      <span className="font-mono" title={sha}>
        {short(sha)}
      </span>
    ) : (
      <span className={EMPTY_VALUE}>Not recorded</span>
    ),
};

export default function ServerSetupPage() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const read = useAdminRead(useAdminView(serverSetup), 0, onDenied);
  const { data, error, loading, retry } = read;
  const account = useSignedInAccount();
  const { left, keyless, ready: canPrepare } = nextRun(data, account);
  const [open, setOpen] = useState<'prepare' | ComputeSetup | null>(null);
  /** The field of the form that a link led to. */
  const [addressed, setAddressed] = useState<string>();
  // One that cannot prepare yet says why, and opens nothing later.
  const openAddressed = useCallback(() => {
    const field = addressedSetupField();
    if (!field || !canPrepare) return;
    setAddressed(field);
    setOpen('prepare');
  }, [canPrepare]);
  const known = useRef(false);
  useEffect(() => {
    if (!data || known.current) return;
    known.current = true;
    openAddressed();
  }, [data, openAddressed]);
  // The console's search leads to a field from this page too.
  useEffect(
    () =>
      provideSettingsMove(
        (href) => {
          const { hash } = new URL(href, window.location.href);
          const { pathname, search } = window.location;
          if (hash !== window.location.hash)
            window.history.pushState(null, '', `${pathname}${search}${hash}`);
          openAddressed();
        },
        ({ pathname, hash }) => pathname === SERVER_SETUP && hash !== '',
      ),
    [openAddressed],
  );
  const close = () => {
    setOpen(null);
    setAddressed(undefined);
  };
  const title = useRef<HTMLHeadingElement>(null);
  const refocus = useRefocus(title, title);
  // An older control plane does not send them.
  const releases = data?.setups.some(({ deployment_sha: sha }) => sha) ?? false;
  const columns = useMemo<ListColumn<ComputeSetup>[]>(
    () => [
      {
        key: 'setup',
        label: 'Setup',
        cell: ({ id, label }) => (
          <>
            <span className="font-medium text-foreground">{label}</span>
            <RowLine className="font-mono">{id}</RowLine>
          </>
        ),
      },
      ...(releases ? [RELEASE] : []),
      {
        key: 'uses',
        label: 'Used by',
        width: 'w-[30%]',
        cell: (setup) => <UsedBy setup={setup} />,
      },
      {
        key: 'actions',
        label: 'Actions',
        labelHidden: true,
        width: 'w-14',
        end: true,
        cell: (setup) => (
          <RowMenu
            label={`Actions for ${setup.label}`}
            items={[{ label: 'Remove', destructive: true, onSelect: () => setOpen(setup) }]}
          />
        ),
      },
    ],
    [releases],
  );

  // Most often they were, so the button has that width while it waits.
  const again = !data || data.setups.some(({ automatic, ready }) => automatic && ready);
  return (
    <ServerSettingsPage
      title="Server setup"
      titleRef={title}
      about={ABOUT}
      denied={denied}
      read={read}
      state={<SetupState setup={data} unfinished={left !== null} />}
      actions={
        <>
          {/* Up here it neither waits for the read nor moves with its answer. */}
          <Link href={NEW_SETUP} className={buttonClass('ghost', 'sm')}>
            <PlusIcon size={14} />
            Add by hand
          </Link>
          <Button disabled={!canPrepare} onClick={() => setOpen('prepare')}>
            {left === 'resumed' ? 'Try again' : again ? 'Prepare again' : 'Prepare'}
          </Button>
        </>
      }
    >
      {/* The reasons above take lines of their own, so what stands under them waits for them. */}
      <Outlined
        name="admin:server-setup"
        loading={loading && !data}
        label="Reading server setup…"
        outline={OUTLINE}
        className={PAGE_STACK}
      >
        {data && <MissingParts setup={data} keyless={keyless} onChanged={retry} />}
        {data && <SetupFacts setup={data} />}
        <Section title="Setups">
          <div className={LIST_AREA}>
            <ListTable
              name="admin:server-setups"
              what="setups"
              label="Setups"
              columns={columns}
              rowKey={({ id }) => id}
              rows={data?.setups ?? null}
              loading={loading}
              error={error}
              onRetry={retry}
              empty={<p>No setups yet. A new server needs one.</p>}
            />
          </div>
        </Section>
      </Outlined>
      {data && open === 'prepare' && (
        <PrepareDialog
          setup={data}
          again={again}
          field={addressed}
          onDone={(prepared) => {
            close();
            toast.success(`${prepared} ${prepared === 1 ? 'setup' : 'setups'} prepared`);
            retry();
          }}
          onClose={() => {
            close();
            // A run that failed left its state on the control plane.
            retry();
          }}
        />
      )}
      {open && open !== 'prepare' && (
        <RemoveSetup
          setup={open}
          onRemoved={() => {
            close();
            toast.success(`${open.label} removed`);
            retry();
            refocus([]);
          }}
          onClose={close}
        />
      )}
    </ServerSettingsPage>
  );
}
