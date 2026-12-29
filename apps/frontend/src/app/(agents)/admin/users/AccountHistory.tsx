'use client';
// What has happened to one account: the decision about its access, its application, and on request
// its sign-ins. The Audit log has everything else.
import Link from 'next/link';
import type { ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { Section } from '@/components/ui/Section';
import type { AccountEntry } from '@/lib/api/accounts';
import type { TranslationKey } from '@/lib/i18n/translate';
import { AccountName } from '../accountNames';
import { DETAIL_LINK } from '../console';
import { SignInHistory } from './AccountDetails';
import { HISTORY_ROW } from './detail';
import { ListedDay } from './ListedTime';

const DECIDED: Partial<Record<AccountEntry['waitlist']['status'], TranslationKey>> = {
  approved: 'adminAccounts.access.approved',
  rejected: 'adminAccounts.access.rejected',
  revoked: 'adminAccounts.access.revoked',
};

function Row({
  at,
  note,
  children,
}: {
  at: string | null | undefined;
  note?: string | null;
  children: ReactNode;
}) {
  return (
    <li className={HISTORY_ROW}>
      <div className="min-w-0 flex-[1_1_14rem]">
        <div className="flex flex-wrap items-baseline gap-x-1.5">{children}</div>
        {note && (
          <p className="whitespace-pre-wrap text-secondary [overflow-wrap:anywhere]">{note}</p>
        )}
      </div>
      {at && (
        <span className="shrink-0 text-muted">
          <ListedDay value={at} />
        </span>
      )}
    </li>
  );
}

export function AccountHistory({ account }: { account: AccountEntry }) {
  const t = useT();
  const { status, review_reason, reviewed_at, purpose, submitted_at } = account.waitlist;
  const decided = DECIDED[status];
  const by = account.reviewed_by;
  return (
    <Section
      title={t('adminAccounts.heading.history')}
      actions={
        <Link
          href={`/admin/audit?${new URLSearchParams({ user: account.id })}`}
          className={`text-sm ${DETAIL_LINK}`}
        >
          {t('adminAccounts.history.audit')}
        </Link>
      }
    >
      <ul>
        {decided && (reviewed_at || by) && (
          <Row at={reviewed_at} note={review_reason}>
            {t(decided)}
            {by && (
              <span className="inline-flex min-w-0 items-baseline gap-x-1.5 text-secondary">
                {t('adminAccounts.history.by')}
                {by.startsWith('admin:') ? <AccountName id={by} localized /> : by}
              </span>
            )}
          </Row>
        )}
        {submitted_at && (
          <Row at={submitted_at} note={purpose}>
            {t('adminAccounts.application.applied')}
          </Row>
        )}
      </ul>
      <SignInHistory account={account} />
    </Section>
  );
}
