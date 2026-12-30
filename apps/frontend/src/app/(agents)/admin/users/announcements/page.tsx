'use client';
// Admin → Users → Announcements: every email to accounts, newest first. A row opens the message.
import Link from 'next/link';
import { Suspense, useCallback, useMemo, useState } from 'react';
import { ListArea, ListHead, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable, RowName, type ListColumn } from '@/components/features/admin/list/ListTable';
import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListWordsProvider } from '@/components/features/admin/list/listWords';
import { useLocale } from '@/components/providers/LocaleProvider';
import { PlusIcon } from '@/components/ui/icons';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { MAIL_PAGE, type MailEntry } from '@/lib/api/accountAdmin';
import type { Locale } from '@/lib/i18n/locales';
import type { Translator } from '@/lib/i18n/translate';
import { AdminPage } from '../../AdminPage';
import { useAdminView } from '../../adminKept';
import { accountMail } from '../../reads/users';
import { AdminRequired } from '../../shared';
import { useAdminRead } from '../../useAdminRead';
import { useQueryFilters } from '../../useQueryFilters';
import { ListedTime } from '../ListedTime';
import { useUsersListWords } from '../listWords';
import { OffsetPager } from '../OffsetPager';
import { useUsersTabs } from '../UsersTabs';
import { audience, FailedCount, MailState, timeOf } from './describe';

/** Where the page of the list starts, which the address keeps. */
function offsetFromQuery(query: string): number {
  const offset = Number(new URLSearchParams(query).get('offset'));
  return Number.isSafeInteger(offset) && offset > 0 ? offset : 0;
}
const queryFromOffset = (offset: number) => (offset ? `offset=${offset}` : '');

const keyOf = (entry: MailEntry) => entry.id;

function columnsOf(t: Translator, locale: Locale): ListColumn<MailEntry>[] {
  return [
    {
      key: 'subject',
      label: t('adminAccounts.mail.subject'),
      cell: (entry) => (
        <>
          <RowName reach href={`/admin/users/announcements/${encodeURIComponent(entry.id)}`}>
            {entry.subject}
          </RowName>
          <span className={`mt-1 ${PHONE_LINE}`}>
            <MailState entry={entry} /> <FailedCount entry={entry} />
          </span>
        </>
      ),
      bones: ['w-40'],
    },
    {
      key: 'to',
      label: t('adminAccounts.mail.to'),
      folds: 'phone',
      width: 'w-[30%]',
      cell: (entry) => (
        <span className="text-secondary">
          {t('adminAccounts.mail.toCount', {
            who: audience(entry, t, locale),
            count: entry.recipient_count,
          })}
        </span>
      ),
      bones: ['w-32'],
    },
    {
      key: 'state',
      label: t('adminAccounts.mail.state'),
      folds: 'phone',
      width: 'w-[18%]',
      cell: (entry) => (
        <span className="flex flex-wrap items-center gap-x-2.5">
          <MailState entry={entry} />
          <FailedCount entry={entry} />
        </span>
      ),
      bones: ['w-16'],
    },
    {
      key: 'when',
      label: t('adminAccounts.mail.when'),
      end: true,
      width: 'w-[22%] list-phone:w-[43%]',
      cell: (entry) => (
        <span className="text-muted">
          <ListedTime value={timeOf(entry)} />
        </span>
      ),
      bones: ['w-28'],
    },
  ];
}

function NewAnnouncement() {
  const { t } = useLocale();
  return (
    <Link
      href="/admin/users/announcements/new"
      aria-label={t('adminAccounts.mail.new')}
      className="ui-button ui-button-primary gap-1.5"
    >
      <PlusIcon size={14} />
      <span className="max-[480px]:hidden">{t('adminAccounts.mail.new')}</span>
      <span className="hidden max-[480px]:inline">{t('adminAccounts.mail.newShort')}</span>
    </Link>
  );
}

function Announcements() {
  const { locale, t } = useLocale();
  const words = useUsersListWords();
  const tabs = useUsersTabs('announcements');
  const [offset, setOffset] = useQueryFilters(offsetFromQuery, queryFromOffset);
  const [reload, setReload] = useState(0);
  const [denied, setDenied] = useState(false);
  const { data, error, loading, retry } = useAdminRead(
    useAdminView(accountMail, offset),
    reload,
    useCallback(() => setDenied(true), []),
  );
  // While another page is read, the buttons between the pages stay.
  const [total, setTotal] = useState(0);
  if (data && data.total !== total) setTotal(data.total);
  const columns = useMemo(() => columnsOf(t, locale), [t, locale]);
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="users" page={t('adminAccounts.mail.title')} translated>
      <ListWordsProvider value={words}>
        <ListHead
          title={t('adminAccounts.section')}
          beside
          actions={
            <>
              <RefreshButton
                label={t('adminAccounts.refresh')}
                busy={loading}
                onClick={() => setReload((value) => value + 1)}
              />
              <NewAnnouncement />
            </>
          }
          tabs={tabs}
        />
        <ListArea>
          {error !== null && data && (
            <ListStale readAt={data.read_at} reason={error} onRetry={retry} />
          )}
          <ListTable
            name="admin:announcements"
            label={t('adminAccounts.mail.title')}
            what={t('adminAccounts.mail.what')}
            columns={columns}
            rowKey={keyOf}
            rows={data?.broadcasts ?? null}
            loading={loading}
            error={error}
            onRetry={retry}
            empty={
              <>
                <p>{t('adminAccounts.mail.none')}</p>
                <NewAnnouncement />
              </>
            }
          />
          <OffsetPager
            offset={offset}
            size={MAIL_PAGE}
            total={total}
            busy={loading && data === null}
            label="adminAccounts.mail.page"
            onMove={setOffset}
          />
        </ListArea>
      </ListWordsProvider>
    </AdminPage>
  );
}

export default function AnnouncementsPage() {
  return (
    <Suspense fallback={null}>
      <Announcements />
    </Suspense>
  );
}
