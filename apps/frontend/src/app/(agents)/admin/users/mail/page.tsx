'use client';
// Mail to accounts: compose, then follow each message and its recipients, a
// page at a time. Cancelling a scheduled message is confirmed first.
import { useCallback, useEffect, useState } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import {
  MAIL_PAGE,
  RECIPIENT_PAGE,
  cancelMail,
  mailDetail,
  type MailEntry,
  type MailRecipient,
} from '@/lib/api/accountAdmin';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { useAdminView } from '../../adminKept';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { accountMail } from '../../reads/users';
import { DETAIL_COLUMN, PAGE_STACK, Notice } from '../../console';
import { useAdminRead } from '../../measurements/useAdminRead';
import { AdminRequired, dateTime, timeTitle } from '../../shared';
import { stateLabel } from '../options';
import { MailComposer } from './MailComposer';

/** What each status of a message is called. */
const MAIL_STATUSES = [
  { value: 'scheduled', label: 'adminAccounts.mail.status.scheduled' },
  { value: 'sending', label: 'adminAccounts.mail.status.sending' },
  { value: 'sent', label: 'adminAccounts.mail.status.sent' },
  { value: 'failed', label: 'adminAccounts.mail.status.failed' },
  { value: 'cancelled', label: 'adminAccounts.mail.status.cancelled' },
] as const satisfies readonly { value: MailEntry['status']; label: TranslationKey }[];

/** What each status of one recipient of a message is called. */
const RECIPIENT_STATUSES = [
  { value: 'pending', label: 'adminAccounts.mail.recipient.pending' },
  { value: 'sent', label: 'adminAccounts.mail.recipient.sent' },
  { value: 'failed', label: 'adminAccounts.mail.recipient.failed' },
  { value: 'skipped', label: 'adminAccounts.mail.recipient.skipped' },
] as const satisfies readonly { value: MailRecipient['status']; label: TranslationKey }[];

function Pager({
  offset,
  size,
  total,
  onOffset,
}: {
  offset: number;
  size: number;
  total: number;
  onOffset: (offset: number) => void;
}) {
  const t = useT();
  if (total <= size) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 pt-3 text-xs">
      <button
        className="ui-button ui-button-ghost"
        disabled={offset === 0}
        onClick={() => onOffset(Math.max(0, offset - size))}
      >
        {t('adminAccounts.previous')}
      </button>
      <span className="tabular-nums text-muted">
        {t('adminAccounts.mail.page', {
          from: offset + 1,
          to: Math.min(offset + size, total),
          total,
        })}
      </span>
      <button
        className="ui-button ui-button-ghost"
        disabled={offset + size >= total}
        onClick={() => onOffset(offset + size)}
      >
        {t('adminAccounts.next')}
      </button>
    </div>
  );
}

/** The recipients of one message, read again whenever `reload` changes. */
function Recipients({ id, reload }: { id: string; reload: number }) {
  const t = useT();
  const [rows, setRows] = useState<MailRecipient[] | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void mailDetail(id, offset, controller.signal)
      .then((detail) => {
        setRows(detail.recipients);
        setTotal(detail.total_recipients);
        setError(null);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [id, offset, reload]);
  if (error) return <Notice error>{error}</Notice>;
  if (!rows)
    return <p className="text-xs text-muted">{t('adminAccounts.mail.loadingRecipients')}</p>;
  return (
    <div className="mt-2">
      <ul className="text-xs leading-5">
        {rows.map((row) => (
          <li key={row.account_id} className="break-all py-0.5 text-foreground">
            {row.email} · {stateLabel(RECIPIENT_STATUSES, row.status, t)}
            {row.error ? ` (${row.error})` : ''}
          </li>
        ))}
      </ul>
      <Pager offset={offset} size={RECIPIENT_PAGE} total={total} onOffset={setOffset} />
    </div>
  );
}

/**
 * A message as the list shows it: its status in words. The status's code, which
 * decides what can still be done with the message, is kept as `statusCode`.
 */
function listed(entry: MailEntry, t: Translator) {
  return {
    ...entry,
    statusCode: entry.status,
    status: stateLabel(MAIL_STATUSES, entry.status, t),
  };
}

/** When a message was queued, or is to be sent, in the administrator's language. */
function entryTime(
  entry: Pick<MailEntry, 'created_at' | 'scheduled_at'>,
  t: Translator,
  locale: Locale,
): string {
  if (!entry.scheduled_at) return dateTime(entry.created_at, { locale });
  return t('adminAccounts.mail.for', { when: dateTime(entry.scheduled_at, { locale }) });
}

function MailList({ reload, onDenied }: { reload: number; onDenied: () => void }) {
  const { locale, t } = useLocale();
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const { data, error } = useAdminRead(useAdminView(accountMail, offset), reload + tick, onDenied);
  // Another page takes the place of the one on screen once it is read.
  const [latest, setLatest] = useState(data);
  if (data && data !== latest) setLatest(data);
  const page = data ?? latest;
  const entries = page?.broadcasts;
  const readAgain = () => {
    setCancelError(null);
    setTick((v) => v + 1);
  };
  const shown = entries?.map((entry) => listed(entry, t));
  return (
    <Section
      id="mail-messages"
      title={t('adminAccounts.mail.messages')}
      actions={
        <button className="ui-button ui-button-secondary" onClick={readAgain}>
          {t('adminAccounts.refresh')}
        </button>
      }
    >
      {error && (
        <Notice error>
          {error} {page && t('adminAccounts.previousRead')}
        </Notice>
      )}
      {cancelError && <Notice error>{cancelError}</Notice>}
      {entries?.length === 0 && <EmptyState>{t('adminAccounts.mail.none')}</EmptyState>}
      <ul>
        {shown?.map((entry) => (
          <li
            key={entry.id}
            className="border-b border-border/60 py-3 text-sm leading-5 first:pt-0 last:border-b-0"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
              <span className="break-all font-medium text-foreground">{entry.subject}</span>
              <span
                className="text-xs text-muted"
                title={timeTitle(entry.scheduled_at ?? entry.created_at, locale)}
              >
                {t(
                  entry.recipient_count === 1
                    ? 'adminAccounts.mail.entryOne'
                    : 'adminAccounts.mail.entry',
                  {
                    status: entry.status,
                    count: entry.recipient_count,
                    when: entryTime(entry, t, locale),
                  },
                )}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                className="ui-button ui-button-ghost"
                onClick={() => setOpen(open === entry.id ? null : entry.id)}
              >
                {open === entry.id
                  ? t('adminAccounts.mail.hideRecipients')
                  : t('adminAccounts.mail.showRecipients')}
              </button>
              {entry.statusCode === 'scheduled' && cancelling !== entry.id && (
                <button
                  className="ui-button ui-button-ghost"
                  onClick={() => setCancelling(entry.id)}
                >
                  {t('adminAccounts.mail.cancel')}
                </button>
              )}
            </div>
            <DisclosingSlot>
              {cancelling === entry.id && (
                <ConfirmInline
                  className="mt-3"
                  title={t(
                    entry.recipient_count === 1
                      ? 'adminAccounts.mail.cancelConfirmOne'
                      : 'adminAccounts.mail.cancelConfirm',
                    { count: entry.recipient_count },
                  )}
                  confirmLabel={t('adminAccounts.mail.cancelMessage')}
                  cancelLabel={t('adminAccounts.mail.keep')}
                  onConfirm={() =>
                    void cancelMail(entry.id)
                      .then(readAgain)
                      .catch((cause) => setCancelError(getErrorMessage(cause)))
                      .finally(() => setCancelling(null))
                  }
                  onCancel={() => setCancelling(null)}
                />
              )}
            </DisclosingSlot>
            <DisclosingSlot>
              {open === entry.id && <Recipients id={entry.id} reload={reload + tick} />}
            </DisclosingSlot>
          </li>
        ))}
      </ul>
      <Pager offset={offset} size={MAIL_PAGE} total={page?.total ?? 0} onOffset={setOffset} />
    </Section>
  );
}

export default function AccountMailPage() {
  const t = useT();
  const [reload, setReload] = useState(0);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired />;
  return (
    <div className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          back={<BackLink href="/admin/users">{t('adminAccounts.back')}</BackLink>}
          title={t('adminAccounts.tool.mail')}
          description={t('adminAccounts.mail.description')}
        />
        <AdminNavigation current="users" />
        <div className={`${DETAIL_COLUMN} max-w-4xl`}>
          <MailComposer onSent={() => setReload((v) => v + 1)} />
          <MailList reload={reload} onDenied={onDenied} />
        </div>
      </section>
    </div>
  );
}
