import { fullMoment } from '@/components/features/admin/list/listTime';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { formatDuration } from '@/lib/metricFormat';
import { asRecord } from '@/lib/record';
import { shortId } from '@/lib/shortId';

import { agentName } from '../agents/agentNames';
import { countOf, number } from '../shared';
import { accountName, since, type Since } from './actors';
import {
  auditChanges,
  changeField,
  changeValue,
  SETTING_SAVES,
  settingChanges,
  type NamedSetting,
} from './changes';
import { fieldsOf } from './recordedFields';
import type { RecordNames } from './recordNames';

type Details = Record<string, unknown>;

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * One sentence per changed setting. A cleared value falls back to what the scope inherits, so it is
 * named as that.
 */
function hostSettingChanges(
  details: Details,
  definitions: NamedSetting[],
  scope: { where: string; inherited: string },
): string[] {
  return settingChanges(details).map(({ field, before, after: value }) => {
    const label = definitions.find((item) => item.key === field)?.label ?? field;
    const show = (raw: unknown) =>
      count(raw) === null ? scope.inherited : changeValue(raw, field, definitions);
    return count(value) === null
      ? `Reset ${label} ${scope.where} to ${scope.inherited} (was ${show(before)})`
      : `Set ${label} to ${show(value)} ${scope.where} (was ${show(before)})`;
  });
}

/**
 * Most server actions are recorded when the request is queued, before the provider has done
 * anything, and can still fail: those read as requests, never as outcomes.
 */
const FIXED: Record<string, string> = {
  'agent.database.backup.download': 'Downloaded a database backup',
  'agent.database.pgadmin.open': 'Opened pgAdmin',
  'agent.database.pgadmin.setup': 'Set up pgAdmin',
  'agent.settings.update': 'Changed application settings',
  'agent.settings.test_alert': 'Sent a test alert',
  'agent.source_control.github_app_created': 'Created the GitHub App',
  'agent.compute.profile.create': 'Added a server setup',
  'agent.compute.profile.remove': 'Removed a server setup',
  'agent.compute.cloudlab_autoscaling.set': 'Changed auto-scaling',
  'agent.compute.server.remove': 'Removed a server from the inventory',
  'agent.compute.server.force_remove':
    'Forced a server’s removal without the provider’s confirmation that its machine is gone',
  'agent.compute.allocation.rotate': 'Requested replacing a server',
  'agent.compute.operation.confirm_absent':
    'Confirmed a server operation left nothing behind at the provider',
  'agent.local_broadcast.cancel': 'Cancelled a scheduled mail to accounts',
  'agent.compute.profile.automatic_create': 'Prepared server setups automatically',
  'agent.compute.cloudlab_defaults.set': 'Changed CloudLab defaults',
  'agent.compute.defaults.set': 'Changed the values new servers start from',
  'agent.compute.ssh_key.set': 'Changed the SSH key new servers sign in with',
  'agent.compute.server_setup.set': 'Changed the Server setup values',
  'agent.compute.chameleon_defaults.set': 'Changed Chameleon defaults',
  'agent.compute.allocation.policy': 'Changed a server’s lease policy',
  'agent.compute.server.add': 'Requested a new server',
  'agent.compute.server.preflight': 'Requested a check of a server before adding it',
  'agent.compute.allocation.import': 'Requested importing an existing server',
  'agent.compute.allocation.extend': 'Requested a lease extension',
  'agent.compute.allocation.retire': 'Requested releasing a server',
  'agent.compute.autoscaling.retry': 'Let auto-scaling try again after failed servers',
  'agent.compute.operation.retry': 'Requested a retry of a server operation',
  'agent.compute.operation.cancel': 'Requested cancelling a server operation',
  'agent.compute.operation.resolve': 'Requested resolving a server operation by hand',
};

/**
 * A refused measurement Start or Stop is read from the details too: some rows recorded it with
 * `success` true.
 */
export function auditOutcome(
  entry: AdminAuditLogEntry,
): 'done' | 'replayed' | 'refused' | 'failed' {
  const recorded = asRecord(entry.details).outcome;
  if (entry.outcome === 'refused' || recorded === 'refused') return 'refused';
  if (entry.outcome === 'failed') return 'failed';
  return entry.outcome === 'replayed' || recorded === 'replayed' ? 'replayed' : 'done';
}

/**
 * What came of a request recorded before it ran; null for a row that recorded its own result. `say`
 * words how long it took.
 */
export function describeResult(entry: AdminAuditLogEntry, say = formatDuration): string | null {
  if (entry.outcome !== 'requested') return null;
  if (entry.result === null) return 'Still in progress';
  if (entry.result === 'unrecorded') return 'Outcome no longer recorded';
  const later = entry.result_at ? ` ${after(entry.created_at, entry.result_at, say)} later` : '';
  if (entry.result === 'applied') return `Completed${later}`;
  if (entry.result === 'failed') return `Failed${later}`;
  return 'Cancelled';
}

/**
 * A running server operation renews its lease every 20 seconds, and one waiting to be tried again
 * waits at most ten minutes, so six hours without a change means it is stuck.
 */
export const STALE_AFTER_HOURS = 6;

/**
 * When the last news of a request still in progress came, once it is stale. Without an operation to
 * read (a sandbox deletion), it counts from the request itself.
 */
export function describeStale(
  entry: AdminAuditLogEntry,
  now: number = Date.now(),
): { since: string; age: string } | null {
  if (entry.outcome !== 'requested' || entry.result !== null) return null;
  const since = entry.progress_at ?? entry.created_at;
  const time = Date.parse(since);
  if (!Number.isFinite(time) || now - time < STALE_AFTER_HOURS * 3_600_000) return null;
  return { since, age: after(since, new Date(now).toISOString()) };
}

/**
 * `replayed` is a retried request id, or a Stop with nothing running: the control did not change,
 * and an experiment started since may still be running.
 */
function measurementChange(state: 'on' | 'off', details: Details): string {
  if (details.outcome === 'refused') {
    const reason = text(details.reason);
    return reason
      ? `Tried to turn measurements ${state} (refused: ${reason})`
      : `Tried to turn measurements ${state} (refused)`;
  }
  if (details.outcome === 'replayed') {
    return `Asked to turn measurements ${state} again; nothing changed`;
  }
  return `Turned measurements ${state}`;
}

function domain(details: Details): string {
  const name = text(details.domain) ?? 'a domain';
  return details.wildcard === true ? `*.${name}` : name;
}

/** `Runner host drain`. */
export function actionWords(action: string): string {
  const words = action.replace(/^agent\./, '').replace(/[._]/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

type Sentence = (row: {
  details: Details;
  host: string;
  definitions: NamedSetting[];
  entry: AdminAuditLogEntry;
  names?: RecordNames;
}) => string;

function after(from: string, to: string, say = formatDuration): string {
  const length = Date.parse(to) - Date.parse(from);
  return (length >= 60_000 && say(length)) || 'moments';
}

function subject(entry: AdminAuditLogEntry): string {
  return accountName(
    entry.target_user_id,
    entry.subject_label,
    since(entry.subject_deleted, entry.subject_erased),
  );
}

function sandbox(entry: AdminAuditLogEntry, details: Details): string {
  const id = text(details.sandbox_id) ?? entry.target_id;
  return entry.target_user_id ? `${subject(entry)}’s sandbox ${id}` : `sandbox ${id}`;
}

/** The stored `delete` and `resume` read as the console names them. */
const ACCOUNT: Record<string, (who: string) => string> = {
  approve: (who) => `Approved ${who}`,
  reject: (who) => `Declined ${who}’s application`,
  revoke: (who) => `Revoked ${who}’s access to Agent`,
  suspend: (who) => `Suspended ${who}`,
  restore: (who) => `Lifted the suspension of ${who}`,
  grant_admin: (who) => `Made ${who} an administrator`,
  revoke_admin: (who) => `Removed ${who}’s administrator access`,
  delete: (who) => `Closed account ${who}`,
  resume: (who) => `Reopened account ${who}`,
  annotate: (who) => `Edited the note or suspension message of ${who}`,
  erase: (who) => `Erased ${who} and all of its data`,
  transfer_team: (who) => `Handed ${who}’s team to another member`,
  setup_admin: (who) => `Created the first administrator, ${who}`,
  import: (who) => `Imported ${who} from another service, approved`,
  signup: (who) => `${who} signed up`,
  password_set: (who) => `${who} set a password`,
  password_change: (who) => `${who} changed its password`,
  request_bind_email: (who) => `${who} asked to add an email address`,
  bind_phone: (who) => `${who} added a phone number`,
  remove_phone: (who) => `${who} removed its phone number`,
  link_provider: (who) => `${who} linked a sign-in provider`,
  unlink_provider: (who) => `${who} unlinked a sign-in provider`,
  reclaim: (who) => `${who} was reclaimed with a password reset`,
  self_delete: (who) => `${who} closed its own account`,
};

/** "since closed" after these would be noise. */
const CLOSING = new Set(['delete', 'self_delete']);

/** What an account row adds about its account's fate: nothing the row already says. */
function sinceRow(name: string, entry: AdminAuditLogEntry): Since {
  const gone = since(entry.subject_deleted, entry.subject_erased);
  if (name === 'erase' || (gone === 'closed' && CLOSING.has(name))) return null;
  return gone;
}

const ACCOUNT_SENTENCES: Record<string, Sentence> = Object.fromEntries(
  Object.entries(ACCOUNT).map(([name, sentence]) => [
    `agent.local_account.${name}`,
    ({ entry }) =>
      sentence(accountName(entry.target_user_id, entry.subject_label, sinceRow(name, entry))),
  ]),
);

function providedConnection(details: Details): string {
  const name = text(details.name);
  return name ? `provided model connection ${name}` : 'a provided model connection';
}

const PROVIDED_FIELD_NAMES: Record<string, string> = {
  name: 'name',
  base_url: 'Base URL',
  models: 'models',
  model_notes: 'model descriptions',
};

/** The key itself is never recorded: a rotation says only that it happened. */
const PROVIDED_SENTENCES: Record<string, Sentence> = {
  'agent.operator_model_connection.create': ({ details }) => {
    const models = Array.isArray(details.models) ? details.models.length : null;
    const listed = models === null ? '' : ` with ${models} model${models === 1 ? '' : 's'}`;
    return `Added ${providedConnection(details)}${listed}, disabled`;
  },
  'agent.operator_model_connection.update': ({ details }) => {
    const changed = Array.isArray(details.changed) ? details.changed.map(String) : [];
    const fields = changed.map((field) => PROVIDED_FIELD_NAMES[field] ?? field).join(', ');
    return fields
      ? `Changed ${providedConnection(details)}: ${fields}`
      : `Changed ${providedConnection(details)}`;
  },
  'agent.operator_model_connection.rotate_key': ({ details }) =>
    `Replaced the API key of ${providedConnection(details)}`,
  'agent.operator_model_connection.enable': ({ details }) =>
    `Enabled ${providedConnection(details)}`,
  'agent.operator_model_connection.disable': ({ details }) =>
    `Disabled ${providedConnection(details)}`,
  'agent.operator_model_connection.delete': ({ details }) =>
    `Deleted ${providedConnection(details)}`,
};

/** A number, `no limit` or `default`, as recorded. */
function runningTurns(value: unknown): string {
  const cap = asRecord(value).running_turns;
  if (count(cap) !== null) return String(cap);
  return cap === 'no limit' ? 'no limit' : 'the default';
}

function tokenName(details: Details, entry: AdminAuditLogEntry): string {
  return text(details.name) ?? text(details.token_id) ?? entry.target_id;
}

/** How long one shared-token entry stands for. */
function windowLength(details: Details): string {
  const seconds = count(details.window_s) ?? 3_600;
  return seconds === 3_600 ? 'hour' : (formatDuration(seconds * 1000) ?? 'hour');
}

const TOKEN_SENTENCES: Record<string, Sentence> = {
  'agent.admin_token.create': ({ details, entry }) => {
    const scope = text(details.scope);
    const what = scope ? ` with the ${scope} scope` : '';
    return `Created admin token ${tokenName(details, entry)}${what}, owned by ${subject(entry)}`;
  },
  'agent.admin_token.revoke': ({ details, entry }) =>
    `Revoked admin token ${tokenName(details, entry)}, owned by ${subject(entry)}`,
  'agent.admin_token.shared_use': ({ details }) => {
    const call = [text(details.method), text(details.route)].filter(Boolean).join(' ');
    const first = call ? ` for ${call}` : '';
    // Behind a proxy one address is many clients', so the row stands for one User-Agent there.
    const client = text(details.user_agent_hash) ? 'address and User-Agent' : 'address';
    return `Used the shared recovery token${first}. Further uses from the same ${client} in the next ${windowLength(details)} are not listed`;
  },
};

/** The log has only the ID of an account or a key, on purpose. */
function connection(
  done: string,
  { target_id: id }: AdminAuditLogEntry,
  names?: RecordNames,
): string {
  const named = names?.known.get(id);
  if (named)
    return `${done} the ${named.kind === 'key' ? 'SSH key' : 'cloud account'} ${named.name}`;
  const since = done !== 'Removed' && names?.gone.has(id) ? ' (removed)' : '';
  return `${done} the cloud account or SSH key ${shortId(id)}${since}`;
}

const SENTENCES: Record<string, Sentence> = {
  ...ACCOUNT_SENTENCES,
  ...PROVIDED_SENTENCES,
  'agent.local_account.set_running_turns': ({ details, entry }) =>
    `Set ${subject(entry)}’s running turns limit to ${runningTurns(details.to)} (was ${runningTurns(details.from)})`,
  ...TOKEN_SENTENCES,
  'agent.compute.connection.create': ({ entry, names }) => connection('Added', entry, names),
  'agent.compute.connection.update': ({ entry, names }) => connection('Updated', entry, names),
  'agent.compute.connection.remove': ({ entry, names }) => connection('Removed', entry, names),
  'agent.local_login_events.purge': ({ details, entry }) => {
    const before = text(details.before);
    if (before) {
      const deleted = count(details.deleted);
      const records = deleted === 1 ? 'sign-in record' : 'sign-in records';
      return `Deleted ${number(deleted)} ${records} from before ${fullMoment(before)}`;
    }
    // One written before the moment was recorded.
    const days = count(details.older_than_days);
    const age = days === null ? '' : ` older than ${countOf(days, 'day', 'days')}`;
    return entry.target_user_id
      ? `Purged ${subject(entry)}’s sign-in history${age}`
      : `Purged everyone’s sign-in history${age}`;
  },
  'agent.local_broadcast.create': ({ details }) => {
    const recipients = count(details.recipients);
    return recipients === null
      ? 'Sent mail to accounts'
      : `Sent mail to ${recipients} account${recipients === 1 ? '' : 's'}`;
  },
  'agent.local_signup_domain.add': ({ details }) => `Allowed sign-up from ${domain(details)}`,
  'agent.local_signup_domain.remove': ({ details }) =>
    `Stopped allowing sign-up from ${domain(details)}`,
  'agent.runtime_version.upgrade': ({ details }) => {
    const agent = agentName(text(details.runtime) ?? 'agent');
    const version = text(details.version);
    return version ? `Upgraded ${agent} to ${version}` : `Upgraded ${agent}`;
  },
  'agent.sandbox.archive': ({ details, entry }) =>
    `Hid ${sandbox(entry, details)} from the inventory`,
  'agent.sandbox.restore': ({ details, entry }) =>
    `Showed ${sandbox(entry, details)} in the inventory again`,
  'agent.sandbox.restore_checkpoint': ({ details, entry }) =>
    `Allowed ${sandbox(entry, details)} to be restored from its checkpoint again`,
  'agent.sandbox.delete.requested': ({ details, entry }) =>
    `Requested deleting ${sandbox(entry, details)}`,
  'agent.sandbox.delete.retry_resumed': ({ details, entry }) =>
    `Resumed deleting ${sandbox(entry, details)}`,
  'agent.database.query': ({ details }) => {
    const table = text(details.table);
    return table ? `Queried database table ${table}` : 'Queried the database';
  },
  'agent.sandbox_archive_settings.set': ({ details }) => {
    const enabled = auditChanges(details).find((change) => change.field === 'enabled');
    if (enabled?.after === true) return 'Enabled sandbox archives';
    if (enabled?.after === false) return 'Disabled sandbox archives';
    return 'Changed sandbox archive settings';
  },
  'agent.host_settings.set': ({ details, definitions }) => {
    const lines = hostSettingChanges(details, definitions, {
      where: 'for all servers',
      inherited: 'the deployment default',
    });
    return lines.length > 0 ? lines.join('; ') : 'Changed sandbox settings for all servers';
  },
  'agent.runner_host.set_settings': ({ details, host, definitions }) => {
    const lines = hostSettingChanges(details, definitions, {
      where: `on ${host}`,
      inherited: 'the value of every server',
    });
    return lines.length > 0 ? lines.join('; ') : `Changed sandbox settings on ${host}`;
  },
  'agent.runtime_version.set': ({ details }) => {
    const agent = agentName(text(details.runtime) ?? 'agent');
    const next = text(details.new_version);
    const previous = text(details.old_version) ?? 'the server default';
    return next
      ? `Switched new ${agent} sandboxes to ${next} (was ${previous})`
      : `Put new ${agent} sandboxes back on the server default (was ${previous})`;
  },
  'agent.runner_host.set_active': ({ details }) => {
    const next = text(details.new_host);
    return next ? `Sent new sandboxes to ${next}` : 'Let new sandboxes go to any available server';
  },
  'agent.runner_host.set_slots': ({ details, host }) => {
    // Earlier rows name the two numbers instead.
    const change = settingChanges(details).find(({ field }) => field === 'slots');
    const next = count(change ? change.after : details.new_slots);
    const previous = count(change ? change.before : details.old_slots);
    return next === null
      ? `Put ${host} back on the number of turns at once from its installation`
      : `Set ${host} to ${countOf(next, 'turn', 'turns')} at once (was ${previous ?? 'the number from its installation'})`;
  },
  'agent.runner_host.drain': ({ host }) => `Paused new work on ${host}`,
  'agent.runner_host.undrain': ({ host }) => `Resumed new work on ${host}`,
  'agent.runner_host.remove': ({ details, host }) =>
    details.force === true && details.reason === 'gone'
      ? `Removed ${host} from the pool after it went silent`
      : details.force === true
        ? `Removed ${host} from the pool while it was running work`
        : `Removed ${host} from the pool`,
  'agent.runner_host.forget': ({ host }) => `Forgot ${host}`,
  'agent.runner_host.enroll_token_issued': ({ host }) => `Issued an enrollment token for ${host}`,
  'agent.sandbox.stop': ({ details, host, entry }) =>
    `Requested stopping ${sandbox(entry, details)} on ${host}`,
  'agent.profiling.start': ({ details }) => measurementChange('on', details),
  'agent.profiling.stop': ({ details }) => measurementChange('off', details),
};

const HOSTS = ['host', 'new_host'];

/** The details with each server under the name the rest of the console gives it. */
function withServerNames(details: Details, names?: RecordNames): Details {
  const named = HOSTS.flatMap((key) => {
    const name = names?.known.get(String(details[key]))?.name;
    return name ? [[key, name]] : [];
  });
  return { ...details, ...Object.fromEntries(named) };
}

export function describeAuditEntry(
  entry: AdminAuditLogEntry,
  definitions: NamedSetting[] = [],
  names?: RecordNames,
): string {
  const sentence = SENTENCES[entry.action];
  if (sentence) {
    const details = withServerNames(asRecord(entry.details), names);
    const host = text(details.host) ?? 'a server';
    return sentence({ details, host, definitions: fieldsOf(entry, definitions), entry, names });
  }
  return FIXED[entry.action] ?? actionWords(entry.action);
}

/** A setting's name, or the key of one that has none, read as words. */
function fieldName(field: string, fields: NamedSetting[], definitions: NamedSetting[]): string {
  const name = changeField(field, fields, definitions);
  return name === field ? field.replace(/[._]/g, ' ') : name;
}

interface RecordedChange {
  key: string;
  field: string;
  before: string;
  after: string;
  /** What was added to a list and taken from it. */
  moved?: string;
}

/** The values an entry changed, each with its field, by its key and as it is called. */
export function recordedChanges(
  entry: AdminAuditLogEntry,
  definitions: NamedSetting[],
  names?: RecordNames,
): RecordedChange[] {
  const save = SETTING_SAVES[entry.action];
  const fields = fieldsOf(entry, definitions);
  const show = (value: unknown, field: string) =>
    value === null && save?.cleared ? save.cleared : changeValue(value, field, fields, names);
  return auditChanges(entry.details).map(({ field, before, after: value, moved }) => ({
    key: field,
    field: fieldName(field, fields, definitions),
    before: show(before, field),
    after: show(value, field),
    moved,
  }));
}

/** `4 GiB → 8 GiB`. Of a list, `Added lab.edu`. */
const change = ({ before, after: value, moved }: Omit<RecordedChange, 'key' | 'field'>) =>
  moved ?? `${before} → ${value}`;

/** Each in a line, `Memory: 4 GiB → 8 GiB`, without the number of the document's revision. */
export const changesInWords = (...entry: Parameters<typeof recordedChanges>): string[] =>
  recordedChanges(...entry)
    .filter(({ key }) => key !== 'revision')
    .map((one) => `${one.field}: ${change(one)}`);

/** An entry as a list has it. */
export interface ListedEntry {
  what: string;
  /** The account it was about, or the servers whose setting it was, where `what` has neither. */
  target: string | null;
  /**
   * `4 GiB → 8 GiB`, or `Memory: 4 GiB → 8 GiB` for each of several, where `what` has none. Of a
   * list, `Added lab.edu`.
   */
  values: string[];
}

/**
 * What an entry says in a list, the Audit log and any other, so that a change reads the same in
 * all of them. `describeAuditEntry` says it in one sentence, for an export.
 */
export function describeRow(
  entry: AdminAuditLogEntry,
  definitions: NamedSetting[] = [],
  names?: RecordNames,
): ListedEntry {
  const each = changesInWords(entry, definitions, names);
  const save = SETTING_SAVES[entry.action];
  if (save && each.length > 0) {
    const { host } = withServerNames(asRecord(entry.details), names);
    const [first] = recordedChanges(entry, definitions, names);
    const one = each.length === 1;
    return {
      what: `Changed ${one ? first.field : `${each.length} settings`}`,
      target: save.on(text(host) ?? 'One server'),
      values: one ? [change(first)] : each,
    };
  }
  const what = describeAuditEntry(entry, definitions, names);
  const target = entry.target_label;
  const general = entry.action in FIXED || entry.action === 'agent.sandbox_archive_settings.set';
  return {
    what,
    target: target && !what.includes(target) ? target : null,
    values: general ? each : [],
  };
}
