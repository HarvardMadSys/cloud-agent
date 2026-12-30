// The People view's filters live in the address bar, as HybridInference's
// users table keeps them: a reload, a shared link or a link from elsewhere in
// Admin (a team's members, one person) opens the same rows.

import type { AccountFilters, WaitlistStatus } from '@/lib/api/accounts';

export interface UserFilters {
  status: WaitlistStatus | '';
  state: NonNullable<AccountFilters['accountStatus']>;
  sort: 'created' | 'last_login';
  q: string;
  team: string;
}

const STATUSES: readonly WaitlistStatus[] = [
  'pending',
  'approved',
  'rejected',
  'revoked',
  'not_applied',
];
const STATES = ['active', 'suspended', 'deleted'] as const;

function oneOf<T extends string>(value: string | null, allowed: readonly T[]): T | '' {
  return allowed.find((option) => option === value) ?? '';
}

/**
 * Withdrawn is access taken from an active account: suspending or closing one takes its access too,
 * and those are asked for by the account's state, which holds where the two contradict each other.
 */
function agreeing(filters: UserFilters): UserFilters {
  if (filters.status !== 'revoked') return filters;
  if (filters.state === '') return { ...filters, state: 'active' };
  return filters.state === 'active' ? filters : { ...filters, status: '' };
}

/** What a query asks for; a value the page does not offer reads as no filter. */
export function filtersFromQuery(query: string): UserFilters {
  const params = new URLSearchParams(query);
  return agreeing({
    status: oneOf(params.get('status'), STATUSES),
    state: oneOf(params.get('state'), STATES),
    sort: params.get('sort') === 'last_login' ? 'last_login' : 'created',
    q: (params.get('q') ?? '').trim().slice(0, 320),
    team: (params.get('team') ?? '').trim().slice(0, 128),
  });
}

/** The query for these filters, leaving out every default. */
export function queryFromFilters(filters: UserFilters): string {
  const params = new URLSearchParams();
  if (filters.status) params.set('status', filters.status);
  if (filters.state) params.set('state', filters.state);
  if (filters.sort !== 'created') params.set('sort', filters.sort);
  if (filters.q) params.set('q', filters.q);
  if (filters.team) params.set('team', filters.team);
  return params.toString();
}

/**
 * People in the view a query names, where an account's own page goes back to.
 * The query is read as People reads its address bar, so a value it does not
 * offer drops out and the result is always a People address.
 */
export function peopleHref(query: string): string {
  const filters = queryFromFilters(filtersFromQuery(query));
  return filters ? `/admin/users?${filters}` : '/admin/users';
}
