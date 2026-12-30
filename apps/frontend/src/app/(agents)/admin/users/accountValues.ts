// What administrators set for one account: its own limit on running turns, their note, and what a
// suspended account is told. They are saved in one request, or not at all.
import type {
  Change,
  Conflict,
  SavedAt,
  SaveOutcome,
  SettingField,
  SettingValue,
} from '@/components/features/admin/values/types';
import { saveAccountValues, type AccountValues } from '@/lib/api/accountAdmin';
import type { AccountEntry, RunningTurns } from '@/lib/api/accounts';
import type { Translator } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

import { accountNow, answered, AnswerLost } from './answer';

/** As the control plane accepts. */
const MAX_LIMIT = 10_000;
const MAX_CHARACTERS = 2000;

const CAP = 'running_turns';

/** The fields of `account`, which has none once it is erased. */
export function fieldsOf(account: AccountEntry, t: Translator): SettingField[] {
  if (account.erased_at) return [];
  const document = account.id;
  const text = (key: string): Omit<SettingField, 'label'> => ({
    document,
    key,
    path: [t('adminAccounts.heading.notes')],
    kind: 'longText',
    default: '',
    maximumLength: MAX_CHARACTERS,
    ownOnly: true,
  });
  const cap: SettingField = {
    document,
    key: CAP,
    label: t('adminAccounts.runningTurns.label'),
    description: t('adminAccounts.runningTurns.about'),
    path: [t('adminAccounts.heading.limits')],
    kind: 'number',
    default: 0,
    minimum: 0,
    maximum: MAX_LIMIT,
    integer: true,
    zero: t('adminAccounts.runningTurns.unlimited'),
    appliesTo: t('adminAccounts.runningTurns.appliesTo'),
    ownOnly: true,
  };
  return [
    ...(account.running_turns ? [cap] : []),
    {
      ...text('admin_note'),
      label: t('adminAccounts.notes.note'),
      description: t('adminAccounts.notes.noteAbout'),
    },
    {
      ...text('suspension_message'),
      label: t('adminAccounts.notes.message'),
      description: t('adminAccounts.notes.messageAbout'),
    },
  ];
}

/** The number for everybody. 0 is no limit, as in the settings. */
const forAll = (cap: RunningTurns) => cap.default_limit ?? 0;

/** What the account has for the field `key`. */
export function savedIn(account: AccountEntry, key: string): SavedAt {
  const revision = account.waitlist.version;
  const cap = account.running_turns;
  if (key === CAP && cap) {
    const own = cap.mode !== 'default';
    const value = own ? (cap.limit ?? 0) : forAll(cap);
    return { value, everyServer: forAll(cap), own, revision };
  }
  const { admin_note, suspension_message } = account;
  return { value: { admin_note, suspension_message }[key] ?? '', revision };
}

/** The control plane saves a text without the spaces around it. */
const plain = (value: SettingValue) => (typeof value === 'string' ? value.trim() : value);

/** Whether `account` has what the change sets. */
function hasIt(account: AccountEntry, { key, to }: Change) {
  const { value, own } = savedIn(account, key);
  if (to === null) return own === undefined ? value === '' : !own;
  return plain(value) === plain(to) && own !== false;
}

function valuesOf(changes: Change[]): AccountValues {
  return Object.fromEntries(
    changes.map(({ key, to }) => {
      if (key !== CAP || to === null) return [key, to];
      return [key, to === 0 ? { mode: 'unlimited' } : { mode: 'limited', limit: Number(to) }];
    }),
  );
}

/** What the account has in place of what was reviewed. */
function conflictsIn(account: AccountEntry, changes: Change[]): Conflict[] {
  return changes.flatMap(({ document, key, from }) => {
    const { value, own, revision } = savedIn(account, key);
    if (plain(value) === plain(from)) return [];
    return [{ document, key, value: own === false ? null : value, revision }];
  });
}

/** How often the account may have changed elsewhere between two requests. */
const TRIES = 3;

/**
 * Saves `changes` over what was reviewed. Where the account has changed otherwise meanwhile, by a
 * decision or in a field that is not among them, they are saved all the same.
 */
export async function saveOver(
  account: AccountEntry,
  changes: Change[],
  note: string,
  /** Takes the account as it was read or saved. */
  keep: (account: AccountEntry) => void,
  t: Translator,
): Promise<SaveOutcome> {
  const { id } = account;
  let now = account;
  for (let left = TRIES; left > 0; left -= 1) {
    // One whose answer was lost may be there already.
    const missing = changes.filter((change) => !hasIt(now, change));
    const conflicts = conflictsIn(now, missing);
    if (conflicts.length) return { conflicts };
    const replaced = missing.map(({ key }) => {
      const { value, own } = savedIn(now, key);
      return { key, previous: own === false ? null : value };
    });
    const saved = () => ({
      saved: [{ document: id, revision: now.waitlist.version, replaced }],
    });
    if (!missing.length) return saved();
    const { version } = now.waitlist;
    const values = { ...valuesOf(missing), ...(note && { note }), expected_version: version };
    try {
      now = await answered((signal) => saveAccountValues(id, values, signal));
      keep(now);
      return saved();
    } catch (cause) {
      const lost = cause instanceof AnswerLost;
      if (!lost && !(cause instanceof APIError && cause.code === 'version_conflict')) throw cause;
      const read = await accountNow(id);
      if (!read) return { failed: t('adminAccounts.lost.unread'), lost };
      keep(read);
      now = read;
      // The request may still be on its way: it is the administrator's to send again.
      if (lost && !changes.every((change) => hasIt(read, change))) {
        return { failed: t('adminAccounts.values.lost'), lost };
      }
    }
  }
  return { failed: t('adminAccounts.values.busy') };
}
