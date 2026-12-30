'use client';
import Link from 'next/link';
import { useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { Bone } from '@/components/ui/Bone';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import { compactCount } from '@/lib/metricFormat';
import { useAdminView } from '../adminKept';
import { SECTION_LINK } from '../console';
import { ReadNotice } from '../ReadNotice';
import { usage as usageRead } from '../reads/usage';
import { number } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { reportedTokens } from '../usage/dashboard';
import { windowFor } from '../usage/present';

const DAYS = 7;

/** What the account used in the last days, counted as the Usage page counts it. */
export function AccountUsage({ accountId, onDenied }: { accountId: string; onDenied: () => void }) {
  const t = useT();
  const [ends] = useState(() => windowFor(DAYS));
  const { data, error, stale, retry } = useAdminRead(
    useAdminView(usageRead, DAYS, { ...ends, user_id: accountId }, 'shown'),
    0,
    onDenied,
  );
  const summary = data?.usage.summary;
  const tokens = summary && reportedTokens(summary);
  // Its place is kept while it is read, and where it could not be read the notice says why.
  const missing = error ? '—' : <Bone className="my-1.5 h-2.5 w-10" />;
  return (
    <Section
      title={t('adminAccounts.usage.title', { days: DAYS })}
      actions={
        <Link
          href={`/admin/activity?${new URLSearchParams({ days: String(DAYS), user_id: accountId })}`}
          className={SECTION_LINK}
        >
          {t('adminAccounts.usage.activity')}
        </Link>
      }
    >
      <ReadNotice translated error={error} stale={stale} onRetry={retry} className="py-2" />
      <Facts>
        <Fact label={t('adminAccounts.usage.turns')}>
          {summary ? number(summary.run_count) : missing}
        </Fact>
        <Fact
          label={t('adminAccounts.usage.tokens')}
          detail={typeof tokens === 'number' ? number(tokens) : undefined}
        >
          {summary ? compactCount(tokens) : missing}
        </Fact>
      </Facts>
    </Section>
  );
}
