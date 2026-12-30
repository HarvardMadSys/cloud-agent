'use client';
// Beside an application waiting for review: the other accounts that already
// have the name it gave, each by how it signs in, administrators first. A name
// is chosen freely at sign-up, so an applicant may take the name of someone
// already here; the reviewer sees whose before deciding.
import Link from 'next/link';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { accountPage } from './accountStates';
import { accountName, markedLabel } from './naming';

export function SameNameNotice({
  account,
  linked = true,
}: {
  account: AccountEntry;
  /** Off while something is under way that leaving the page would end. */
  linked?: boolean;
}) {
  const t = useT();
  const same = account.same_name;
  const name = accountName(account);
  if (!same || same.total === 0 || !name) return null;
  return (
    // A warning said as text in the warning ink, with no box around it.
    <div className="space-y-1.5 text-sm leading-5">
      <p className="font-semibold text-status-warning">
        {t(same.total === 1 ? 'adminAccounts.sameNameOne' : 'adminAccounts.sameName', {
          count: same.total,
          name,
        })}
      </p>
      <ul className="space-y-1">
        {same.accounts.map((other) => (
          <li key={other.id} className="flex min-w-0 items-center gap-1.5">
            {linked ? (
              <Link
                href={accountPage({ id: other.id })}
                className="ui-focus-ring truncate rounded text-accent hover:underline [@media(pointer:coarse)]:py-3"
              >
                {markedLabel(other, t)}
              </Link>
            ) : (
              <span className="truncate">{markedLabel(other, t)}</span>
            )}
            {other.is_admin && (
              <span className="shrink-0 text-xs font-normal tracking-normal text-secondary">
                {t('adminAccounts.adminBadge')}
              </span>
            )}
          </li>
        ))}
      </ul>
      {linked && same.total > same.accounts.length && (
        <Link
          href={`/admin/users?${new URLSearchParams({ q: name }).toString()}`}
          className="ui-focus-ring inline-block rounded font-medium text-accent hover:underline [@media(pointer:coarse)]:py-3"
        >
          {t('adminAccounts.sameNameSearch', { name })}
        </Link>
      )}
    </div>
  );
}
