'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useState, type Ref } from 'react';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import { useT } from '@/components/providers';
import { UrlText } from '@/components/ui/UrlText';
import { TrashIcon } from '@/components/ui/icons';
import {
  addConnectionModel,
  CONNECTION_CHANGED,
  deleteModelConnection,
  KEY_REFUSED,
  LISTING_UNAVAILABLE,
  LISTING_UNUSABLE,
  recheckConnectionModel,
  refreshModelConnectionEfforts,
  updateModelConnection,
  type KeptModelOffer,
  type ModelConnection,
  type RefreshedConnection,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { useMountedRef } from '@/lib/useMountedRef';

import { canRecheck, RecheckButton, recheckFailure, type RecheckError } from './ModelRecheck';
import { ModelRows } from './ModelStatusList';
import { nearby, OfferedModels, type AddFailure } from './OfferedModels';
import type { Operate } from './connectionOps';
import { StatusText } from './layout';

// While an action runs, buttons are aria-disabled rather than disabled, so the one just pressed
// keeps focus.
const WAITING =
  'min-h-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11';
const buttonClass = `ui-button ui-button-secondary ${WAITING}`;
const editClass = `ui-button ui-button-ghost ${WAITING}`;
const confirmDeleteClass = `ui-button ui-button-danger ${WAITING}`;

/** The card's actions. A control's `data-focus` is `<connection id>:<control>`. */
const ACTIONS = ['edit', 'more'];
const focusName = (id: string, control: string) => `${id}:${control}`;
const addControl = (model: string) => `add:${model}`;
const recheckControl = (model: string) => `recheck:${model}`;
/** A model's row, for focus once a control on it is gone. */
const rowControl = (model: string) => `model:${model}`;

/** Where focus goes once the card of `id` is drawn: the first of these that can take it. */
export function cardFocus(id: string, ...controls: string[]): string[] {
  return [...controls, ...ACTIONS].map((control) => focusName(id, control));
}

/** Whether a refresh left every model's declared levels the same. */
function sameEfforts(before: ModelConnection, after: ModelConnection): boolean {
  const levels = (connection: ModelConnection) =>
    JSON.stringify(connection.model_status.map(({ model, efforts }) => [model, efforts]));
  return levels(before) === levels(after);
}

type CardError =
  | 'connections.error'
  | 'connections.changedSince'
  | 'connections.refreshEffortsFailed'
  | 'connections.refreshEffortsUnreadable'
  | 'connections.refreshEffortsUnusable'
  | 'connections.refreshEffortsKeyRefused'
  | RecheckError;

function actionFailure(cause: unknown): CardError {
  const changed = cause instanceof APIError && cause.code === CONNECTION_CHANGED;
  return changed ? 'connections.changedSince' : 'connections.error';
}

function refreshFailure(cause: unknown): CardError {
  if (!(cause instanceof APIError)) return 'connections.refreshEffortsFailed';
  if (cause.code === CONNECTION_CHANGED) return 'connections.changedSince';
  if (cause.code === KEY_REFUSED) return 'connections.refreshEffortsKeyRefused';
  if (cause.code === LISTING_UNUSABLE) return 'connections.refreshEffortsUnusable';
  if (cause.code === LISTING_UNAVAILABLE) return 'connections.refreshEffortsUnreadable';
  return 'connections.refreshEffortsFailed';
}

/** What a refresh found, and the connection version (`updated_at`) it describes. */
interface Refreshed {
  version: string;
  message:
    | 'connections.refreshEffortsChanged'
    | 'connections.refreshEffortsSame'
    | 'connections.refreshEffortsKept'
    | 'connections.refreshEffortsChangedKept'
    | 'connections.recheckDone';
}

/**
 * What a refresh says it found. When a model list could not be read, its previous levels were
 * kept, and the message says so rather than claim they are the same.
 */
function refreshMessage(before: ModelConnection, after: RefreshedConnection): Refreshed['message'] {
  const same = sameEfforts(before, after);
  if (after.kept_previous_efforts) {
    return same ? 'connections.refreshEffortsKept' : 'connections.refreshEffortsChangedKept';
  }
  return same ? 'connections.refreshEffortsSame' : 'connections.refreshEffortsChanged';
}

function CardOffer({
  offer,
  shown,
  add,
  onFailure,
  disabled,
  isNew,
}: {
  offer?: KeptModelOffer;
  shown: boolean;
  add: (model: string) => Promise<ModelConnection | undefined>;
  onFailure: (failure: AddFailure, cause: unknown) => void;
  disabled: boolean;
  isNew?: (model: string) => boolean;
}) {
  if (!offer || !shown) return null;
  return (
    <OfferedModels
      offer={offer}
      add={add}
      onFailure={onFailure}
      disabled={disabled}
      isNew={isNew}
      className="mt-5"
      focusName={(model) => focusName(offer.connection_id, addControl(model))}
    />
  );
}

function AddError({ failure }: { failure: AddFailure | null }) {
  const t = useT();
  if (!failure) return null;
  return (
    <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
      {t(failure.key, failure.values)}
    </ErrorText>
  );
}

function Confirmation({
  kind,
  name,
  busy,
  onConfirm,
  onCancel,
}: {
  kind: 'delete' | 'disable';
  name: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  return (
    <div role="group" aria-label={t('connections.confirm')} className="mt-4">
      <p className="max-w-xl text-pretty text-sm leading-6 text-foreground">
        {t(kind === 'delete' ? 'connections.confirmDelete' : 'connections.confirmDisable', {
          name,
        })}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          className={kind === 'delete' ? confirmDeleteClass : buttonClass}
          aria-disabled={busy}
          onClick={onConfirm}
        >
          {t('connections.confirm')}
        </button>
        <button type="button" className={buttonClass} aria-disabled={busy} onClick={onCancel}>
          {t('connections.cancel')}
        </button>
      </div>
    </div>
  );
}

function CardSays({
  status,
  error,
}: {
  status: Refreshed['message'] | 'connections.refreshingEfforts' | null;
  error: CardError | '';
}) {
  const t = useT();
  return (
    <>
      {status ? (
        <p role="status" className="mt-3 text-[13px] leading-5 text-secondary">
          {t(status)}
        </p>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
          {t(error)}
        </ErrorText>
      ) : null}
    </>
  );
}

/**
 * One of the owner's connections: its name, Edit and the More menu, then its models as a group of
 * rows. The card follows each version of the connection. An action is made to the version it was
 * pressed on: where a newer one came first, nothing is sent and the card says so.
 */
export function ModelConnectionCard({
  connection,
  available,
  operate,
  offer,
  isNew,
  editRef,
  onEdit,
  onChange,
  onRefocus,
  onDelete,
  onUnsaid,
}: {
  connection: ModelConnection;
  available: boolean;
  operate: Operate;
  /** Models the provider keeps for this service that this connection could add. */
  offer?: KeptModelOffer;
  isNew?: (model: string) => boolean;
  editRef?: Ref<HTMLButtonElement>;
  onEdit: () => void;
  onChange: (connection: ModelConnection) => void;
  /** Gives focus, once the change is drawn, to the first of `controls` that can take it. */
  onRefocus: (...controls: string[]) => void;
  onDelete: () => void;
  /** An action failed after the card had gone. */
  onUnsaid: (cause: unknown, message: string) => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<CardError | ''>('');
  const [addError, setAddError] = useState<AddFailure | null>(null);
  const [confirm, setConfirm] = useState<'delete' | 'disable' | null>(null);
  // Disabled elsewhere, there is nothing left to confirm.
  if (confirm === 'disable' && !connection.enabled) setConfirm(null);
  const [refreshing, setRefreshing] = useState(false);
  const [rechecking, setRechecking] = useState<string | null>(null);
  /** The model rows the owner opened or closed. */
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const [refreshed, setRefreshed] = useState<Refreshed | null>(null);
  const mounted = useMountedRef();
  const said = refreshed?.version === connection.updated_at ? refreshed.message : null;

  function clearErrors() {
    setError('');
    setAddError(null);
  }

  async function run(
    action: () => Promise<void>,
    failure: (cause: unknown) => CardError = actionFailure,
  ) {
    if (busy) return;
    setBusy(true);
    clearErrors();
    setRefreshed(null);
    try {
      await action();
    } catch (cause) {
      if (mounted.current) setError(failure(cause));
      else onUnsaid(cause, t(failure(cause)));
    } finally {
      setBusy(false);
    }
  }

  async function refreshEfforts() {
    setRefreshing(true);
    try {
      const answer = await operate(connection, () => refreshModelConnectionEfforts(connection.id));
      if (!answer) return;
      onChange(answer);
      setRefreshed({ version: answer.updated_at, message: refreshMessage(connection, answer) });
      onRefocus('more');
    } finally {
      setRefreshing(false);
    }
  }

  async function recheck(model: string) {
    setRechecking(model);
    try {
      const answer = await operate(connection, () => recheckConnectionModel(connection.id, model));
      if (!answer) return;
      onChange(answer);
      // Said even when nothing visible changed: a check may still not finish.
      setRefreshed({ version: answer.updated_at, message: 'connections.recheckDone' });
      // A successful re-check removes its button: focus goes to the model's row.
      onRefocus(recheckControl(model), rowControl(model));
    } finally {
      setRechecking(null);
    }
  }

  /** A model's Re-check, where some agent cannot use the model. */
  function recheckAction(status: ModelConnection['model_status'][number]) {
    if (!canRecheck(status)) return null;
    return (
      <RecheckButton
        model={status.model}
        rechecking={rechecking === status.model}
        busy={busy}
        focus={focusName(connection.id, recheckControl(status.model))}
        onRecheck={() => void run(() => recheck(status.model), recheckFailure)}
      />
    );
  }

  async function change(changes: { enabled: boolean }) {
    const changed = await operate(connection, () => updateModelConnection(connection.id, changes));
    if (changed) onChange(changed);
  }

  async function addOffered(model: string) {
    setAddError(null);
    const changed = await operate(connection, () => addConnectionModel(connection.id, model));
    if (changed) onChange(changed);
    // Its Add goes with it: focus the next model offered, else the one before.
    onRefocus(...nearby(offer?.models ?? [], model).map(addControl));
    return changed;
  }

  /** Said by the card: the offer may have gone, as when the connection is disabled elsewhere. */
  function notAdded(why: AddFailure, cause: unknown) {
    if (mounted.current) setAddError(why);
    else onUnsaid(cause, t(why.key, why.values));
  }

  async function confirmAction() {
    if (confirm === 'delete') {
      await operate(connection, async () => {
        await deleteModelConnection(connection.id);
        // Deleted is final whatever else was running: nothing can bring it back.
        onDelete();
      });
    } else {
      await change({ enabled: false });
    }
    setConfirm(null);
    if (confirm !== 'delete') onRefocus('more');
  }

  function cancel() {
    if (busy) return;
    setConfirm(null);
    onRefocus('more');
  }

  /** Disable asks first; Enable is sent at once. */
  function toggle() {
    if (busy) return;
    if (connection.enabled) setConfirm('disable');
    else
      void run(async () => {
        await change({ enabled: true });
        onRefocus('more');
      });
  }

  const menu: RowMenuItem[] = [];
  if (available) {
    menu.push({
      label: t('connections.refreshEfforts'),
      title: t('connections.refreshEffortsHint'),
      onSelect: () => void run(refreshEfforts, refreshFailure),
    });
  }
  // A connection that cannot be edited now can still be disabled.
  if (available || connection.enabled) {
    menu.push({
      label: t(connection.enabled ? 'connections.disable' : 'connections.enable'),
      onSelect: toggle,
    });
  }
  menu.push({
    label: t('connections.delete'),
    icon: <TrashIcon />,
    destructive: true,
    separated: menu.length > 0,
    onSelect: () => setConfirm('delete'),
  });

  return (
    <article
      className="mt-9 min-w-0 first:mt-5"
      aria-label={connection.name}
      data-connection={connection.id}
    >
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
        <div className="min-w-0 flex-[1_1_14rem]">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
            <h3 className="min-w-0 break-words text-[15px] font-semibold leading-6 text-foreground">
              {connection.name}
            </h3>
            <StatusText tone={connection.enabled ? 'success' : 'neutral'}>
              {t(connection.enabled ? 'connections.enabled' : 'connections.disabled')}
            </StatusText>
          </div>
          <p className="mt-0.5 break-words font-mono text-[13px] leading-5 text-secondary">
            <UrlText>{connection.base_url}</UrlText>
          </p>
        </div>
        <div className="flex items-center gap-1">
          <button
            ref={editRef}
            type="button"
            data-focus={focusName(connection.id, 'edit')}
            className={editClass}
            onClick={() => {
              if (busy) return;
              clearErrors();
              onEdit();
            }}
            disabled={!available}
            aria-disabled={busy}
          >
            {t('connections.edit')}
          </button>
          <RowMenu
            label={t('connections.more', { name: connection.name })}
            width={216}
            focusName={focusName(connection.id, 'more')}
            busy={busy}
            items={menu}
          />
        </div>
      </div>
      <ModelRows
        statuses={connection.model_status}
        opened={opened}
        onOpen={(model, open) => setOpened((current) => ({ ...current, [model]: open }))}
        action={available && connection.enabled ? recheckAction : undefined}
        focus={(model) => focusName(connection.id, rowControl(model))}
      />
      <CardOffer
        offer={offer}
        shown={available && connection.enabled}
        add={addOffered}
        onFailure={notAdded}
        disabled={busy}
        isNew={isNew}
      />
      <AddError failure={addError} />
      {confirm ? (
        <Confirmation
          kind={confirm}
          name={connection.name}
          busy={busy}
          onConfirm={() => void run(confirmAction)}
          onCancel={cancel}
        />
      ) : null}
      <CardSays status={refreshing ? 'connections.refreshingEfforts' : said} error={error} />
    </article>
  );
}
