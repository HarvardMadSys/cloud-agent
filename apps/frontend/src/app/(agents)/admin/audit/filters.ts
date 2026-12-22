// The Audit log's filters, kept in the address bar as People's and Sandboxes'
// are: a reload, Back or a shared link opens the same rows, and the links into
// the page (an account's history, a sandbox's, one actor's) are filters like
// the rest. The server applies every one, so paging and export see the same
// rows the list does.

import type { AdminAuditCategory, AdminAuditLogQuery } from '@/lib/api/admin';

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

export interface AuditFilters {
  category: AdminAuditCategory | null;
  /** Automation, the system and accounts changing themselves, besides people. */
  everyone: boolean;
  /** Text anywhere in a row. */
  q: string;
  /** Text in who acted. */
  actor: string;
  /** Text in what was acted on, or whose it is. */
  target: string;
  /** One exact action. */
  action: string;
  /** The viewer's local days, `YYYY-MM-DD`, both included. */
  from: string;
  to: string;
  /** One account's history: rows about it or about what it owns. */
  user: string | null;
  /** One object's history, matched exactly. */
  object: { type: string; id: string } | null;
}

export const NO_FILTERS: AuditFilters = {
  category: null,
  everyone: false,
  q: '',
  actor: '',
  target: '',
  action: '',
  from: '',
  to: '',
  user: null,
  object: null,
};

/** The longest text the server takes in a filter. */
const TEXT_LIMIT = 200;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

function text(value: string | null): string {
  return (value ?? '').trim().slice(0, TEXT_LIMIT);
}

/** A calendar day as a date field gives it, or '' for anything else, 2026-13-45 included. */
function day(value: string | null): string {
  if (!value || !DAY.test(value)) return '';
  const [year, month, date] = value.split('-').map(Number);
  const start = new Date(year, month - 1, date);
  const real =
    start.getFullYear() === year && start.getMonth() === month - 1 && start.getDate() === date;
  return real ? value : '';
}

/** What a query asks for; a value the page does not offer reads as no filter. */
export function auditFiltersFromQuery(query: string): AuditFilters {
  const params = new URLSearchParams(query);
  const type = params.get('target_type');
  const id = params.get('target_id');
  return {
    category: CATEGORY_FILTERS.find((item) => item.key === params.get('category'))?.key ?? null,
    everyone: params.get('actors') === 'all',
    q: text(params.get('q')),
    actor: text(params.get('actor')),
    target: text(params.get('target')),
    action: text(params.get('action')),
    from: day(params.get('from')),
    to: day(params.get('to')),
    user: params.get('user') || null,
    object: type && id ? { type, id } : null,
  };
}

/** The query for these filters, leaving out every default. */
export function queryFromAuditFilters(filters: AuditFilters): string {
  const params = new URLSearchParams();
  if (filters.user) params.set('user', filters.user);
  if (filters.object) {
    params.set('target_type', filters.object.type);
    params.set('target_id', filters.object.id);
  }
  if (filters.category) params.set('category', filters.category);
  if (filters.everyone) params.set('actors', 'all');
  for (const key of ['q', 'actor', 'target', 'action', 'from', 'to'] as const) {
    if (filters[key]) params.set(key, filters[key]);
  }
  return params.toString();
}

/** Whether anything narrows the list. */
export function isFiltered(filters: AuditFilters): boolean {
  return queryFromAuditFilters({ ...filters, everyone: false }) !== '';
}

/**
 * What Clear filters leaves: the form's fields and the kind emptied, with one
 * account's or object's history and Include automation kept, or null when
 * that changes nothing. Show everything is the way out of a history.
 */
export function clearForm(filters: AuditFilters): AuditFilters | null {
  const { user, object, everyone } = filters;
  const cleared = { ...NO_FILTERS, user, object, everyone };
  return queryFromAuditFilters(cleared) === queryFromAuditFilters(filters) ? null : cleared;
}

/** Midnight at the start of a local day, `offset` days on, as an ISO instant. */
function localDay(value: string, offset = 0): string | null {
  const [year, month, date] = value.split('-').map(Number);
  const start = new Date(year, month - 1, date + offset);
  return Number.isFinite(start.getTime()) ? start.toISOString() : null;
}

/**
 * What the server is asked for. A day range covers whole local days, from the
 * start of the first to the start of the day after the last; a range given
 * backwards is read forwards.
 */
export function auditQuery(filters: AuditFilters): AdminAuditLogQuery {
  const [first, last] =
    filters.from && filters.to && filters.from > filters.to
      ? [filters.to, filters.from]
      : [filters.from, filters.to];
  return {
    category: filters.category,
    actors: filters.everyone ? 'all' : 'people',
    user: filters.user,
    target: filters.object,
    action: filters.action || null,
    actor: filters.actor || null,
    targetText: filters.target || null,
    q: filters.q || null,
    since: first ? localDay(first) : null,
    until: last ? localDay(last, 1) : null,
  };
}

/** The link that shows only rows by one actor, people or not. */
export function actorHistory(actorId: string, person: boolean): string {
  return `/admin/audit?${queryFromAuditFilters({ ...NO_FILTERS, actor: actorId, everyone: !person })}`;
}

const CATEGORY_NAMES = new Map(CATEGORY_FILTERS.map((item) => [item.key, item.label]));

/**
 * The actions an Action menu offers, by filter, in words: every action the
 * server records, or those of one filter.
 */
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

/** Whether `action` is one of `category`'s, or there is no category. */
export function actionInCategory(action: string, category: AdminAuditCategory | null): boolean {
  return (
    category === null ||
    actions.some((item) => item.action === action && item.category === category)
  );
}
