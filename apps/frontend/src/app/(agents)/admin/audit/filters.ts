// The server applies every filter, so paging and export see the rows the list does.

import type { AdminAuditCategory, AdminAuditLogQuery, SettingPlace } from '@/lib/api/admin';

import actions from './actions.json';
import { actionWords } from './describe';

export const CATEGORY_FILTERS: { key: AdminAuditCategory | null; label: string }[] = [
  { key: null, label: 'All' },
  { key: 'accounts', label: 'Accounts' },
  { key: 'settings', label: 'Settings' },
  { key: 'servers', label: 'Servers' },
  { key: 'sandboxes', label: 'Sandboxes' },
  { key: 'measurements', label: 'Measurements' },
  { key: 'sensitive_access', label: 'Data access' },
  { key: 'access_control', label: 'Sign-up rules' },
  { key: 'admin_access', label: 'Admin access' },
];

/** The kinds beside All in the bar. The others are behind Filter. */
const VIEW_KEYS = [null, 'settings', 'accounts', 'servers', 'sensitive_access'];
export const VIEWS = VIEW_KEYS.map((key) => CATEGORY_FILTERS.find((item) => item.key === key)!);
export const OTHER_KINDS = CATEGORY_FILTERS.filter((item) => !VIEWS.includes(item));

const HOURS = { '24h': 24, '7d': 7 * 24 };

export interface AuditFilters {
  category: AdminAuditCategory | null;
  /** Automation, the system and accounts changing themselves, besides people. */
  everyone: boolean;
  q: string;
  /** Text in who acted. */
  actor: string;
  /** Text in what was acted on, or whose it is. */
  target: string;
  action: string;
  /** Up to now, or `dates`: between `from` and `to`. */
  period: '' | keyof typeof HOURS | 'dates';
  /** The viewer's local days, `YYYY-MM-DD`, both included. */
  from: string;
  to: string;
  /** One account's history: rows about it or about what it owns. */
  user: string | null;
  object: { type: string; id: string } | null;
  /** One setting's history: the rows that changed it. */
  setting: SettingPlace | null;
  /** The entry that is open. It narrows nothing. */
  entry: number | null;
}

export const NO_FILTERS: AuditFilters = {
  category: null,
  everyone: false,
  q: '',
  actor: '',
  target: '',
  action: '',
  period: '',
  from: '',
  to: '',
  user: null,
  object: null,
  setting: null,
  entry: null,
};

/** The longest text the server takes in a filter. */
export const TEXT_LIMIT = 200;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

function text(value: string | null): string {
  return (value ?? '').trim().slice(0, TEXT_LIMIT);
}

/** '' for anything but a real calendar day, 2026-13-45 included. */
function day(value: string | null): string {
  if (!value || !DAY.test(value)) return '';
  const [year, month, date] = value.split('-').map(Number);
  const start = new Date(year, month - 1, date);
  const real =
    start.getFullYear() === year && start.getMonth() === month - 1 && start.getDate() === date;
  return real ? value : '';
}

function period(value: string | null, from: string, to: string): AuditFilters['period'] {
  if (from || to) return 'dates';
  return value === '24h' || value === '7d' ? value : '';
}

/** What names the one a document is of, where there is one for each. */
const OWNERS: Record<string, 'host' | 'allocation_id'> = { server: 'host', lease: 'allocation_id' };

/** Null for one that says too little: a server's own value names the server. */
function setting(params: URLSearchParams): SettingPlace | null {
  const [document, key] = [params.get('document'), params.get('setting')];
  if (!document || !key) return null;
  const owner = OWNERS[document];
  if (!owner) return { document, key };
  const id = params.get(owner);
  return id ? { document, key, [owner]: id } : null;
}

export function auditFiltersFromQuery(query: string): AuditFilters {
  const params = new URLSearchParams(query);
  const [from, to] = [day(params.get('from')), day(params.get('to'))];
  const entry = Number(params.get('entry'));
  const type = params.get('target_type');
  const id = params.get('target_id');
  return {
    category: CATEGORY_FILTERS.find((item) => item.key === params.get('category'))?.key ?? null,
    everyone: params.get('actors') === 'all',
    q: text(params.get('q')),
    actor: text(params.get('actor')),
    target: text(params.get('target')),
    action: text(params.get('action')),
    period: period(params.get('period'), from, to),
    from,
    to,
    user: params.get('user') || null,
    object: type && id ? { type, id } : null,
    setting: setting(params),
    entry: Number.isSafeInteger(entry) && entry > 0 ? entry : null,
  };
}

export function queryFromAuditFilters(filters: AuditFilters): string {
  const params = new URLSearchParams();
  if (filters.user) params.set('user', filters.user);
  if (filters.object) {
    params.set('target_type', filters.object.type);
    params.set('target_id', filters.object.id);
  }
  if (filters.setting) {
    const { key, ...place } = filters.setting;
    params.set('document', place.document);
    params.set('setting', key);
    const owner = OWNERS[place.document];
    if (owner) params.set(owner, place[owner] ?? '');
  }
  if (filters.category) params.set('category', filters.category);
  if (filters.everyone) params.set('actors', 'all');
  for (const key of ['q', 'actor', 'target', 'action', 'from', 'to'] as const) {
    if (filters[key]) params.set(key, filters[key]);
  }
  if (filters.period in HOURS) params.set('period', filters.period);
  if (filters.entry) params.set('entry', String(filters.entry));
  return params.toString();
}

/** The part of the address that says which rows there are, whichever of them is open. */
export function rowsQuery(filters: AuditFilters): string {
  return queryFromAuditFilters({ ...filters, entry: null });
}

export function isFiltered(filters: AuditFilters): boolean {
  return rowsQuery({ ...filters, everyone: false }) !== '';
}

/**
 * Without what was chosen on the page. The history that a link opened stays, with Automation as it
 * is: each has a chip that ends it.
 */
export function clearedFilters(filters: AuditFilters): AuditFilters {
  const { user, object, setting, everyone } = filters;
  return user || object || setting
    ? { ...NO_FILTERS, user, object, setting, everyone }
    : NO_FILTERS;
}

/** Whether `clearedFilters` changes which rows there are. */
export const canClear = (filters: AuditFilters) =>
  rowsQuery(clearedFilters(filters)) !== rowsQuery(filters);

/** Midnight at the start of a local day, `offset` days on, as an ISO instant. */
function localDay(value: string, offset = 0): string | null {
  const [year, month, date] = value.split('-').map(Number);
  const start = new Date(year, month - 1, date + offset);
  return Number.isFinite(start.getTime()) ? start.toISOString() : null;
}

/** A day range covers whole local days, and one given backwards is read forwards. */
export function auditQuery(filters: AuditFilters, now = Date.now()): AdminAuditLogQuery {
  const recent = filters.period === '24h' || filters.period === '7d' ? HOURS[filters.period] : 0;
  const [first, last] =
    filters.from && filters.to && filters.from > filters.to
      ? [filters.to, filters.from]
      : [filters.from, filters.to];
  return {
    category: filters.category,
    actors: filters.everyone ? 'all' : 'people',
    user: filters.user,
    target: filters.object,
    setting: filters.setting,
    action: filters.action || null,
    actor: filters.actor || null,
    targetText: filters.target || null,
    q: filters.q || null,
    since: recent
      ? new Date(now - recent * 3_600_000).toISOString()
      : first
        ? localDay(first)
        : null,
    until: last ? localDay(last, 1) : null,
  };
}

/** The page with only these filters. */
export function auditHref(filters: Partial<AuditFilters>): string {
  return `/admin/audit?${queryFromAuditFilters({ ...NO_FILTERS, ...filters })}`;
}

const CATEGORY_NAMES = new Map(CATEGORY_FILTERS.map((item) => [item.key, item.label]));

export function actionOptions(category: AdminAuditCategory | null) {
  const groups = new Map<string, { value: string; label: string }[]>();
  for (const item of actions) {
    if (category !== null && item.category !== category) continue;
    const group = CATEGORY_NAMES.get(item.category as AdminAuditCategory) ?? item.category;
    const list = groups.get(group) ?? [];
    list.push({ value: item.action, label: actionWords(item.action) });
    groups.set(group, list);
  }
  return [...groups].map(([label, options]) => ({ label, options }));
}

export function actionInCategory(action: string, category: AdminAuditCategory | null): boolean {
  return (
    category === null ||
    actions.some((item) => item.action === action && item.category === category)
  );
}
