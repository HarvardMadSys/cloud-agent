'use client';
// Beside an application waiting for review: the other accounts that already
// have the name it gave, each by how it signs in, administrators first. A name
// is chosen freely at sign-up, so an applicant may take the name of someone
// already here; the reviewer sees whose before deciding.
import Link from 'next/link';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { accountPage } from './UserTable';
import { accountName } from './naming';

export function SameNameNotice({ account }: { account: AccountEntry }) {
  const t = useT();
  const same = account.same_name;
  const name = accountName(account);
  if (!same || same.total === 0 || !name) return null;
  return (
    <div className="space-y-1.5 rounded-lg border border-status-warning/25 bg-status-warning/5 p-3 text-[13px]">
      <p className="font-medium text-foreground">
        {t(same.total === 1 ? 'adminAccounts.sameNameOne' : 'adminAccounts.sameName', {
          count: same.total,
          name,
        })}
      </p>
      <ul className="space-y-1">
        {same.accounts.map((other) => (
          <li key={other.id} className="flex min-w-0 items-center gap-1.5">
            <Link
              href={accountPage({ id: other.id })}
              className="ui-focus-ring truncate rounded text-accent hover:underline"
            >
              {other.label}
            </Link>
            {other.is_admin && (
              <span className="shrink-0 rounded bg-foreground px-1.5 py-px text-[12px] font-semibold uppercase tracking-wide text-surface">
                {t('adminAccounts.adminBadge')}
              </span>
            )}
          </li>
        ))}
      </ul>
      {same.total > same.accounts.length && (
        <Link
          href={`/admin/users?${new URLSearchParams({ q: name }).toString()}`}
          className="ui-focus-ring inline-block rounded font-medium text-accent hover:underline"
        >
          {t('adminAccounts.sameNameSearch', { name })}
        </Link>
      )}
    </div>
  );
}
