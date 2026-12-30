// The columns of Users › People. A row opens the account's own page.
import { saysYear } from '@/components/features/admin/dates';
import { RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { useT } from '@/components/providers/LocaleProvider';
import { Badge } from '@/components/ui/Badge';
import type { AccountEntry } from '@/lib/api/accounts';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { ListedAccountName } from '../accountNames';
import {
  AccessState,
  accountPage,
  AccountState,
  isVerified,
  MainState,
  TeamLink,
  teamWithRole,
} from './accountStates';
import type { Density } from './density';
import type { UserFilters } from './filters';
import { ListedDay, ListedTime } from './ListedTime';
import { accountName, signInLabel } from './naming';

/** A long word or name takes two lines at most, and is there in full on hover. */
const CUT = 'line-clamp-2 [overflow-wrap:anywhere]';

/** The account by its name and how it signs in. Without a name, a compact row has both. */
function User({
  account,
  from,
  compact,
}: {
  account: AccountEntry;
  from: string;
  compact: boolean;
}) {
  const t = useT();
  const name = accountName(account);
  const label = signInLabel(account);
  const mono = label === account.id ? 'font-mono' : '';
  const unnamed = t('adminAccounts.unnamed');
  return (
    <span className="flex items-center justify-between gap-3">
      <span className="min-w-0">
        <ListedAccountName
          account={account}
          href={accountPage(account, from)}
          name={
            <span className={CUT} title={name ?? label}>
              {name ?? unnamed}
              {!name && compact && <span className={`font-normal ${mono}`}>{` · ${label}`}</span>}
            </span>
          }
          // The links of users without a name would all read the same.
          nameLabel={name ? undefined : t('adminAccounts.unnamedWithId', { id: label })}
          nameClassName={`font-medium transition-colors duration-fast group-hover/row:text-accent ${name ? 'text-foreground' : 'text-muted'}`}
          badge={account.is_admin && <Badge>{t('adminAccounts.adminBadge')}</Badge>}
        />
        {(!compact || !isVerified(account)) && (
          <RowLine className="pl-[1.625rem]">
            <span className="flex flex-wrap gap-x-2">
              {!compact && (
                <span title={label} className={`${CUT} text-secondary ${mono}`}>
                  {label}
                </span>
              )}
              {!isVerified(account) && (
                <span className="whitespace-nowrap text-status-warning">
                  {t('adminAccounts.emailUnverified')}
                </span>
              )}
            </span>
          </RowLine>
        )}
      </span>
      <span className="hidden shrink-0 text-right list-phone:block">
        <MainState account={account} />
      </span>
    </span>
  );
}

/** The first of its teams, and how many more; the others are named on hover and on its page. */
function TeamsCell({ account: { teams } }: { account: AccountEntry }) {
  const t = useT();
  if (!teams?.length) return <span className="text-muted">{t('adminAccounts.noTeams')}</span>;
  const [first, ...others] = teams;
  return (
    <>
      <TeamLink team={first} className={CUT} />
      {others.length > 0 && (
        <RowLine>
          <span title={others.map((team) => teamWithRole(team, t)).join(', ')}>
            {t('adminAccounts.moreTeams', { count: others.length })}
          </span>
        </RowLine>
      )}
    </>
  );
}

function When({ value, never }: { value: string | null | undefined; never: TranslationKey }) {
  const t = useT();
  if (!value) return <span className="text-muted">{t(never)}</span>;
  // One with its year is too wide for one line of a narrow list, so its clock may stand below.
  return (
    <span
      className={
        saysYear(new Date(value)) ? 'break-keep [overflow-wrap:normal]' : 'whitespace-nowrap'
      }
    >
      <ListedTime value={value} />
    </span>
  );
}

// Their shares of the list, for `ListColumn.width`. In a narrow one each is still as wide as its
// longest word: a state, a time, or a team's name of some ten letters.
const ACCESS = 'w-[19%] list-narrow:w-[max(17cqw,100px)]';
const ACCOUNT = 'w-[15%] list-narrow:w-[max(16cqw,116px)]';
const TEAMS = 'w-[12%] list-narrow:w-[max(14cqw,92px)]';
const TIME = 'w-[14%] list-narrow:w-[max(16cqw,120px)]';

const lastSignIn = (t: Translator): ListColumn<AccountEntry> => ({
  key: 'signIn',
  label: t('adminAccounts.column.lastSignIn'),
  folds: 'phone',
  width: TIME,
  cell: (account) => <When value={account.last_login_at} never="adminAccounts.never" />,
});

const joined = (t: Translator): ListColumn<AccountEntry> => ({
  key: 'joined',
  label: t('adminAccounts.column.joined'),
  folds: 'narrow',
  end: true,
  width: 'w-[14%]',
  cell: (account) => (
    <span className="text-secondary">
      <ListedDay value={account.created_at} />
    </span>
  ),
});

/** Ordered by the last sign-in, the list shows that day in the place of the day joined. */
export function peopleColumns(
  t: Translator,
  sort: UserFilters['sort'],
  density: Density,
  from: string,
): ListColumn<AccountEntry>[] {
  const compact = density === 'compact';
  const bySignIn = sort === 'last_login';
  const active: ListColumn<AccountEntry> = {
    key: 'active',
    label: t('adminAccounts.column.lastActive'),
    hint: t('adminAccounts.lastActiveHint'),
    folds: bySignIn ? 'narrow' : 'phone',
    width: TIME,
    cell: (account) => <When value={account.last_active_at} never="adminAccounts.neverActive" />,
  };
  return [
    {
      key: 'user',
      label: t('adminAccounts.column.user'),
      cell: (account) => <User account={account} from={from} compact={compact} />,
      bones: compact ? ['w-32'] : ['w-32', 'w-40'],
    },
    {
      key: 'access',
      label: t('adminAccounts.column.access'),
      folds: 'phone',
      width: ACCESS,
      cell: (account) => <AccessState account={account} />,
    },
    {
      key: 'account',
      label: t('adminAccounts.column.account'),
      folds: 'phone',
      width: ACCOUNT,
      cell: (account) => <AccountState account={account} />,
    },
    {
      key: 'teams',
      label: t('adminAccounts.column.teams'),
      folds: 'phone',
      width: TEAMS,
      cell: (account) => <TeamsCell account={account} />,
    },
    ...(bySignIn ? [active, lastSignIn(t)] : [active, joined(t)]),
  ];
}
