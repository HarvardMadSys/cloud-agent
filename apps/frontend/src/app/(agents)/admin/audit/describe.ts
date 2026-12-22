// What an audit entry says, as one sentence an admin can read.
//
// A separate module because `page.tsx` may not export anything else (see
// `hosts/format.ts`). The raw action and its details stay one click away on the
// page; this is the line that has to make sense without them.

import type { AdminAuditActor, AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import { shortId } from '@/lib/shortId';

import { countOf } from '../hosts/format';
import { formatSettingValue } from '../hosts/settings';
import { agentName } from '../settings/AgentVersions';

type Details = Record<string, unknown>;

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function flag(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null;
}

function record(value: unknown): Details {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Details)
    : {};
}

/**
 * One sentence per changed setting: "Set Turn time limit to 2 h for all
 * servers (was 1 h)". `where` is "for all servers" or "on <host>"; a cleared
 * value falls back to what the scope inherits, so it is named as that.
 */
function settingChanges(
  details: Details,
  definitions: HostSettingDefinition[],
  scope: { where: string; inherited: string },
): string[] {
  const old = record(details.old_values);
  return Object.entries(record(details.changes)).map(([key, value]) => {
    const definition = definitions.find((item) => item.key === key);
    const label = definition?.label ?? key;
    const show = (raw: unknown) => {
      const number = count(raw);
      if (number === null) return scope.inherited;
      return definition ? formatSettingValue(definition, number) : String(number);
    };
    return count(value) === null
      ? `Reset ${label} ${scope.where} to ${scope.inherited} (was ${show(old[key])})`
      : `Set ${label} to ${show(value)} ${scope.where} (was ${show(old[key])})`;
  });
}

/**
 * Sentences that need nothing from the details.
 *
 * Most server actions are recorded when the request is queued (the route
 * answers 202), long before the provider has done anything, and the operation
 * can still fail. Those read as requests, never as outcomes. Connection
 * changes and the lease policy are applied before they are recorded.
 */
const FIXED: Record<string, string> = {
  'agent.database.backup.download': 'Downloaded a database backup',
  'agent.database.pgadmin.open': 'Opened pgAdmin',
  'agent.database.pgadmin.setup': 'Set up pgAdmin',
  'agent.settings.update': 'Changed application settings',
  'agent.source_control.github_app_created': 'Created the GitHub App',
  'agent.compute.connection.create': 'Added a server connection',
  'agent.compute.connection.update': 'Updated a server connection',
  'agent.compute.connection.remove': 'Removed a server connection',
  'agent.compute.profile.create': 'Added a server setup',
  'agent.compute.profile.remove': 'Removed a server setup',
  'agent.compute.cloudlab_autoscaling.set': 'Changed autoscaling',
  'agent.compute.server.remove': 'Removed a server from the inventory',
  'agent.compute.server.force_remove':
    "Forced a server's removal, stating its machine is gone without the provider's confirmation",
  'agent.compute.allocation.rotate': 'Requested replacing a server',
  'agent.compute.operation.confirm_absent':
    'Confirmed a server operation left nothing behind at the provider',
  'agent.local_broadcast.cancel': 'Cancelled a scheduled mail to accounts',
  'agent.compute.profile.automatic_create': 'Prepared server setups automatically',
  'agent.compute.cloudlab_defaults.set': 'Changed CloudLab defaults',
  'agent.compute.ssh_key.set': 'Changed the SSH key every server signs in with',
  'agent.compute.chameleon_defaults.set': 'Changed Chameleon defaults',
  'agent.compute.allocation.policy': "Changed a server's lease policy",
  'agent.compute.server.add': 'Requested a new server',
  'agent.compute.server.preflight': 'Requested a check of a server before adding it',
  'agent.compute.allocation.import': 'Requested importing an existing server',
  'agent.compute.allocation.extend': 'Requested a lease extension',
  'agent.compute.allocation.retire': 'Requested releasing a server',
  'agent.compute.operation.retry': 'Requested a retry of a server operation',
  'agent.compute.operation.cancel': 'Requested cancelling a server operation',
  'agent.compute.operation.resolve': 'Requested resolving a server operation by hand',
};

/**
 * Whether a recorded action took effect.
 *
 * Measurement Start and Stop record an ``outcome``: ``applied`` changed the
 * control, ``replayed`` answered a repeat without changing anything, and
 * ``refused`` changed nothing either. ``refused`` comes from the details, not
 * from ``success``: refusals were recorded with ``success`` true before that
 * was fixed, and those rows must not read as measurements turned on or off.
 */
export function auditOutcome(
  entry: AdminAuditLogEntry,
): 'done' | 'replayed' | 'refused' | 'failed' {
  const recorded = record(entry.details).outcome;
  if (entry.outcome === 'refused' || recorded === 'refused') return 'refused';
  if (entry.outcome === 'failed') return 'failed';
  return entry.outcome === 'replayed' || recorded === 'replayed' ? 'replayed' : 'done';
}

/**
 * What came of a request recorded before it ran: "Completed 2 min later",
 * "Failed 3 h later", "Cancelled", or "Still in progress". ``null`` for a row
 * that recorded its own result.
 */
export function describeResult(entry: AdminAuditLogEntry): string | null {
  if (entry.outcome !== 'requested') return null;
  if (entry.result === null) return 'Still in progress';
  const later = entry.result_at ? ` ${after(entry.created_at, entry.result_at)} later` : '';
  if (entry.result === 'applied') return `Completed${later}`;
  if (entry.result === 'failed') return `Failed${later}`;
  return 'Cancelled';
}

/**
 * How long a request may go without news before the page calls it stale: six
 * hours. A server operation at work changes far more often: a running one
 * renews its lease every 20 seconds, and one waiting to be tried again waits
 * at most ten minutes. One that has not changed in six hours is blocked, waits
 * for an administrator, or is no longer being worked on.
 */
export const STALE_AFTER_HOURS = 6;

/**
 * A request still in progress that has had no news for
 * {@link STALE_AFTER_HOURS}: when the news last came, and how long ago, "21 h".
 * The news is the server operation's last change; a request with none to read
 * (a sandbox deletion, an operation whose record is gone) counts from the
 * request itself.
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
 * A measurement Start or Stop, by what it did.
 *
 * ``replayed`` is a retried request id, or a Stop with nothing running (a
 * double click): either way the control did not change, so it must not read
 * as measurements turned on or off — an experiment started since may still
 * be running.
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

/** A sign-up domain as an administrator entered it. */
function domain(details: Details): string {
  const name = text(details.domain) ?? 'a domain';
  return details.wildcard === true ? `*.${name}` : name;
}

/**
 * An action in words rather than dotted, `Runner host drain`: the sentence of
 * an action this page has none for, and its name in the Action filter.
 */
export function actionWords(action: string): string {
  const words = action.replace(/^agent\./, '').replace(/[._]/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

type Sentence = (
  details: Details,
  host: string,
  definitions: HostSettingDefinition[],
  entry: AdminAuditLogEntry,
) => string;

/** How long after the row its result came, as "2 min" or "3 h". */
function after(from: string, to: string): string {
  const seconds = Math.max(0, (new Date(to).getTime() - new Date(from).getTime()) / 1000);
  if (seconds < 60) return 'moments';
  if (seconds < 3_600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3_600)} h`;
  return `${Math.floor(seconds / 86_400)} d`;
}

/** What became of an account after a row was written: closed, erased, or neither. */
export type Since = 'closed' | 'erased' | null;

/**
 * An account's fate from the row's flags. The stored `deleted` state is what
 * the console calls closed, and an erased account keeps it, so erased is read
 * first.
 */
export function since(deleted = false, erased = false): Since {
  if (erased) return 'erased';
  return deleted ? 'closed' : null;
}

/**
 * An account as a sentence names it: its name when the row was written, with
 * the end of its id, because an erased account's name can belong to a new
 * account, and accounts made together share the start of theirs. One with no
 * name recorded is Unnamed user, never its bare id.
 */
export function accountName(id: string | null, label: string | null, gone: Since = null): string {
  if (id === null) return label ?? 'an account';
  const name = `${label || 'Unnamed user'} (${shortId(id)})`;
  return gone ? `${name}, since ${gone}` : name;
}

/** The account a row is about. */
function subject(entry: AdminAuditLogEntry): string {
  return accountName(
    entry.target_user_id,
    entry.subject_label,
    since(entry.subject_deleted, entry.subject_erased),
  );
}

/** Whose sandbox, and which. */
function sandbox(entry: AdminAuditLogEntry, details: Details): string {
  const id = text(details.sandbox_id) ?? entry.target_id;
  return entry.target_user_id ? `${subject(entry)}'s sandbox ${id}` : `sandbox ${id}`;
}

/**
 * Administrators deciding about an account. The stored `delete` and `resume`
 * keep their keys; their rows, older ones included, read as the console now
 * names them: Close account and Reopen account.
 */
const ACCOUNT: Record<string, (who: string) => string> = {
  approve: (who) => `Approved ${who}`,
  reject: (who) => `Rejected ${who}'s application`,
  revoke: (who) => `Revoked ${who}'s access to Agent`,
  suspend: (who) => `Suspended ${who}`,
  restore: (who) => `Lifted the suspension of ${who}`,
  grant_admin: (who) => `Made ${who} an administrator`,
  revoke_admin: (who) => `Removed ${who}'s administrator access`,
  delete: (who) => `Closed account ${who}`,
  resume: (who) => `Reopened account ${who}`,
  annotate: (who) => `Edited the note or suspension message of ${who}`,
  erase: (who) => `Erased ${who} and all of its data`,
  transfer_team: (who) => `Handed ${who}'s team to another member`,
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

/** Actions that close the account themselves; "since closed" after them would be noise. */
const CLOSING = new Set(['delete', 'self_delete']);

/**
 * What an account row adds about its account's fate: nothing the row already
 * says. A closing row about an account erased since still says so.
 */
function sinceRow(name: string, entry: AdminAuditLogEntry): Since {
  const gone = since(entry.subject_deleted, entry.subject_erased);
  if (name === 'erase' || (gone === 'closed' && CLOSING.has(name))) return null;
  return gone;
}

const ACCOUNT_SENTENCES: Record<string, Sentence> = Object.fromEntries(
  Object.entries(ACCOUNT).map(([name, sentence]) => [
    `agent.local_account.${name}`,
    (_details: Details, _host: string, _defs: HostSettingDefinition[], entry: AdminAuditLogEntry) =>
      sentence(accountName(entry.target_user_id, entry.subject_label, sinceRow(name, entry))),
  ]),
);

/** A provided connection as an audit sentence names it: by the name recorded with the action. */
function providedConnection(details: Details): string {
  const name = text(details.name);
  return name ? `provided model connection ${name}` : 'a provided model connection';
}

/** The fields an edit changed, in the words the settings form uses. */
const PROVIDED_FIELD_NAMES: Record<string, string> = {
  name: 'name',
  base_url: 'Base URL',
  models: 'models',
  model_notes: 'model descriptions',
};

/**
 * Connections to models the deployment provides. The key itself is never
 * recorded: a rotation says only that it happened.
 */
const PROVIDED_SENTENCES: Record<string, Sentence> = {
  'agent.operator_model_connection.create': (details) => {
    const models = Array.isArray(details.models) ? details.models.length : null;
    const listed = models === null ? '' : ` with ${models} model${models === 1 ? '' : 's'}`;
    return `Added ${providedConnection(details)}${listed}, disabled`;
  },
  'agent.operator_model_connection.update': (details) => {
    const changed = Array.isArray(details.changed) ? details.changed.map(String) : [];
    const fields = changed.map((field) => PROVIDED_FIELD_NAMES[field] ?? field).join(', ');
    return fields
      ? `Changed ${providedConnection(details)}: ${fields}`
      : `Changed ${providedConnection(details)}`;
  },
  'agent.operator_model_connection.rotate_key': (details) =>
    `Replaced the API key of ${providedConnection(details)}`,
  'agent.operator_model_connection.enable': (details) => `Enabled ${providedConnection(details)}`,
  'agent.operator_model_connection.disable': (details) => `Disabled ${providedConnection(details)}`,
  'agent.operator_model_connection.delete': (details) => `Deleted ${providedConnection(details)}`,
};

/** An account's own cap on running turns as recorded: a number, `no limit` or `default`. */
function runningTurns(value: unknown): string {
  const cap = record(value).running_turns;
  if (count(cap) !== null) return String(cap);
  return cap === 'no limit' ? 'no limit' : 'the default';
}

/** "deploy-bot", or the token's id when its name was not recorded. */
function tokenName(details: Details, entry: AdminAuditLogEntry): string {
  return text(details.name) ?? text(details.token_id) ?? entry.target_id;
}

/** How long one shared-token entry stands for: "hour", or "30 min". */
function windowLength(details: Details): string {
  const seconds = count(details.window_s) ?? 3_600;
  return seconds === 3_600 ? 'hour' : `${Math.round(seconds / 60)} min`;
}

/** Named admin tokens, and the record of the shared recovery token's uses. */
const TOKEN_SENTENCES: Record<string, Sentence> = {
  'agent.admin_token.create': (details, _host, _definitions, entry) => {
    const scope = text(details.scope);
    const what = scope ? ` with the ${scope} scope` : '';
    return `Created admin token ${tokenName(details, entry)}${what}, owned by ${subject(entry)}`;
  },
  'agent.admin_token.revoke': (details, _host, _definitions, entry) =>
    `Revoked admin token ${tokenName(details, entry)}, owned by ${subject(entry)}`,
  'agent.admin_token.shared_use': (details) => {
    const call = [text(details.method), text(details.route)].filter(Boolean).join(' ');
    const first = call ? ` for ${call}` : '';
    // Behind a proxy or a tunnel, one address is many clients': the row then
    // stands for one User-Agent there.
    const client = text(details.user_agent_hash) ? 'address and User-Agent' : 'address';
    return `Used the shared recovery token${first}. Further uses from the same ${client} in the next ${windowLength(details)} are not listed`;
  },
};

/** The actions whose sentence depends on what was recorded with them. */
const SENTENCES: Record<string, Sentence> = {
  ...ACCOUNT_SENTENCES,
  ...PROVIDED_SENTENCES,
  'agent.local_account.set_running_turns': (details, _host, _definitions, entry) =>
    `Set ${subject(entry)}'s running turns limit to ${runningTurns(details.to)} (was ${runningTurns(details.from)})`,
  ...TOKEN_SENTENCES,
  'agent.local_login_events.purge': (details, _host, _definitions, entry) => {
    const days = count(details.older_than_days);
    const age = days === null ? '' : ` older than ${countOf(days, 'day', 'days')}`;
    return entry.target_user_id
      ? `Purged ${subject(entry)}'s sign-in history${age}`
      : `Purged everyone's sign-in history${age}`;
  },
  'agent.local_broadcast.create': (details) => {
    const recipients = count(details.recipients);
    return recipients === null
      ? 'Sent mail to accounts'
      : `Sent mail to ${recipients} account${recipients === 1 ? '' : 's'}`;
  },
  'agent.local_signup_domain.add': (details) => `Allowed sign-up from ${domain(details)}`,
  'agent.local_signup_domain.remove': (details) =>
    `Stopped allowing sign-up from ${domain(details)}`,
  'agent.runtime_version.upgrade': (details) => {
    const agent = agentName(text(details.runtime) ?? 'agent');
    const version = text(details.version);
    return version ? `Upgraded ${agent} to ${version}` : `Upgraded ${agent}`;
  },
  'agent.sandbox.archive': (details, _host, _definitions, entry) =>
    `Hid ${sandbox(entry, details)} from the inventory`,
  'agent.sandbox.restore': (details, _host, _definitions, entry) =>
    `Showed ${sandbox(entry, details)} in the inventory again`,
  'agent.sandbox.delete.requested': (details, _host, _definitions, entry) =>
    `Requested deleting ${sandbox(entry, details)}`,
  'agent.sandbox.delete.retry_resumed': (details, _host, _definitions, entry) =>
    `Resumed deleting ${sandbox(entry, details)}`,
  'agent.database.query': (details) => {
    const table = text(details.table);
    return table ? `Queried database table ${table}` : 'Queried the database';
  },
  'agent.sandbox_archive_settings.set': (details) => {
    const previous = flag(record(details.old_settings).enabled);
    const next = flag(record(details.new_settings).enabled);
    if (previous !== null && next !== null && previous !== next) {
      return next ? 'Enabled sandbox archives' : 'Disabled sandbox archives';
    }
    return 'Changed sandbox archive settings';
  },
  'agent.host_settings.set': (details, _host, definitions) => {
    const lines = settingChanges(details, definitions, {
      where: 'for all servers',
      inherited: 'the deployment default',
    });
    return lines.length > 0 ? lines.join('; ') : 'Changed sandbox settings for all servers';
  },
  'agent.runner_host.set_settings': (details, host, definitions) => {
    const lines = settingChanges(details, definitions, {
      where: `on ${host}`,
      inherited: 'the Settings value',
    });
    return lines.length > 0 ? lines.join('; ') : `Changed sandbox settings on ${host}`;
  },
  'agent.runtime_version.set': (details) => {
    const agent = agentName(text(details.runtime) ?? 'agent');
    const next = text(details.new_version);
    const previous = text(details.old_version) ?? 'the server default';
    return next
      ? `Switched new ${agent} sandboxes to ${next} (was ${previous})`
      : `Put new ${agent} sandboxes back on the server default (was ${previous})`;
  },
  'agent.runner_host.set_active': (details) => {
    const next = text(details.new_host);
    return next ? `Sent new sandboxes to ${next}` : 'Let new sandboxes go to any available server';
  },
  'agent.runner_host.set_slots': (details, host) => {
    const next = count(details.new_slots);
    const previous = count(details.old_slots);
    return next === null
      ? `Put ${host} back on its own number of turns at once`
      : `Set ${host} to ${countOf(next, 'turn', 'turns')} at once (was ${previous ?? 'its own'})`;
  },
  'agent.runner_host.drain': (_details, host) => `Paused new work on ${host}`,
  'agent.runner_host.undrain': (_details, host) => `Resumed new work on ${host}`,
  'agent.runner_host.remove': (details, host) =>
    details.force === true
      ? `Removed ${host} from the pool while it was running work`
      : `Removed ${host} from the pool`,
  'agent.runner_host.forget': (_details, host) => `Forgot ${host}`,
  'agent.runner_host.enroll_token_issued': (_details, host) =>
    `Issued an enrollment token for ${host}`,
  'agent.sandbox.stop': (details, host, _definitions, entry) =>
    `Requested stopping ${sandbox(entry, details)} on ${host}`,
  'agent.profiling.start': (details) => measurementChange('on', details),
  'agent.profiling.stop': (details) => measurementChange('off', details),
};

/** What happened, as one sentence. */
export function describeAuditEntry(
  entry: AdminAuditLogEntry,
  definitions: HostSettingDefinition[] = [],
): string {
  const sentence = SENTENCES[entry.action];
  if (sentence) {
    const details = record(entry.details);
    return sentence(details, text(details.host) ?? 'a server', definitions, entry);
  }
  return FIXED[entry.action] ?? actionWords(entry.action);
}

/** The deployment's shared ``ADMIN_TOKEN``: recovery access no person is attached to. */
const SHARED_TOKEN = 'admin-token';

/** Access that belongs to no account, by what it was. */
const BREAK_GLASS: Record<string, string> = {
  [SHARED_TOKEN]: 'Shared recovery token',
  'deployment-bootstrap': 'Bootstrap command',
  'first-run-setup': 'First-run setup',
};

/** The control plane acting on its own, by what it was doing. */
const SYSTEM: Record<string, string> = {
  'sandbox-deletion-worker': 'Sandbox cleanup',
  'user-deletion-sweeper': 'Deleted-chat cleanup',
  'signup-policy': 'Sign-up policy',
  'admin-emails': 'Administrator email list',
  // Approves the accounts it creates when "Approve new accounts" is on.
  'sign-in-provider': 'Sign-in provider',
};

export interface AuditActor {
  label: string;
  /** A named admin token's name, which the row shows on a line of its own. */
  token?: string;
  /** A last line: whose named admin token acted. */
  note?: string;
  /** A visible warning beside the label: no person is attached to the shared token. */
  warning?: string;
  title?: string;
  /** ``alert``: access that belongs to no account; ``quiet``: automation. */
  tone?: 'alert' | 'quiet';
  /** A named admin token's owner, as the page names accounts, and their id for a link. */
  owner?: { name: string; id: string | null };
}

/** "Admin token · deploy-bot", owned by "you" or the owner as the page names accounts. */
function namedToken(entry: AdminAuditActor, currentUserId: string | null | undefined): AuditActor {
  const raw = entry.actor_id ?? '';
  const token = entry.actor_token;
  const name = token?.name ?? token?.id ?? raw.replace(/^token:/, '');
  const ownerId = token?.owner_account_id ?? null;
  const owner =
    ownerId !== null && ownerId === currentUserId
      ? 'you'
      : accountName(ownerId, entry.actor_label, since(entry.actor_deleted, entry.actor_erased));
  return {
    label: `Admin token · ${name}`,
    token: name,
    note: `owned by ${owner}`,
    title: raw,
    owner: { name: owner, id: ownerId },
  };
}

/**
 * Access that belongs to no account. The shared recovery token also warns that
 * no person is attached.
 */
function noAccount(raw: string): AuditActor {
  if (raw === SHARED_TOKEN) {
    return {
      label: BREAK_GLASS[raw],
      warning: 'No person attached',
      title: "The deployment's ADMIN_TOKEN, which belongs to no person",
      tone: 'alert',
    };
  }
  const operator = raw.startsWith('operator:') ? `Operator ${raw.slice(9)}` : raw;
  return {
    label: BREAK_GLASS[raw] ?? operator,
    title: 'Access that belongs to no account',
    tone: 'alert',
  };
}

/**
 * Who acted: "You", an administrator's name, a named admin token and its
 * owner, access that belongs to no account (always marked, and the shared
 * recovery token with a warning that no person is attached), an automation,
 * or the account itself.
 */
export function describeActor(
  entry: AdminAuditActor,
  currentUserId: string | null | undefined,
): AuditActor {
  const raw = entry.actor_id ?? '';
  const type = entry.actor_type;
  if (type === 'admin' || type === 'user') {
    const id = entry.actor_account_id;
    if (id && currentUserId && id === currentUserId) return { label: 'You', title: id };
    const gone = since(entry.actor_deleted, entry.actor_erased);
    return { label: accountName(id, entry.actor_label, gone), title: id ?? raw };
  }
  if (type === 'named_token') return namedToken(entry, currentUserId);
  if (type === 'break_glass') return noAccount(raw);
  if (type === 'service') {
    return { label: raw.replace(/^(service|admin):/, ''), title: raw, tone: 'quiet' };
  }
  if (type === 'system') return { label: SYSTEM[raw] ?? 'System', title: raw, tone: 'quiet' };
  return { label: 'Not signed in', title: raw, tone: 'quiet' };
}

/** Whether the page has its own sentence for ``action``, rather than its name. */
export function hasSentence(action: string): boolean {
  return action in SENTENCES || action in FIXED;
}

/**
 * "2 min ago", "3 h ago", "Yesterday" or a date, with the exact time kept for
 * the title. Days are the viewer's local days, as the exact time on hover is.
 */
export function describeWhen(iso: string, now: number = Date.now()): string {
  const time = new Date(iso).getTime();
  const seconds = Math.max(0, (now - time) / 1000);
  if (seconds < 60) return 'Just now';
  if (seconds < 3_600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3_600)} h ago`;
  // The day before today's, not anything under two days old.
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (new Date(time).toDateString() === yesterday.toDateString()) return 'Yesterday';
  return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}
