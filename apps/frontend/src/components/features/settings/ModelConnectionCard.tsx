'use client';

import { useState, type Ref } from 'react';
import { useT } from '@/components/providers';
import {
  addConnectionModel,
  deleteModelConnection,
  KEY_REFUSED,
  LISTING_UNAVAILABLE,
  LISTING_UNUSABLE,
  refreshModelConnectionEfforts,
  updateModelConnection,
  type KeptModelOffer,
  type ModelConnection,
  type RefreshedConnection,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';

import { ModelStatusList } from './ModelStatusList';
import { OfferedModels } from './OfferedModels';
import type { Operate } from './connectionOps';

const buttonClass = 'ui-button ui-button-secondary min-h-11';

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
  | 'connections.refreshEffortsKeyRefused';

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
    | 'connections.refreshEffortsChangedKept';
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
}: {
  offer?: KeptModelOffer;
  shown: boolean;
  add: (model: string) => Promise<ModelConnection | undefined>;
  disabled: boolean;
}) {
  if (!offer || !shown) return null;
  return <OfferedModels offer={offer} add={add} disabled={disabled} />;
}

export function ModelConnectionCard({
  connection,
  available,
  operate,
  refreshed,
  offer,
  editRef,
  onEdit,
  onChange,
  onRefreshed,
  onDelete,
}: {
  connection: ModelConnection;
  available: boolean;
  operate: Operate;
  /** Kept by the page, which draws a new card for each version of the connection. */
  refreshed?: Refreshed | null;
  /** Models the provider keeps for this service that this connection could add. */
  offer?: KeptModelOffer;
  /** Edit, which the page gives focus back to when the form it opened closes. */
  editRef?: Ref<HTMLButtonElement>;
  onEdit: () => void;
  onChange: (connection: ModelConnection) => void;
  onRefreshed: (refreshed: Refreshed | null) => void;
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
    } finally {
      setRefreshing(false);
    }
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
  }

  return (
    <article className="min-w-0 rounded-xl border border-border p-4" aria-label={connection.name}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-sm font-semibold">{connection.name}</h3>
          <p className="mt-1 break-all text-xs text-muted">{connection.base_url}</p>
          <p className="mt-1 text-xs text-muted">
            {t(connection.enabled ? 'connections.enabled' : 'connections.disabled')}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            ref={editRef}
            type="button"
            className={buttonClass}
            onClick={onEdit}
            disabled={busy || !available}
          >
            {t('connections.edit')}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={busy || (!available && !connection.enabled)}
            onClick={() => {
              if (connection.enabled) setConfirm('disable');
              else void run(() => change({ enabled: true }));
            }}
          >
            {t(connection.enabled ? 'connections.disable' : 'connections.enable')}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={busy || !available}
            title={t('connections.refreshEffortsHint')}
            onClick={() => void run(refreshEfforts, refreshFailure)}
          >
            {t(refreshing ? 'connections.refreshingEfforts' : 'connections.refreshEfforts')}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={busy}
            onClick={() => setConfirm('delete')}
          >
            {t('connections.delete')}
          </button>
        </div>
      </div>
      <ModelStatusList statuses={connection.model_status} />
      <CardOffer
        offer={offer}
        shown={available && connection.enabled}
        add={addOffered}
        disabled={busy}
      />
      {confirm ? (
        <div
          role="group"
          aria-label={t('connections.confirm')}
          className="mt-3 space-y-3 rounded-lg border border-border p-3"
        >
          <p className="text-sm">
            {t(confirm === 'delete' ? 'connections.confirmDelete' : 'connections.confirmDisable', {
              name: connection.name,
            })}
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              onClick={() => void run(confirmAction)}
            >
              {t('connections.confirm')}
            </button>
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              onClick={() => setConfirm(null)}
            >
              {t('connections.cancel')}
            </button>
          </div>
        </div>
      ) : null}
      {said ? (
        <p role="status" className="mt-3 text-sm text-muted">
          {t(said)}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="mt-3 text-sm text-status-error">
          {t(error)}
        </p>
      ) : null}
    </article>
  );
}
