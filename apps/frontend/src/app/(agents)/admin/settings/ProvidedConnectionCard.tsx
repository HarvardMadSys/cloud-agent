'use client';

import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useId, useState, type ReactNode } from 'react';

import { ModelStatusList } from '@/components/features/settings/ModelStatusList';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { ConfirmInline } from '@/components/ui/ConfirmInline';
import {
  deleteOperatorModelConnection,
  refreshOperatorModels,
  updateOperatorModelConnection,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { useAction } from '@/lib/useAction';
import { ErrorText } from '@/components/ui/ErrorText';

import { HeadingAbout } from '../console';
import { dateTime, timeTitle } from '../shared';
import { ProvidedModelNotes } from './ProvidedModelNotes';
import { ProvidedModelUsage } from './ProvidedModelUsage';
import { isAccessDenied, pricesText, providedFailure } from './providedModelsForm';

const buttonClass = 'ui-button ui-button-secondary';

/** What the card is doing: reading the provider's models, or anything else. */
type Working = 'refresh' | 'change';

/** Read from the server only once it is opened; closing it keeps what it showed. */
function ReadOnceOpened({
  show,
  hide,
  about,
  children,
}: {
  show: string;
  hide: string;
  about?: string;
  children: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  return (
    <Disclosing open={open} className="mt-3 border-t border-border pt-2">
      <HeadingAbout name={show} about={about}>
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
      </HeadingAbout>
      <div id={id} data-disclosure-body="" hidden={!open}>
        {visited ? children : null}
      </div>
    </Disclosing>
  );
}

function CardActions({
  connection,
  busy,
  locked,
  blockedId,
  refreshBlocked,
  onEdit,
  onToggle,
  onRefresh,
  onDelete,
}: {
  connection: OperatorModelConnection;
  busy: Working | boolean;
  /** A form is open. */
  locked: boolean;
  blockedId: string;
  refreshBlocked: boolean;
  onEdit: () => void;
  onToggle: () => void;
  onRefresh: () => void;
  onDelete: () => void;
}) {
  const t = useT();
  const held = busy !== false;
  return (
    <div className="flex flex-wrap gap-2">
      <button type="button" className={buttonClass} onClick={onEdit} disabled={held || locked}>
        {t('connections.edit')}
      </button>
      <button
        type="button"
        className={`${buttonClass} ui-button-held`}
        disabled={locked || blockedId !== ''}
        aria-disabled={held}
        aria-describedby={blockedId || undefined}
        onClick={onToggle}
      >
        {t(connection.enabled ? 'connections.disable' : 'connections.enable')}
      </button>
      <button
        type="button"
        className={`${buttonClass} ui-button-held`}
        disabled={locked || refreshBlocked}
        aria-disabled={held}
        aria-busy={busy === 'refresh' || undefined}
        onClick={onRefresh}
      >
        {t('adminModels.card.refresh')}
      </button>
      <button type="button" className={buttonClass} disabled={held || locked} onClick={onDelete}>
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
    // Both stop agent processes for every account: the red button names what it does.
    <ConfirmInline
      className="mt-3 border-t border-border/60 pt-3"
      title={t(
        kind === 'delete' ? 'adminModels.card.confirmDelete' : 'adminModels.card.confirmDisable',
        { name },
      )}
      confirmLabel={t(kind === 'delete' ? 'adminModels.card.delete' : 'adminModels.card.disable', {
        name,
      })}
      cancelLabel={t('connections.cancel')}
      busy={busy}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  );
}

function ListedModels({ connection }: { connection: OperatorModelConnection }) {
  const t = useT();
  return (
    <ModelStatusList
      statuses={connection.model_status}
      notUsable={t('adminModels.card.notUsable')}
      detail={(model) =>
        pricesText(connection.prices[model], t) ?? t('adminModels.card.noListedPrice')
      }
    />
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
  const { busy, error, run } = useAction<Working>((cause) => providedFailure(cause, t));
  const [confirm, setConfirm] = useState<'delete' | 'disable' | null>(null);
  const blockedBy = !connection.enabled && featureOff ? t('adminModels.card.enableFeatureOff') : '';
  const refusedSince = connection.key_refused_at
    ? dateTime(connection.key_refused_at, { locale })
    : '';
  const keyRefused = refusedSince ? t('adminModels.card.keyRefused', { since: refusedSince }) : '';

  const send = (action: () => Promise<void>, kind: Working = 'change') =>
    run(async () => {
      try {
        await action();
        setConfirm(null);
      } catch (cause) {
        if (isAccessDenied(cause)) onAccessDenied?.(cause);
        throw cause;
      }
    }, kind);

  const setEnabled = (enabled: boolean) =>
    send(async () => onChange(await updateOperatorModelConnection(connection.id, { enabled })));

  const remove = () =>
    send(async () => {
      await deleteOperatorModelConnection(connection.id);
      onDelete();
    });
  const confirmed = () => (confirm === 'delete' ? remove() : setEnabled(false));

  const refresh = () =>
    send(async () => onChange(await refreshOperatorModels(connection.id)), 'refresh');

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
          busy={busy}
          locked={locked}
          blockedId={blockedBy ? `${id}-blocked` : ''}
          refreshBlocked={featureOff}
          onEdit={onEdit}
          onToggle={() => {
            if (busy) return;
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
            {t(busy === 'refresh' ? 'adminModels.card.refreshing' : 'connections.busy')}
          </p>
        ) : null}
      </div>
      <DisclosingSlot>
        {confirm ? (
          <ConfirmPanel
            kind={confirm}
            name={connection.name}
            busy={busy !== false}
            onConfirm={() => void confirmed()}
            onCancel={() => setConfirm(null)}
          />
        ) : null}
      </DisclosingSlot>
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {error}
        </ErrorText>
      ) : null}
      <ListedModels connection={connection} />
      <ReadOnceOpened
        show={t('adminModels.notes.show')}
        hide={t('adminModels.notes.hide')}
        about={t('adminModels.notes.intro')}
      >
        {/* A new model list starts the form again from what is saved. */}
        <ProvidedModelNotes
          key={connection.models.join('\n')}
          connection={connection}
          locked={busy !== false || locked}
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
