'use client';

import { useState } from 'react';

import { dateTime, timeTitle } from '@/components/features/admin/dates';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ErrorText } from '@/components/ui/ErrorText';
import { RowMenu } from '@/components/ui/RowMenu';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import {
  deleteOperatorModelConnection,
  refreshOperatorModels,
  updateOperatorModelConnection,
  type OperatorModelConnection,
  type OperatorModelUsage,
} from '@/lib/api/adminOperatorModels';
import type { Translator } from '@/lib/i18n/translate';
import { formatUsd } from '@/lib/money';
import { useAction } from '@/lib/useAction';

import { useAdminView } from '../adminKept';
import { connectionUsage } from '../reads/models';
import { number } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { isAccessDenied, leavesOut, providedFailure, usageTotals, utcDay } from './connectionForm';
import { ModelTable, ModelTableOutline } from './ModelTable';
import { NotesDialog } from './NotesDialog';
import { UsageDialog } from './UsageDialog';

/** What the section is doing: reading the provider's models, or anything else. */
type Working = 'refresh' | 'change';

const LINE = 'flex flex-wrap items-start gap-x-4 gap-y-1 pb-2.5 pt-1.5 text-sm leading-5';

export function ConnectionOutline() {
  return (
    <div className="space-y-9">
      {[3, 1].map((models) => (
        <div key={models}>
          <div className="flex min-h-8 items-center border-b border-border pb-2 [box-sizing:content-box]">
            <Bone className="h-3 w-28" />
          </div>
          <div className="pt-2">
            <div className={LINE}>
              <Bone className="h-2.5 w-8" />
              <Bone className="h-2.5 w-52 max-w-full" />
              <span className="flex min-h-5 min-w-44 items-center">
                <Bone className="h-2.5 w-56" />
              </span>
            </div>
            <ModelTableOutline rows={models} />
          </div>
        </div>
      ))}
    </div>
  );
}

/** What a week of requests cost, or how many there were where no price is listed. */
function weekText(
  usage: OperatorModelUsage,
  connection: OperatorModelConnection,
  t: Translator,
): string {
  const { requests, cost } = usageTotals(usage);
  // The rest of the rows were not sent.
  const { truncated } = usage;
  if (Object.keys(connection.prices).length === 0) {
    return t(truncated ? 'adminModels.card.weekRequestsMore' : 'adminModels.card.weekRequests', {
      count: number(requests),
    });
  }
  const text = t(truncated ? 'adminModels.card.weekCostMore' : 'adminModels.card.weekCost', {
    cost: formatUsd(cost),
  });
  return leavesOut(usage, connection.prices)
    ? t('adminModels.card.weekPricedOnly', { text })
    : text;
}

function WeekCost({
  connection,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const view = useAdminView(connectionUsage, connection.id, utcDay(6), utcDay());
  const { data, error } = useAdminRead(view, 0, onAccessDenied);
  if (data) return <span className="tabular-nums">{weekText(data, connection, t)}</span>;
  if (error) return <span className="text-muted">{t('adminModels.card.weekUnread')}</span>;
  return <Bone className="h-2.5 w-56" />;
}

function useConnectionActions({
  connection,
  onChange,
  onDelete,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onChange: (connection: OperatorModelConnection) => void;
  onDelete: () => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const { busy, error, run, clear } = useAction<Working>((cause) => providedFailure(cause, t));
  const [asked, setAsked] = useState<'delete' | 'off' | null>(null);

  const send = (action: () => Promise<void>, kind: Working = 'change') =>
    run(async () => {
      try {
        await action();
        setAsked(null);
      } catch (cause) {
        if (isAccessDenied(cause)) onAccessDenied();
        throw cause;
      }
    }, kind);
  const setEnabled = async (enabled: boolean) =>
    onChange(await updateOperatorModelConnection(connection.id, { enabled }));
  const remove = async () => {
    await deleteOperatorModelConnection(connection.id);
    onDelete();
  };

  return {
    busy,
    error,
    /** What is being asked first, since it stops agent processes for every account. */
    asked,
    ask: (question: 'delete' | 'off' | null) => {
      clear();
      setAsked(question);
    },
    turnOn: () => void send(() => setEnabled(true)),
    refresh: () =>
      void send(async () => onChange(await refreshOperatorModels(connection.id)), 'refresh'),
    confirm: () => void send(asked === 'delete' ? remove : () => setEnabled(false)),
  };
}

/** On or off, where it is, and what it was used for, which gives way to what is being done. */
function StateLine({
  connection,
  busy,
  usageOpened,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  busy: Working | boolean;
  /** How often the usage dialog was open: it reads the same week, so the line follows it. */
  usageOpened: number;
  onAccessDenied: () => void;
}) {
  const t = useT();
  return (
    <div className={LINE}>
      <StatusText tone={connection.enabled ? 'success' : 'neutral'}>
        {t(connection.enabled ? 'adminModels.card.on' : 'adminModels.card.off')}
      </StatusText>
      <span className="min-w-0 break-all font-mono text-[13px] text-secondary">
        {connection.base_url}
      </span>
      <span className="flex min-h-5 min-w-44 items-center text-secondary">
        <span role="status">
          {busy ? t(busy === 'refresh' ? 'adminModels.card.refreshing' : 'connections.busy') : null}
        </span>
        {busy ? null : (
          <WeekCost key={usageOpened} connection={connection} onAccessDenied={onAccessDenied} />
        )}
      </span>
    </div>
  );
}

/**
 * One connection. Its models are read-only here because they are the key's. Turning it off or
 * deleting it stops the agent processes running on it, for every account.
 */
export function ConnectionSection({
  connection,
  featureOff,
  onEdit,
  onChange,
  onDelete,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  featureOff: boolean;
  onEdit: () => void;
  onChange: (connection: OperatorModelConnection) => void;
  onDelete: () => void;
  onAccessDenied: () => void;
}) {
  const { locale, t } = useLocale();
  const { name, enabled, key_refused_at: refusedAt } = connection;
  const actions = useConnectionActions({ connection, onChange, onDelete, onAccessDenied });
  const [open, setOpen] = useState<'usage' | 'notes' | null>(null);
  const [usageOpened, setUsageOpened] = useState(0);
  const [saved, setSaved] = useState(false);
  const blocked = featureOff && !enabled;
  const { asked } = actions;
  const items = [
    { label: t('connections.edit'), onSelect: onEdit },
    { label: t('adminModels.card.refresh'), onSelect: actions.refresh, disabled: featureOff },
    { label: t('adminModels.notes.title'), onSelect: () => setOpen('notes') },
    {
      label: t(enabled ? 'adminModels.card.turnOff' : 'adminModels.card.turnOn'),
      onSelect: enabled ? () => actions.ask('off') : actions.turnOn,
      disabled: blocked,
      title: blocked ? t('adminModels.card.enableFeatureOff') : undefined,
    },
    {
      label: t('connections.delete'),
      onSelect: () => actions.ask('delete'),
      destructive: true,
      separated: true,
    },
  ];

  return (
    <Section
      title={<span className="break-words">{name}</span>}
      actions={
        <>
          <Button
            look="ghost"
            size="sm"
            aria-label={t('adminModels.usage.of', { name })}
            onClick={() => setOpen('usage')}
            className="px-2.5 [@media(pointer:fine)]:min-h-7"
          >
            {t('adminModels.usage.title')}
          </Button>
          <RowMenu
            label={t('adminModels.card.actions', { name })}
            items={items}
            width={200}
            busy={actions.busy !== false}
          />
        </>
      }
    >
      <StateLine
        connection={connection}
        busy={actions.busy}
        usageOpened={usageOpened}
        onAccessDenied={onAccessDenied}
      />
      {refusedAt ? (
        <p
          role="alert"
          className="pb-2.5 text-sm leading-6 text-status-warning"
          title={timeTitle(refusedAt, locale)}
        >
          {t('adminModels.card.keyRefused', { since: dateTime(refusedAt, { locale }) })}
        </p>
      ) : null}
      {actions.error && !asked ? (
        <ErrorText role="alert" className="pb-2.5 text-sm">
          {actions.error}
        </ErrorText>
      ) : null}
      <p role="status" className="sr-only">
        {saved ? t('adminModels.notes.saved') : ''}
      </p>
      <ModelTable connection={connection} onChange={onChange} onAccessDenied={onAccessDenied} />
      {asked ? (
        <ConfirmDialog
          danger
          title={t(`adminModels.card.${asked}Title`, { name })}
          confirmLabel={t(asked === 'delete' ? 'connections.delete' : 'adminModels.card.turnOff')}
          cancelLabel={t('connections.cancel')}
          busy={actions.busy !== false}
          error={actions.error}
          onCancel={() => actions.ask(null)}
          onConfirm={actions.confirm}
        >
          <p>{t(`adminModels.card.${asked}Text`)}</p>
        </ConfirmDialog>
      ) : null}
      {open === 'usage' ? (
        <UsageDialog
          connection={connection}
          onClose={() => {
            setOpen(null);
            setUsageOpened((times) => times + 1);
          }}
          onAccessDenied={onAccessDenied}
        />
      ) : null}
      {open === 'notes' ? (
        <NotesDialog
          connection={connection}
          onSaved={(answer) => {
            onChange(answer);
            setOpen(null);
            setSaved(true);
          }}
          onClose={() => setOpen(null)}
          onAccessDenied={onAccessDenied}
        />
      ) : null}
    </Section>
  );
}
