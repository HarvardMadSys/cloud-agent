import { useState } from 'react';

import {
  choiceFilter,
  linkFilter,
  textFilter,
  type ListFilter,
} from '@/components/features/admin/list/listFilters';
import { listDay } from '@/components/features/admin/list/listTime';
import { useLinkedName } from '@/components/features/admin/list/useLinkedName';
import { FormField } from '@/components/ui/FormField';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { shortId } from '@/lib/shortId';

import { accountName, since } from './actors';
import { actionWords } from './describe';
import {
  actionInCategory,
  actionOptions,
  CATEGORY_FILTERS,
  OTHER_KINDS,
  TEXT_LIMIT,
  type AuditFilters,
} from './filters';
import { waitsForName } from './entryNames';
import { objectFiltered } from './objects';
import type { RecordNames } from './recordNames';

type Change = (change: Partial<AuditFilters>) => void;

const PERIODS = [
  { value: '', label: 'Any time' },
  { value: '24h', label: 'Last 24 hours' },
  { value: '7d', label: 'Last 7 days' },
  { value: 'dates', label: 'Dates…' },
] as const;

/** `1 Nov to 3 Nov`, `From 1 Nov` or `Until 3 Nov`. A range given backwards is read forwards. */
function dates({ from, to }: AuditFilters): string {
  const say = (value: string) => {
    const [year, month, date] = value.split('-').map(Number);
    return listDay(new Date(year, month - 1, date));
  };
  if (!from || !to) return from ? `From ${say(from)}` : `Until ${say(to)}`;
  const [first, last] = from > to ? [to, from] : [from, to];
  return first === last ? say(first) : `${say(first)} to ${say(last)}`;
}

/** A day before it is one whose year is still being typed. */
const FIRST_DAY = '2000-01-01';

function DayField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const [typed, setTyped] = useState(value);
  const [last, setLast] = useState(value);
  if (last !== value) {
    setLast(value);
    setTyped(value);
  }
  return (
    <FormField label={label} className="flex-1">
      {/* No min or max: a range given backwards is read forwards. */}
      <input
        type="date"
        title="A day in your time zone"
        value={typed}
        onChange={({ target }) => {
          setTyped(target.value);
          // While a year is typed the field holds 0002, 0020 and 0202, and no day at all while a
          // part of it is empty.
          if (target.value ? target.value >= FIRST_DAY : !target.validity.badInput)
            onChange(target.value);
        }}
        onBlur={({ target }) => {
          if (target.value < FIRST_DAY) setTyped(value);
        }}
        className="ui-input w-full"
      />
    </FormField>
  );
}

function periodFilter(filters: AuditFilters, change: Change): ListFilter {
  const { period, from, to } = filters;
  const { field, ...filter } = choiceFilter({
    key: 'period',
    label: 'Period',
    value: period,
    initial: '',
    options: PERIODS,
    onChange: (value) =>
      change({ period: value, ...(value === 'dates' ? {} : { from: '', to: '' }) }),
  });
  if (period !== 'dates') return { ...filter, field };
  return {
    ...filter,
    applied: from || to ? dates(filters) : null,
    field: (
      <>
        {field}
        <div className="flex gap-2">
          <DayField label="From" value={from} onChange={(value) => change({ from: value })} />
          <DayField label="To" value={to} onChange={(value) => change({ to: value })} />
        </div>
      </>
    ),
  };
}

export type LinkedName = ReturnType<typeof useLinkedName>;

/** The name of the account that a link opened: the newest row about it has the trail's own. */
export function useLinkedAccount(
  { user }: AuditFilters,
  { page, error }: { page: { entries: AdminAuditLogEntry[] } | null; error: string | null },
): LinkedName {
  const row = page?.entries.find((entry) => entry.target_user_id === user);
  return useLinkedName(user, {
    read: page !== null || error !== null,
    name: row
      ? accountName(user, row.subject_label, since(row.subject_deleted, row.subject_erased))
      : null,
  });
}

const NO_NAMES = { name: null, pending: false };

/** The name of the thing that a link opened: what the console calls it, or an entry about it. */
export function useLinkedObject(
  { object }: AuditFilters,
  { page, error }: { page: { entries: AdminAuditLogEntry[] } | null; error: string | null },
  names: { records: RecordNames; servers: ReadonlyMap<string, string> },
): LinkedName {
  const entry = page?.entries.find(
    ({ target_type: type, target_id: id }) => type === object?.type && id === object.id,
  );
  const said = object && objectFiltered(object, entry, names);
  const linked = useLinkedName(object && `${object.type} ${object.id}`, {
    read:
      said?.namedBy === 'id' ||
      ((page !== null || error !== null) &&
        !names.records.readingServers &&
        !(entry && waitsForName(entry, names.records))),
    name: said && (entry || said.namedBy !== 'entry') ? said.name : null,
  });
  return said ? { ...linked, name: linked.name ?? said.name } : NO_NAMES;
}

/** The account whose history a link opened. */
function accountFilter(
  { user }: AuditFilters,
  { name, pending }: LinkedName,
  change: Change,
): ListFilter[] {
  if (user === null) return [];
  const applied = name ?? shortId(user);
  const onRemove = () => change({ user: null });
  return [linkFilter({ key: 'user', label: 'Only about', applied, pending, onRemove })];
}

/** The thing whose history a link opened. No link has an account too, but an address may. */
function objectFilter(
  { user, object }: AuditFilters,
  { name, pending }: LinkedName,
  change: Change,
): ListFilter[] {
  if (object === null) return [];
  const label = user === null ? 'Only about' : 'And about';
  const onRemove = () => change({ object: null });
  return [linkFilter({ key: 'object', label, applied: name, pending, onRemove })];
}

/** The setting whose changes a link opened. */
function settingFilter({ name, pending }: LinkedName, change: Change): ListFilter[] {
  if (name === null) return [];
  const onRemove = () => change({ setting: null });
  return [linkFilter({ key: 'setting', label: 'Setting', applied: name, pending, onRemove })];
}

/** What the log can be held to besides its search and its views, in the order of the panel. */
export function auditListFilters(
  filters: AuditFilters,
  /** What a link holds the log to, by the names of the rest of the console. */
  { account, object, setting }: Record<'account' | 'object' | 'setting', LinkedName>,
  change: Change,
): ListFilter[] {
  const { category, action } = filters;
  const other = OTHER_KINDS.find((kind) => kind.key === category);
  return [
    ...accountFilter(filters, account, change),
    ...objectFilter(filters, object, change),
    ...settingFilter(setting, change),
    choiceFilter({
      key: 'kind',
      label: 'Kind',
      value: other?.key ?? '',
      initial: '',
      options: [
        { value: '', label: 'Any kind' },
        ...OTHER_KINDS.map(({ key, label }) => ({ value: key ?? '', label })),
      ],
      onChange: (value) => change(withCategory(filters, value || null)),
    }),
    choiceFilter({
      key: 'action',
      label: 'Action',
      value: action,
      initial: '',
      options: [{ value: '', label: 'Any action' }, ...actionOptions(category)],
      applied: actionWords(action),
      searchable: true,
      onChange: (value) => change({ action: value }),
    }),
    textFilter({
      key: 'actor',
      label: 'By',
      value: filters.actor,
      placeholder: 'Name or id',
      maxLength: TEXT_LIMIT,
      onChange: (actor) => change({ actor }),
    }),
    textFilter({
      key: 'target',
      label: 'On',
      value: filters.target,
      placeholder: 'Name or id',
      maxLength: TEXT_LIMIT,
      onChange: (target) => change({ target }),
    }),
    periodFilter(filters, change),
    choiceFilter({
      key: 'automation',
      label: 'Automation',
      about: 'What the service did by itself, and what people changed on their own accounts.',
      value: filters.everyone ? 'shown' : 'hidden',
      initial: 'hidden',
      options: [
        { value: 'hidden', label: 'Hidden' },
        { value: 'shown', label: 'Shown' },
      ],
      onChange: (value) => change({ everyone: value === 'shown' }),
    }),
  ];
}

/** Another kind of change, by its key. An action of the kind before goes with it. */
export function withCategory({ action }: AuditFilters, key: string | null): Partial<AuditFilters> {
  const category = CATEGORY_FILTERS.find((item) => item.key === key)?.key ?? null;
  return { category, action: actionInCategory(action, category) ? action : '' };
}
