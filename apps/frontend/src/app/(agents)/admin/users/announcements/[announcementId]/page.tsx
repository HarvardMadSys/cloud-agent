'use client';
// Admin → Users → Announcements → one message: when it went or goes, to whom, and what became of it
// at each address. One that has not gone yet can be cancelled, which is asked once.
import { useParams } from 'next/navigation';
import { useCallback, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { ListArea } from '@/components/features/admin/list/ListHead';
import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { ListWordsProvider } from '@/components/features/admin/list/listWords';
import { useLocale } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { BackLink } from '@/components/ui/BackLink';
import { EmptyState } from '@/components/ui/EmptyState';
import { Fact, Facts } from '@/components/ui/Facts';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { Section } from '@/components/ui/Section';
import { useConfirm } from '@/components/ui/useConfirm';
import {
  RECIPIENT_PAGE,
  cancelMail,
  type MailDetail,
  type MailEntry,
  type MailRecipient,
} from '@/lib/api/accountAdmin';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { AccountName, useAccounts, useShownNames } from '../../../accountNames';
import { AdminPage } from '../../../AdminPage';
import { useAdminView } from '../../../adminKept';
import { DETAIL_COLUMN, DetailLines, Notice } from '../../../console';
import { ReadNotice } from '../../../ReadNotice';
import { accountMail, mailMessage } from '../../../reads/users';
import { GroupOutline, Outlined } from '../../../outlines';
import { AdminRequired, Time } from '../../../shared';
import { useAdminRead } from '../../../useAdminRead';
import { useUsersListWords } from '../../listWords';
import { OffsetPager } from '../../OffsetPager';
import { audience, FailedCount, MailState, RecipientState } from '../describe';
import { MailFrame } from '../MailFrame';

/** The time it goes out, went out or was to go out. */
function TimeFact({ entry }: { entry: MailEntry }) {
  const { locale, t } = useLocale();
  if (entry.sent_at)
    return (
      <Fact label={t('adminAccounts.mail.sentAt')}>
        <Time value={entry.sent_at} locale={locale} />
      </Fact>
    );
  if (!entry.scheduled_at)
    return (
      <Fact label={t('adminAccounts.mail.sentAt')} tone="muted">
        {t(entry.status === 'cancelled' ? 'adminAccounts.mail.never' : 'adminAccounts.mail.notYet')}
      </Fact>
    );
  return (
    <Fact
      label={t(
        entry.status === 'cancelled' ? 'adminAccounts.mail.wasDue' : 'adminAccounts.mail.goesOut',
      )}
    >
      <Time value={entry.scheduled_at} locale={locale} />
    </Fact>
  );
}

/** What became of it, so that the parts add up to everybody it was written to. */
function OutcomeFact({ entry }: { entry: MailEntry }) {
  const { t } = useLocale();
  const { status, sent_count: sent, recipient_count: count } = entry;
  const { failed_count: failed = 0, skipped_count: skipped = 0, erased_count: erased = 0 } = entry;
  const label = t('adminAccounts.mail.accepted');
  const without: Partial<Record<MailEntry['status'], TranslationKey>> = {
    cancelled: 'adminAccounts.mail.never',
    scheduled: 'adminAccounts.mail.notYet',
  };
  const reason = without[status] ?? (sent === undefined ? 'adminAccounts.mail.unread' : null);
  if (reason)
    return (
      <Fact label={label} tone="muted">
        {t(reason)}
      </Fact>
    );
  const accepted = sent ?? 0;
  const rest: [TranslationKey, number][] = [
    ['adminAccounts.mail.failedCount', failed],
    ['adminAccounts.mail.skippedCount', skipped],
    ['adminAccounts.mail.erasedCount', erased],
    [
      'adminAccounts.mail.pendingCount',
      status === 'sending' ? count - accepted - failed - skipped - erased : 0,
    ],
  ];
  return (
    <Fact
      label={
        <>
          {label} <About name={label}>{t('adminAccounts.mail.acceptedAbout')}</About>
        </>
      }
    >
      {t('adminAccounts.mail.acceptedOf', { sent: accepted, count })}
      {rest
        .filter(([, some]) => some > 0)
        .map(([key, some]) => (
          <span key={key} className="block text-xs leading-5 text-secondary">
            {t(key, { count: some })}
          </span>
        ))}
    </Fact>
  );
}

/** The mail as everybody gets it. */
function Text({ detail }: { detail: MailDetail }) {
  const { t } = useLocale();
  return (
    <Section id="mail-text" title={t('adminAccounts.mail.message')}>
      <MailFrame subject={detail.broadcast.subject} html={detail.html ?? null}>
        {t('adminAccounts.mail.unread')}
      </MailFrame>
    </Section>
  );
}

function MessageFacts({ entry }: { entry: MailEntry }) {
  const { locale, t } = useLocale();
  return (
    <Facts look="columns" label={t('adminAccounts.mail.message')}>
      <TimeFact entry={entry} />
      <Fact label={t('adminAccounts.mail.to')}>
        {t('adminAccounts.mail.toCount', {
          who: audience(entry, t, locale),
          count: entry.recipient_count,
        })}
      </Fact>
      <OutcomeFact entry={entry} />
      <Fact label={t('adminAccounts.mail.by')}>
        {entry.created_by.startsWith('admin:') ? (
          <AccountName id={entry.created_by} localized stacked />
        ) : (
          entry.created_by
        )}
      </Fact>
      <Fact label={t('adminAccounts.mail.written')}>
        <Time value={entry.created_at} locale={locale} />
      </Fact>
    </Facts>
  );
}

const keyOf = (row: MailRecipient) => row.account_id;

function columnsOf(
  t: Translator,
  shownAs: ReturnType<typeof useShownNames>,
  accountOf: ReturnType<typeof useAccounts>,
  cancelled: boolean,
): ListColumn<MailRecipient>[] {
  return [
    {
      key: 'person',
      label: t('adminAccounts.mail.person'),
      cell: (row) => {
        const [name] = shownAs(row.account_id);
        const second = () => {
          if (accountOf(row.account_id) === null) return t('adminAccounts.missingTitle');
          if (name === undefined) return '\u00a0';
          return name === row.email ? t('adminAccounts.unnamed') : row.email;
        };
        return (
          <>
            <AccountName id={row.account_id} label={name ?? row.email} localized />
            {/* Under a name, the address it went to, which the account may have changed since. The
                line is there before the names are read, so that none of the rows moves. */}
            <RowLine className="pl-[26px]">{second()}</RowLine>
          </>
        );
      },
      bones: ['w-28', 'w-36'],
    },
    {
      key: 'state',
      label: t('adminAccounts.mail.state'),
      end: true,
      width: 'w-[44%]',
      cell: (row) => (
        <>
          <RecipientState row={row} cancelled={cancelled} />
          {row.error && <RowLine className="text-status-error">{row.error}</RowLine>}
        </>
      ),
    },
  ];
}

function People({
  rows,
  entry,
  total,
  offset,
  onMove,
  loading,
  error,
  onRetry,
}: {
  rows: MailRecipient[] | null;
  entry: MailEntry;
  total: number;
  offset: number;
  onMove: (offset: number) => void;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}) {
  const { t } = useLocale();
  const people = (rows ?? []).map(keyOf);
  const shownAs = useShownNames(people);
  const accountOf = useAccounts(people);
  const cancelled = entry.status === 'cancelled';
  const columns = useMemo(
    () => columnsOf(t, shownAs, accountOf, cancelled),
    [t, shownAs, accountOf, cancelled],
  );
  return (
    <Section
      id="mail-people"
      title={t('adminAccounts.mail.people')}
      actions={<FailedCount entry={entry} />}
    >
      <ListArea>
        <ListTable
          name="admin:announcement-people"
          label={t('adminAccounts.mail.people')}
          what={t('adminAccounts.mail.whatPeople')}
          columns={columns}
          rowKey={keyOf}
          rows={rows}
          loading={loading}
          error={error}
          onRetry={onRetry}
          empty={<p>{t('adminAccounts.mail.noPeople')}</p>}
        />
        <OffsetPager
          offset={offset}
          size={RECIPIENT_PAGE}
          total={total}
          busy={loading && rows === null}
          label="adminAccounts.mail.page"
          onMove={onMove}
        />
      </ListArea>
    </Section>
  );
}

/** The message, while another page of its people is another read of it. */
function useMessage(id: string, offset: number, reload: number, onDenied: () => void) {
  const read = useAdminRead(useAdminView(mailMessage, id, offset), reload, onDenied);
  const { data } = read;
  const [latest, setLatest] = useState(data);
  if (data && data !== latest) setLatest(data);
  return { ...read, detail: (data ?? latest)?.detail };
}

/** Cancelling, asked once. The message is read again either way: it may have gone meanwhile. */
function useCancel(entry: MailEntry | undefined, onOver: () => void) {
  const { t } = useLocale();
  const { busy, error, run, clear } = useAction();
  const { confirm, confirmation } = useConfirm({ cancelLabel: t('adminAccounts.mail.keep') });
  const cancel = async () => {
    if (!entry || busy) return;
    const { id, subject, recipient_count: count } = entry;
    const yes = await confirm({
      title: t('adminAccounts.mail.cancelTitle'),
      children: (
        <>
          <span className="block font-medium text-foreground [overflow-wrap:anywhere]">
            {subject}
          </span>
          {t(count === 1 ? 'adminAccounts.mail.cancelTextOne' : 'adminAccounts.mail.cancelText', {
            count,
          })}
        </>
      ),
      confirmLabel: t('adminAccounts.mail.cancel'),
      danger: true,
    });
    if (!yes) return;
    if (await run(() => cancelMail(id))) toast.success(t('adminAccounts.mail.cancelDone'));
    onOver();
  };
  return { busy: busy !== false, error, clear, cancel, confirmation };
}

function Announcement({ id }: { id: string }) {
  const { t } = useLocale();
  const words = useUsersListWords();
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [denied, setDenied] = useState(false);
  const { data, detail, error, loading, retry } = useMessage(
    id,
    offset,
    reload,
    useCallback(() => setDenied(true), []),
  );
  const entry = detail?.broadcast;
  // A long subject takes two lines on a phone: the list it was opened from has it already.
  const listed = useAdminView(accountMail, 0)
    .last()
    ?.broadcasts.find((one) => one.id === id);
  const subject = detail === undefined ? listed?.subject : entry?.subject;
  const again = () => setReload((value) => value + 1);
  const { busy, error: refusal, clear, cancel, confirmation } = useCancel(entry, again);
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="users" page={t('adminAccounts.mail.one')} translated>
      <PageHeader
        back={
          <BackLink href="/admin/users/announcements">{t('adminAccounts.mail.title')}</BackLink>
        }
        title={subject ?? t('adminAccounts.mail.one')}
        actions={
          <>
            {entry?.status === 'scheduled' && (
              <button
                type="button"
                className="ui-button ui-button-secondary ui-button-held"
                aria-disabled={busy}
                onClick={() => void cancel()}
              >
                {t('adminAccounts.mail.cancel')}
              </button>
            )}
            <RefreshButton
              label={t('adminAccounts.refresh')}
              busy={loading}
              onClick={() => {
                clear();
                again();
              }}
            />
          </>
        }
      >
        {detail !== null && (
          // Its line is there before it is read, so that nothing moves for it.
          <DetailLines states={entry ? <MailState entry={entry} /> : <>&nbsp;</>} />
        )}
      </PageHeader>
      {refusal && <Notice error>{refusal}</Notice>}
      {/* A page of its people that cannot be read is said in their list. */}
      <ReadNotice
        translated
        error={entry && !data ? null : error}
        stale={entry !== undefined}
        onRetry={retry}
      />
      {detail === null && <EmptyState>{t('adminAccounts.mail.missing')}</EmptyState>}
      <Outlined
        name="admin:announcement"
        loading={loading && detail === undefined}
        label={t('adminAccounts.list.loading', { what: t('adminAccounts.mail.whatOne') })}
        outline={<GroupOutline rows={6} />}
      >
        {detail && (
          <div className={DETAIL_COLUMN}>
            <MessageFacts entry={detail.broadcast} />
            <div className="grid items-start gap-x-12 gap-y-9 xl:grid-cols-2">
              <Text detail={detail} />
              <ListWordsProvider value={words}>
                <People
                  rows={data?.detail?.recipients ?? null}
                  entry={detail.broadcast}
                  total={detail.total_recipients}
                  offset={offset}
                  onMove={setOffset}
                  loading={loading}
                  error={data ? null : error}
                  onRetry={retry}
                />
              </ListWordsProvider>
            </div>
          </div>
        )}
      </Outlined>
      {confirmation}
    </AdminPage>
  );
}

export default function AnnouncementPage() {
  const { announcementId } = useParams<{ announcementId: string }>();
  return <Announcement key={announcementId} id={announcementId} />;
}
