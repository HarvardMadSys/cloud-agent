'use client';

import { Disclosing } from '@/components/ui/Disclosing';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useId, useState, type ReactNode } from 'react';

import { ModelStatusList } from '@/components/features/settings/ModelStatusList';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import {
  deleteOperatorModelConnection,
  refreshOperatorModels,
  updateOperatorModelConnection,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { ErrorText } from '@/components/ui/ErrorText';

import { dateTime, timeTitle } from '../shared';
import { ProvidedModelNotes } from './ProvidedModelNotes';
import { ProvidedModelUsage } from './ProvidedModelUsage';
import { isAccessDenied, pricesText, providedFailure } from './providedModelsForm';

const buttonClass = 'ui-button ui-button-secondary';

/** Read from the server only once it is opened; closing it keeps what it showed. */
function ReadOnceOpened({
  show,
  hide,
  children,
}: {
  show: string;
  hide: string;
  children: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  return (
    <Disclosing open={open} className="mt-3 border-t border-border pt-2">
      <button
        type="button"
        className="ui-focus-ring inline-flex min-h-9 items-center gap-1.5 rounded text-sm font-medium text-accent hover:underline"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setVisited(true);
          setOpen((value) => !value);
        }}
      >
        <DisclosureChevron open={open} className="text-muted" />
        {open ? hide : show}
      </button>
      <div id={id} data-disclosure-body="" hidden={!open}>
        {visited ? children : null}
      </div>
    </Disclosing>
  );
}

function CardActions({
  connection,
  held,
  blockedId,
  refreshBlocked,
  refreshing,
  onEdit,
  onToggle,
  onRefresh,
  onDelete,
}: {
  connection: OperatorModelConnection;
  /** Working, or a form is open. */
  held: boolean;
  blockedId: string;
  refreshBlocked: boolean;
  refreshing: boolean;
  onEdit: () => void;
  onToggle: () => void;
  onRefresh: () => void;
  onDelete: () => void;
}) {
  const t = useT();
  return (
    <div className="flex flex-wrap gap-2">
      <button type="button" className={buttonClass} onClick={onEdit} disabled={held}>
        {t('connections.edit')}
      </button>
      <button
        type="button"
        className={buttonClass}
        disabled={held || blockedId !== ''}
        aria-describedby={blockedId || undefined}
        onClick={onToggle}
      >
        {t(connection.enabled ? 'connections.disable' : 'connections.enable')}
      </button>
      <button
        type="button"
        className={buttonClass}
        disabled={held || refreshBlocked}
        aria-busy={refreshing || undefined}
        onClick={onRefresh}
      >
        {t('adminModels.card.refresh')}
      </button>
      <button type="button" className={buttonClass} disabled={held} onClick={onDelete}>
        {t('connections.delete')}
      </button>
    </div>
  );
}

function ConfirmPanel({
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
    <div
      role="group"
      aria-label={t('connections.confirm')}
      className="mt-3 space-y-3 rounded-lg border border-border p-3"
    >
      <p className="text-sm">
        {t(
          kind === 'delete' ? 'adminModels.card.confirmDelete' : 'adminModels.card.confirmDisable',
          {
            name,
          },
        )}
      </p>
      <div className="flex gap-2">
        {/* Both stop agent processes for every account: the red button names what it does. */}
        <button
          type="button"
          className="ui-button ui-button-danger"
          disabled={busy}
          onClick={onConfirm}
        >
          {t(kind === 'delete' ? 'adminModels.card.delete' : 'adminModels.card.disable', { name })}
        </button>
        <button type="button" className={buttonClass} disabled={busy} onClick={onCancel}>
          {t('connections.cancel')}
        </button>
      </div>
    </div>
  );
}

function ListedModels({ connection }: { connection: OperatorModelConnection }) {
  const t = useT();
  const unpriced = connection.models.filter((model) => !Object.hasOwn(connection.prices, model));
  return (
    <>
      <p className="mt-3 text-xs leading-5 text-secondary">{t('adminModels.card.modelsFromKey')}</p>
      <ModelStatusList
        statuses={connection.model_status}
        notUsable={t('adminModels.card.notUsable')}
        detail={(model) =>
          pricesText(connection.prices[model], t) ?? t('adminModels.card.noListedPrice')
        }
      />
      {unpriced.length ? (
        <p className="mt-2 text-xs leading-5 text-secondary">
          {t('adminModels.card.unpricedNote', { models: unpriced.join(', ') })}
        </p>
      ) : null}
    </>
  );
}

/**
 * The models are read-only here because they are the key's. Disabling or deleting the connection
 * stops the agent processes running on it, for every account.
 */
export function ProvidedConnectionCard({
  connection,
  featureOff,
  locked,
  onEdit,
  onChange,
  onDelete,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  featureOff: boolean;
  locked: boolean;
  onEdit: () => void;
  onChange: (connection: OperatorModelConnection) => void;
  onDelete: () => void;
  onAccessDenied?: (cause: unknown) => void;
}) {
  const { locale, t } = useLocale();
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<'delete' | 'disable' | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const blockedBy = !connection.enabled && featureOff ? t('adminModels.card.enableFeatureOff') : '';
  const refusedSince = connection.key_refused_at
    ? dateTime(connection.key_refused_at, { locale })
    : '';
  const keyRefused = refusedSince ? t('adminModels.card.keyRefused', { since: refusedSince }) : '';

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await action();
      setConfirm(null);
    } catch (cause) {
      if (isAccessDenied(cause)) onAccessDenied?.(cause);
      setError(providedFailure(cause, t));
    } finally {
      setBusy(false);
    }
  }

  const setEnabled = (enabled: boolean) =>
    run(async () => onChange(await updateOperatorModelConnection(connection.id, { enabled })));

  const remove = () =>
    run(async () => {
      await deleteOperatorModelConnection(connection.id);
      onDelete();
    });
  const confirmed = () => (confirm === 'delete' ? remove() : setEnabled(false));

  const refresh = () => {
    setRefreshing(true);
    return run(async () => onChange(await refreshOperatorModels(connection.id))).finally(() =>
      setRefreshing(false),
    );
  };

  return (
    <article className="min-w-0 py-4" aria-label={connection.name}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-sm font-semibold">{connection.name}</h3>
          <p className="mt-1 break-all text-xs text-secondary">{connection.base_url}</p>
          <p className="mt-1 text-xs text-muted">
            {t(connection.enabled ? 'connections.enabled' : 'connections.disabled')}
          </p>
        </div>
        <CardActions
          connection={connection}
          held={busy || locked}
          blockedId={blockedBy ? `${id}-blocked` : ''}
          refreshBlocked={featureOff}
          refreshing={refreshing}
          onEdit={onEdit}
          onToggle={() => {
            if (connection.enabled) setConfirm('disable');
            else void setEnabled(true);
          }}
          onRefresh={() => void refresh()}
          onDelete={() => setConfirm('delete')}
        />
      </div>
      {blockedBy ? (
        <p id={`${id}-blocked`} className="mt-2 text-xs leading-5 text-status-warning">
          {blockedBy}
        </p>
      ) : null}
      {keyRefused ? (
        <p
          role="alert"
          className="mt-2 text-sm leading-6 text-status-warning"
          title={timeTitle(connection.key_refused_at, locale)}
        >
          {keyRefused}
        </p>
      ) : null}
      <div role="status" aria-live="polite">
        {busy ? (
          <p className="mt-2 text-sm text-secondary">
            {t(refreshing ? 'adminModels.card.refreshing' : 'connections.busy')}
          </p>
        ) : null}
      </div>
      {confirm ? (
        <ConfirmPanel
          kind={confirm}
          name={connection.name}
          busy={busy}
          onConfirm={() => void confirmed()}
          onCancel={() => setConfirm(null)}
        />
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {error}
        </ErrorText>
      ) : null}
      <ListedModels connection={connection} />
      <ReadOnceOpened show={t('adminModels.notes.show')} hide={t('adminModels.notes.hide')}>
        {/* A new model list starts the form again from what is saved. */}
        <ProvidedModelNotes
          key={connection.models.join('\n')}
          connection={connection}
          locked={busy || locked}
          onChange={onChange}
          onAccessDenied={onAccessDenied}
        />
      </ReadOnceOpened>
      <ReadOnceOpened show={t('adminModels.usage.showSection')} hide={t('adminModels.usage.hide')}>
        <ProvidedModelUsage connection={connection} onAccessDenied={onAccessDenied} />
      </ReadOnceOpened>
    </article>
  );
}
