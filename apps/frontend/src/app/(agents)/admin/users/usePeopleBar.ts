import { useEffect, useRef, type Dispatch, type SetStateAction } from 'react';
import {
  choiceFilter,
  linkFilter,
  type ListFilter,
} from '@/components/features/admin/list/listFilters';
import { useLinkedName } from '@/components/features/admin/list/useLinkedName';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import type { Density } from './density';
import { filtersFromQuery, queryFromFilters, type UserFilters } from './filters';
import { COUNT_VIEWS, DENSITIES, FILTERS, SORTS, STATES, translated } from './options';

/** The name that a team's listed members carry. */
function teamName(accounts: AccountEntry[], teamId: string): string | null {
  for (const account of accounts) {
    const team = account.teams?.find((candidate) => candidate.id === teamId);
    if (team) return team.name;
  }
  return null;
}

/** What the bar over the list holds: its views with their counts, its filters and its order. */
export function usePeopleBar({
  filters,
  onChange,
  counts,
  accounts,
  read,
  density,
  onDensity,
}: {
  filters: UserFilters;
  onChange: Dispatch<SetStateAction<UserFilters>>;
  /** Undefined until they are read. */
  counts: Record<string, number> | undefined;
  accounts: AccountEntry[];
  /** Whether `accounts` were read, or could not be. */
  read: boolean;
  density: Density;
  onDensity: (density: Density) => void;
}) {
  const t = useT();
  const change = (part: Partial<UserFilters>) => onChange((current) => ({ ...current, ...part }));
  /** The state before Withdrawn was chosen, which holds the list to active accounts by itself. */
  const stateBefore = useRef<UserFilters['state']>('');
  const withdrawn = filters.status === 'revoked' && filters.state === 'active';
  useEffect(() => {
    if (!withdrawn) stateBefore.current = '';
  }, [withdrawn]);
  const chooseStatus = (status: UserFilters['status']) => {
    if (status === 'revoked') {
      stateBefore.current = filters.state;
      change({ status, state: 'active' });
    } else if (filters.status === 'revoked') change({ status, state: stateBefore.current });
    else change({ status });
  };
  const view = COUNT_VIEWS.find(
    ({ status, state }) => filters.status === status && filters.state === state,
  );
  // A view that is pressed says already what these two hold the list to.
  const held = (filter: ListFilter) => (view ? { ...filter, applied: null } : filter);
  const team = useLinkedName(filters.team || null, {
    read,
    name: teamName(accounts, filters.team),
  });
  const all: ListFilter[] = [
    choiceFilter({
      key: 'sort',
      label: t('adminAccounts.sortLabel'),
      value: filters.sort,
      initial: 'created',
      options: translated(SORTS, t),
      sorts: true,
      onChange: (sort) => change({ sort }),
    }),
    held(
      choiceFilter({
        key: 'status',
        label: t('adminAccounts.column.access'),
        value: filters.status,
        initial: '',
        options: translated(FILTERS, t),
        onChange: chooseStatus,
      }),
    ),
    held(
      choiceFilter({
        key: 'state',
        label: t('adminAccounts.accountState'),
        value: filters.state,
        initial: '',
        options: translated(STATES, t),
        // Any other state would contradict Withdrawn, which is said of active accounts.
        onChange: (state) =>
          change(
            view?.status === 'revoked' && state !== 'active' ? { status: '', state } : { state },
          ),
      }),
    ),
    // How the rows look, which leaves none out.
    {
      ...choiceFilter({
        key: 'density',
        label: t('adminAccounts.density'),
        value: density,
        initial: 'comfortable',
        options: translated(DENSITIES, t),
        onChange: onDensity,
      }),
      applied: null,
    },
  ];
  if (filters.team)
    all.push(
      linkFilter({
        key: 'team',
        label: t('adminAccounts.teamLabel'),
        applied: team.name ?? filters.team,
        pending: team.pending,
        onRemove: () => change({ team: '' }),
      }),
    );
  return {
    views: {
      name: 'users',
      items: COUNT_VIEWS.map(({ key, label, status }) => ({
        value: key,
        label: t(label),
        count: counts ? (counts[key] ?? 0) : null,
        attention: status === 'pending',
      })),
      current: view?.key ?? null,
      onChange: (key: string) => {
        const next = COUNT_VIEWS.find((item) => item.key === key);
        if (next) change({ status: next.status, state: next.state });
      },
    },
    filters: all,
    filtered: queryFromFilters({ ...filters, sort: 'created' }) !== '',
    clear: () => onChange(filtersFromQuery('')),
  };
}
