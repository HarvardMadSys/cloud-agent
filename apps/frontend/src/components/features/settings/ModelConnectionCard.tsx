'use client';

import { useId, useState, type ReactNode, type Ref } from 'react';
import { useT } from '@/components/providers';
import {
  addConnectionModel,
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

import { ConnectionMoreMenu } from './ConnectionMoreMenu';
import { canRecheck, RecheckButton, recheckFailure, type RecheckError } from './ModelRecheck';
import { ModelEffortList, ModelStatusList } from './ModelStatusList';
import { nearby, OfferedModels } from './OfferedModels';
import type { Operate } from './connectionOps';
import { ChevronIcon } from './icons';
import { ErrorText } from '@/components/ui/ErrorText';

// While an action on the card runs, its buttons are marked aria-disabled, not
// disabled: a browser takes focus from a disabled button, and one of them was
// just pressed. A press then does nothing. They look as disabled ones do.
const buttonClass =
  'ui-button ui-button-secondary min-h-11 aria-disabled:cursor-not-allowed aria-disabled:opacity-50';
/**
 * Delete cannot be undone, so it is in the More menu, in the error colour
 * (`ConnectionMoreMenu`), and so is the Confirm that sends it.
 */
const confirmDeleteClass =
  'ui-button ui-button-danger min-h-11 aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

/**
 * The card's actions in order, as always shown. A control's `data-focus` is
 * `<connection id>:<control>`; Refresh reasoning levels is `refresh`, under
 * Details.
 */
const ACTIONS = ['edit', 'toggle', 'more'];
const focusName = (id: string, control: string) => `${id}:${control}`;
/** An offered model's Add, as a control of the card. */
const addControl = (model: string) => `add:${model}`;
/** A model's Re-check, as a control of the card. */
const recheckControl = (model: string) => `recheck:${model}`;
/** A model's row, for focus once a control on it is gone. */
const rowControl = (model: string) => `model:${model}`;

/**
 * Where focus goes on the card of `id` once it is drawn: to the first of
 * `controls` that can take it, else to the card's first action that can. The
 * page tries them in order.
 */
export function cardFocus(id: string, ...controls: string[]): string[] {
  return [...controls, ...ACTIONS].map((control) => focusName(id, control));
}

/** Whether a refresh changed any model's declared levels; when they were read is not a change. */
function sameEfforts(before: ModelConnection, after: ModelConnection): boolean {
  const levels = (connection: ModelConnection) =>
    JSON.stringify(connection.model_status.map(({ model, efforts }) => [model, efforts]));
  return levels(before) === levels(after);
}

type CardError =
  | 'connections.error'
  | 'connections.refreshEffortsFailed'
  | 'connections.refreshEffortsUnreadable'
  | 'connections.refreshEffortsUnusable'
  | 'connections.refreshEffortsKeyRefused'
  | RecheckError;

/**
 * What a failed refresh says. When the provider's model list could not be
 * read, the server keeps the levels it had: neither "updated" nor "the same"
 * would be true. When it refused the key, trying again later cannot help, and
 * a new key is read when it is saved; nor can it when the list cannot be read
 * at this Base URL at all, and each retry would spend a check.
 */
function refreshFailure(cause: unknown): CardError {
  if (!(cause instanceof APIError)) return 'connections.refreshEffortsFailed';
  if (cause.code === KEY_REFUSED) return 'connections.refreshEffortsKeyRefused';
  if (cause.code === LISTING_UNUSABLE) return 'connections.refreshEffortsUnusable';
  if (cause.code === LISTING_UNAVAILABLE) return 'connections.refreshEffortsUnreadable';
  return 'connections.refreshEffortsFailed';
}

/** What a refresh found, and the version of the connection (`updated_at`) its answer is. */
export interface Refreshed {
  version: string;
  message:
    | 'connections.refreshEffortsChanged'
    | 'connections.refreshEffortsSame'
    | 'connections.refreshEffortsKept'
    | 'connections.refreshEffortsChangedKept'
    | 'connections.recheckDone';
}

/**
 * What a refresh says it found. When a model list the provider answered
 * before could not be read, what was last read from it was kept, levels or
 * none: "the same" would speak for a list that was not read, so the card says
 * it was kept, and that levels were updated when the list that was read
 * changed any. The model line joins every API's levels, so a level one API
 * no longer declares may not show there.
 */
function refreshMessage(before: ModelConnection, after: RefreshedConnection): Refreshed['message'] {
  const same = sameEfforts(before, after);
  if (after.kept_previous_efforts) {
    return same ? 'connections.refreshEffortsKept' : 'connections.refreshEffortsChangedKept';
  }
  return same ? 'connections.refreshEffortsSame' : 'connections.refreshEffortsChanged';
}

/** A card's offered models: only on a connection that is enabled and can be edited now. */
function CardOffer({
  offer,
  shown,
  add,
  disabled,
  isNew,
}: {
  offer?: KeptModelOffer;
  shown: boolean;
  add: (model: string) => Promise<ModelConnection | undefined>;
  disabled: boolean;
  isNew?: (model: string) => boolean;
}) {
  if (!offer || !shown) return null;
  return (
    <OfferedModels
      offer={offer}
      add={add}
      disabled={disabled}
      isNew={isNew}
      focusName={(model) => focusName(offer.connection_id, addControl(model))}
    />
  );
}

/**
 * What most owners need not read, behind Details and closed until opened:
 * each model's reasoning levels for each agent, and `refresh`, which reads
 * them again. The page keeps whether it is open, since it draws the card
 * anew for each version of the connection, a refresh's answer included.
 */
function CardDetails({
  statuses,
  open,
  onToggle,
  refresh,
}: {
  statuses: ModelConnection['model_status'];
  open: boolean;
  onToggle: () => void;
  refresh: ReactNode;
}) {
  const t = useT();
  const id = useId();
  return (
    <div className="mt-1">
      <button
        type="button"
        id={`${id}-toggle`}
        aria-expanded={open}
        aria-controls={id}
        onClick={onToggle}
        className="ui-focus-ring -mx-2 inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-secondary hover:bg-surface-hover hover:text-foreground"
      >
        <ChevronIcon
          className={`h-3.5 w-3.5 shrink-0 transition-transform ${open ? 'rotate-90' : ''}`}
        />
        {t('connections.details')}
      </button>
      {/* Drawn only while open, so a closed card lists each model once. */}
      <div id={id} role="group" aria-labelledby={`${id}-toggle`} hidden={!open}>
        {open ? (
          <>
            <ModelEffortList statuses={statuses} />
            <div className="mt-2">{refresh}</div>
          </>
        ) : null}
      </div>
    </div>
  );
}

export function ModelConnectionCard({
  connection,
  available,
  operate,
  refreshed,
  offer,
  isNew,
  details,
  onDetails,
  editRef,
  onEdit,
  onChange,
  onRefreshed,
  onRefocus,
  onDelete,
}: {
  connection: ModelConnection;
  available: boolean;
  operate: Operate;
  /** Kept by the page, which draws a new card for each version of the connection. */
  refreshed?: Refreshed | null;
  /** Models the provider keeps for this service that this connection could add. */
  offer?: KeptModelOffer;
  /** Whether an offered model is new (`newModels`), which marks it New. */
  isNew?: (model: string) => boolean;
  /** Whether Details is open, kept by the page through each new drawing of the card. */
  details: boolean;
  onDetails: (open: boolean) => void;
  /** Edit, which the page gives focus back to when the form it opened closes. */
  editRef?: Ref<HTMLButtonElement>;
  onEdit: () => void;
  onChange: (connection: ModelConnection) => void;
  onRefreshed: (refreshed: Refreshed | null) => void;
  /**
   * Gives focus, once the card is drawn, to the first of `controls` that can
   * take it: the control pressed went with the card its answer drew anew, or
   * with its confirmation.
   */
  onRefocus: (...controls: string[]) => void;
  onDelete: () => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<CardError | ''>('');
  const [confirm, setConfirm] = useState<'delete' | 'disable' | null>(null);
  // A refresh changes nothing visible when the provider declares the same
  // levels, so its answer is said, and so is the wait for it. The answer is
  // a new version of the connection, so its line outlives this card; it
  // describes that version only, and goes once the connection changes again.
  const [refreshing, setRefreshing] = useState(false);
  const [rechecking, setRechecking] = useState<string | null>(null);
  const said = refreshed?.version === connection.updated_at ? refreshed.message : null;

  async function run(
    action: () => Promise<void>,
    failure: (cause: unknown) => CardError = () => 'connections.error',
  ) {
    if (busy) return;
    setBusy(true);
    setError('');
    onRefreshed(null);
    try {
      await action();
    } catch (cause) {
      setError(failure(cause));
    } finally {
      setBusy(false);
    }
  }

  /** Re-read the provider's declared reasoning levels; nothing else changes. */
  async function refreshEfforts() {
    setRefreshing(true);
    try {
      const answer = await operate(connection.id, () =>
        refreshModelConnectionEfforts(connection.id),
      );
      if (!answer) return;
      onChange(answer);
      onRefreshed({ version: answer.updated_at, message: refreshMessage(connection, answer) });
      onRefocus('refresh');
    } finally {
      setRefreshing(false);
    }
  }

  /** Run one model's checks again with the saved key; the card is drawn anew for the answer. */
  async function recheck(model: string) {
    setRechecking(model);
    try {
      const answer = await operate(connection.id, () =>
        recheckConnectionModel(connection.id, model),
      );
      if (!answer) return;
      onChange(answer);
      // Said even when nothing visible changed: a check may still not finish.
      onRefreshed({ version: answer.updated_at, message: 'connections.recheckDone' });
      // A re-check that lets every agent use the model takes its button away:
      // focus goes to the model's row, which says what the check found.
      onRefocus(recheckControl(model), rowControl(model));
    } finally {
      setRechecking(null);
    }
  }

  /** A model's Re-check, on a row some agent cannot use, while the card can be edited. */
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

  /** A change whose answer applies only if nothing else touched the connection meanwhile. */
  async function change(changes: { enabled: boolean }) {
    const changed = await operate(connection.id, () =>
      updateModelConnection(connection.id, changes),
    );
    if (changed) onChange(changed);
  }

  /** Add one offered model, verified with the saved key; the card is drawn anew for the answer. */
  async function addOffered(model: string) {
    const changed = await operate(connection.id, () => addConnectionModel(connection.id, model));
    if (changed) onChange(changed);
    // Its Add goes with it: the next model offered takes focus, else one before.
    onRefocus(...nearby(offer?.models ?? [], model).map(addControl));
    return changed;
  }

  async function confirmAction() {
    if (confirm === 'delete') {
      await operate(connection.id, () => deleteModelConnection(connection.id));
      // Deleted is final whatever else was running: nothing can bring it back.
      onDelete();
    } else {
      await change({ enabled: false });
    }
    setConfirm(null);
    if (confirm !== 'delete') onRefocus('toggle');
  }

  /** Closes the confirmation, and gives focus back to the action that opened it. */
  function cancel() {
    if (busy) return;
    setConfirm(null);
    onRefocus(confirm === 'delete' ? 'more' : 'toggle');
  }

  const refresh = (
    <button
      type="button"
      data-focus={focusName(connection.id, 'refresh')}
      className={buttonClass}
      disabled={!available}
      aria-disabled={busy}
      title={t('connections.refreshEffortsHint')}
      onClick={() => void run(refreshEfforts, refreshFailure)}
    >
      {t(refreshing ? 'connections.refreshingEfforts' : 'connections.refreshEfforts')}
    </button>
  );

  return (
    <article className="min-w-0 rounded-xl border border-border p-4" aria-label={connection.name}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-sm font-semibold">{connection.name}</h3>
          <p className="mt-1 break-all text-xs text-secondary">{connection.base_url}</p>
          <p className="mt-1 text-xs text-muted">
            {t(connection.enabled ? 'connections.enabled' : 'connections.disabled')}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            ref={editRef}
            type="button"
            data-focus={focusName(connection.id, 'edit')}
            className={buttonClass}
            onClick={() => {
              if (!busy) onEdit();
            }}
            disabled={!available}
            aria-disabled={busy}
          >
            {t('connections.edit')}
          </button>
          <button
            type="button"
            data-focus={focusName(connection.id, 'toggle')}
            className={buttonClass}
            disabled={!available && !connection.enabled}
            aria-disabled={busy}
            onClick={() => {
              if (busy) return;
              if (connection.enabled) setConfirm('disable');
              else
                void run(async () => {
                  await change({ enabled: true });
                  onRefocus('toggle');
                });
            }}
          >
            {t(connection.enabled ? 'connections.disable' : 'connections.enable')}
          </button>
          <ConnectionMoreMenu
            name={connection.name}
            focus={focusName(connection.id, 'more')}
            busy={busy}
            onDelete={() => setConfirm('delete')}
          />
        </div>
      </div>
      <ModelStatusList
        statuses={connection.model_status}
        efforts={false}
        action={available && connection.enabled ? recheckAction : undefined}
        focus={(model) => focusName(connection.id, rowControl(model))}
      />
      <CardOffer
        offer={offer}
        shown={available && connection.enabled}
        add={addOffered}
        disabled={busy}
        isNew={isNew}
      />
      <CardDetails
        statuses={connection.model_status}
        open={details}
        onToggle={() => onDetails(!details)}
        refresh={refresh}
      />
      {confirm ? (
        <div
          role="group"
          aria-label={t('connections.confirm')}
          className={`mt-3 space-y-3 rounded-lg border p-3 ${
            confirm === 'delete' ? 'border-status-error/40' : 'border-border'
          }`}
        >
          <p className="text-sm">
            {t(confirm === 'delete' ? 'connections.confirmDelete' : 'connections.confirmDisable', {
              name: connection.name,
            })}
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              className={confirm === 'delete' ? confirmDeleteClass : buttonClass}
              aria-disabled={busy}
              onClick={() => void run(confirmAction)}
            >
              {t('connections.confirm')}
            </button>
            <button type="button" className={buttonClass} aria-disabled={busy} onClick={cancel}>
              {t('connections.cancel')}
            </button>
          </div>
        </div>
      ) : null}
      {said ? (
        <p role="status" className="mt-3 text-sm text-secondary">
          {t(said)}
        </p>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {t(error)}
        </ErrorText>
      ) : null}
    </article>
  );
}
