import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';

import actions from './actions.json';
import { accountName, describeActor, since } from './actors';
import {
  actionWords,
  auditOutcome,
  describeAuditEntry,
  describeResult,
  describeRow,
  describeStale,
  recordedChanges,
} from './describe';
import { recordNames } from './recordNames';

const TIMEOUT: HostSettingDefinition = {
  key: 'agent_timeout_s',
  env: 'AGENT_TIMEOUT_S',
  label: 'Longest turn',
  description: '',
  unit: 'seconds',
  default: 3600,
  minimum: 60,
  maximum: 86400,
  scope: 'runner',
  guide: '',
};

function entry(
  action: string,
  details: Record<string, unknown> | null = null,
  over: Partial<AdminAuditLogEntry> = {},
): AdminAuditLogEntry {
  return {
    id: 1,
    action,
    category: null,
    kind: 'change',
    actor_id: 'admin:u-1',
    actor_type: 'admin',
    actor_account_id: 'u-1',
    actor_label: 'juncheng',
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'host',
    target_id: 'h',
    target_label: null,
    details,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: '2026-10-09T12:00:00Z',
    ...over,
  };
}

const said = (...args: Parameters<typeof entry>) => describeAuditEntry(entry(...args));

describe('describeAuditEntry', () => {
  it('describes archive policy changes from the fields that changed', () => {
    const enabled = (previous: boolean, value: boolean) =>
      said('agent.sandbox_archive_settings.set', {
        revision: 2,
        changes: { enabled: { previous, value }, region: { previous: '', value: 'us-east-1' } },
      });
    expect(enabled(false, true)).toBe('Enabled sandbox archives');
    expect(enabled(true, false)).toBe('Disabled sandbox archives');
    expect(
      said('agent.sandbox_archive_settings.set', {
        revision: 3,
        changes: { region: { previous: 'us-east-1', value: 'us-west-2' } },
      }),
    ).toBe('Changed sandbox archive settings');
  });

  it('describes the archive policy changes of earlier rows from their snapshots', () => {
    expect(
      said('agent.sandbox_archive_settings.set', {
        old_settings: { enabled: false, region: 'us-east-1' },
        new_settings: { enabled: true, region: 'us-east-1' },
      }),
    ).toBe('Enabled sandbox archives');
    expect(
      said('agent.sandbox_archive_settings.set', {
        old_settings: { enabled: true },
        new_settings: { enabled: false },
      }),
    ).toBe('Disabled sandbox archives');
    expect(
      said('agent.sandbox_archive_settings.set', {
        old_settings: { enabled: true, region: 'us-east-1' },
        new_settings: { enabled: true, region: 'us-west-2' },
      }),
    ).toBe('Changed sandbox archive settings');
  });

  it('describes a sandbox stop as a request, before the host confirms the result', () => {
    expect(said('agent.sandbox.stop', { sandbox_id: 'sandbox-one', host: 'host-one' })).toBe(
      'Requested stopping sandbox sandbox-one on host-one',
    );
  });

  it('describes database reads using their table without exposing filter values', () => {
    expect(said('agent.database.query', { table: 'agent_jobs' })).toBe(
      'Queried database table agent_jobs',
    );
    expect(said('agent.database.query')).toBe('Queried the database');
    expect(said('agent.database.pgadmin.open')).toBe('Opened pgAdmin');
  });

  it('says what a settings change was, in units, and what it replaced', () => {
    const change = (action: string, previous: number | null, value: number | null) =>
      describeAuditEntry(
        entry(action, {
          host: 'runner-a',
          changes: { agent_timeout_s: { previous, value } },
        }),
        [TIMEOUT],
      );
    expect(change('agent.host_settings.set', null, 7200)).toBe(
      'Set Longest turn to 2 hours for all servers (was the deployment default)',
    );
    expect(change('agent.runner_host.set_settings', 1800, null)).toBe(
      'Reset Longest turn on runner-a to the value of every server (was 30 minutes)',
    );
    expect(change('agent.runner_host.set_settings', 1800, 7200)).toBe(
      'Set Longest turn to 2 hours on runner-a (was 30 minutes)',
    );
  });

  it('says the same of the rows recorded with `old_values`', () => {
    const global = entry('agent.host_settings.set', {
      changes: { agent_timeout_s: 7200 },
      old_values: { agent_timeout_s: null },
    });
    expect(describeAuditEntry(global, [TIMEOUT])).toBe(
      'Set Longest turn to 2 hours for all servers (was the deployment default)',
    );
    const cleared = entry('agent.runner_host.set_settings', {
      host: 'rtx6000b',
      changes: { agent_timeout_s: null },
      old_values: { agent_timeout_s: 1800 },
    });
    expect(describeAuditEntry(cleared, [TIMEOUT])).toBe(
      'Reset Longest turn on rtx6000b to the value of every server (was 30 minutes)',
    );
    const reset = entry('agent.host_settings.set', {
      changes: { agent_timeout_s: null },
      old_values: { agent_timeout_s: 7200 },
    });
    expect(describeAuditEntry(reset, [TIMEOUT])).toBe(
      'Reset Longest turn for all servers to the deployment default (was 2 hours)',
    );
  });

  it('falls back to the key and a raw number without definitions', () => {
    const change = entry('agent.host_settings.set', {
      changes: { agent_timeout_s: 7200 },
      old_values: { agent_timeout_s: 3600 },
    });
    expect(describeAuditEntry(change)).toBe(
      'Set agent_timeout_s to 7200 for all servers (was 3600)',
    );
  });

  it('names the agent and both versions of a version change', () => {
    expect(
      said('agent.runtime_version.set', {
        runtime: 'claude-code',
        old_version: null,
        new_version: '2.1.5',
      }),
    ).toBe('Switched new Claude Code sandboxes to 2.1.5 (was the server default)');
    expect(
      said('agent.runtime_version.set', {
        runtime: 'codex',
        old_version: '0.47.0',
        new_version: null,
      }),
    ).toBe('Put new Codex sandboxes back on the server default (was 0.47.0)');
  });

  it('describes server actions by the server they touched', () => {
    expect(said('agent.runner_host.drain', { host: 'rtx6000b' })).toBe(
      'Paused new work on rtx6000b',
    );
    expect(said('agent.runner_host.undrain', { host: 'rtx6000b' })).toBe(
      'Resumed new work on rtx6000b',
    );
    expect(said('agent.runner_host.remove', { host: 'gpu-2', force: true })).toBe(
      'Removed gpu-2 from the pool while it was running work',
    );
    expect(said('agent.runner_host.remove', { host: 'gpu-2', force: true, reason: 'gone' })).toBe(
      'Removed gpu-2 from the pool after it went silent',
    );
    expect(
      said('agent.runner_host.set_slots', { host: 'gpu-2', old_slots: null, new_slots: 6 }),
    ).toBe('Set gpu-2 to 6 turns at once (was the number from its installation)');
    expect(said('agent.runner_host.set_slots', { host: 'gpu-2', old_slots: 6, new_slots: 1 })).toBe(
      'Set gpu-2 to 1 turn at once (was 6)',
    );
    expect(
      said('agent.runner_host.set_slots', {
        host: 'gpu-2',
        revision: 3,
        changes: { slots: { previous: 6, value: 1 } },
        reported: 6,
      }),
    ).toBe('Set gpu-2 to 1 turn at once (was 6)');
    expect(
      said('agent.runner_host.set_slots', {
        host: 'gpu-2',
        changes: { slots: { previous: 6, value: null } },
      }),
    ).toBe('Put gpu-2 back on the number of turns at once from its installation');
    expect(said('agent.compute.server_setup.set')).toBe('Changed the Server setup values');
    expect(said('agent.runner_host.set_active', { old_host: null, new_host: 'gpu-2' })).toBe(
      'Sent new sandboxes to gpu-2',
    );
    expect(said('agent.compute.allocation.policy')).toBe('Changed a server’s lease policy');
    expect(said('agent.compute.cloudlab_defaults.set')).toBe('Changed CloudLab defaults');
    expect(said('agent.settings.test_alert')).toBe('Sent a test alert');
    expect(said('agent.compute.defaults.set')).toBe('Changed the values new servers start from');
    expect(said('agent.compute.chameleon_defaults.set')).toBe('Changed Chameleon defaults');
  });

  it('counts the days of a sign-in history purge in the right number', () => {
    expect(said('agent.local_login_events.purge', { older_than_days: 1 })).toBe(
      'Purged everyone’s sign-in history older than 1 day',
    );
    expect(said('agent.local_login_events.purge', { older_than_days: 30 })).toBe(
      'Purged everyone’s sign-in history older than 30 days',
    );
  });

  it('names the day and the number of the sign-in records that were deleted', () => {
    const before = (at: Date, deleted: number) =>
      said('agent.local_login_events.purge', { before: at.toISOString(), deleted });
    expect(before(new Date(2026, 8, 30), 1204)).toBe(
      'Deleted 1,204 sign-in records from before 30 Sep 2026',
    );
    // The start of another administrator's day is no start of a day here.
    expect(before(new Date(2026, 8, 30, 6), 1)).toBe(
      'Deleted 1 sign-in record from before 30 Sep 2026, 06:00',
    );
  });

  it('reads a refused start and an unknown action', () => {
    expect(said('agent.profiling.start', { outcome: 'refused', reason: 'busy' })).toBe(
      'Tried to turn measurements on (refused: busy)',
    );
    expect(said('agent.something_new.happened')).toBe('Something new happened');
  });
});

describe('requests and refusals', () => {
  it('reads a queued server operation as a request, not as its result', () => {
    // Recorded when the route answers 202, before the provider acts.
    const queued: Record<string, string> = {
      'agent.compute.allocation.extend': 'Requested a lease extension',
      'agent.compute.allocation.retire': 'Requested releasing a server',
      'agent.compute.allocation.import': 'Requested importing an existing server',
      'agent.compute.server.add': 'Requested a new server',
      'agent.compute.server.preflight': 'Requested a check of a server before adding it',
      'agent.compute.operation.retry': 'Requested a retry of a server operation',
      'agent.compute.operation.cancel': 'Requested cancelling a server operation',
      'agent.compute.operation.resolve': 'Requested resolving a server operation by hand',
    };
    for (const [action, sentence] of Object.entries(queued)) {
      expect(said(action)).toBe(sentence);
    }
  });

  it('never reads a refused Stop as measurements turned off', () => {
    const refused = entry('agent.profiling.stop', {
      outcome: 'refused',
      reason: 'run_already_finished',
      run_id: 'admin-1',
    });
    expect(describeAuditEntry(refused)).toBe(
      'Tried to turn measurements off (refused: run_already_finished)',
    );
    // Rows written before refusals were recorded as unsuccessful still say success: true.
    expect(auditOutcome(refused)).toBe('refused');
    expect(auditOutcome({ ...refused })).toBe('refused');
    const applied = entry('agent.profiling.stop', { outcome: 'applied', run_id: 'admin-1' });
    expect(describeAuditEntry(applied)).toBe('Turned measurements off');
    expect(auditOutcome(applied)).toBe('done');
    expect(auditOutcome({ ...applied, outcome: 'failed' })).toBe('failed');
  });

  it('reads a replayed Start or Stop as a repeat that changed nothing', () => {
    // The control did not move, and an experiment started since may still be running.
    const stop = entry('agent.profiling.stop', { outcome: 'replayed', run_id: 'admin-1' });
    const start = entry('agent.profiling.start', { outcome: 'replayed', run_id: 'admin-2' });
    expect(describeAuditEntry(stop)).toBe('Asked to turn measurements off again; nothing changed');
    expect(describeAuditEntry(start)).toBe('Asked to turn measurements on again; nothing changed');
    expect(auditOutcome(stop)).toBe('replayed');
    expect(auditOutcome(start)).toBe('replayed');
  });
});

describe('describeActor', () => {
  it('calls the signed-in admin "You" and names anyone else with a short id', () => {
    const own = entry('agent.runner_host.drain', null, { actor_account_id: '01KQHVXBB167G0EJ' });
    expect(describeActor(own, '01KQHVXBB167G0EJ').label).toBe('You');
    const other = entry('agent.runner_host.drain', null, {
      actor_account_id: '01KQGM0E6VEG598F',
      actor_label: 'juncheng',
    });
    expect(describeActor(other, '01KQHVXBB167G0EJ')).toEqual({
      label: 'juncheng (…EG598F)',
      title: '01KQGM0E6VEG598F',
    });
    const gone = { ...other, actor_label: null, actor_deleted: true };
    expect(describeActor(gone, null).label).toBe('Unnamed user (…EG598F), since closed');
    // An erased account keeps the closed state; the second flag names it erased.
    expect(describeActor({ ...gone, actor_erased: true }, null).label).toBe(
      'Unnamed user (…EG598F), since erased',
    );
  });

  it('marks access that belongs to no account, and quiets automation', () => {
    const token = entry('agent.runner_host.drain', null, {
      actor_id: 'admin-token',
      actor_type: 'break_glass',
      actor_account_id: null,
    });
    expect(describeActor(token, 'u-1')).toMatchObject({
      label: 'Shared recovery token',
      warning: 'No person attached',
      tone: 'alert',
    });
    expect(describeActor({ ...token, actor_id: 'operator:realtmxi' }, 'u-1').label).toBe(
      'Operator realtmxi',
    );
    expect(describeActor({ ...token, actor_id: 'first-run-setup' }, 'u-1')).toEqual({
      label: 'First-run setup',
      title: 'Access that belongs to no account',
      tone: 'alert',
    });
    expect(
      describeActor(
        { ...token, actor_id: 'service:deploy-pipeline', actor_type: 'service' },
        'u-1',
      ),
    ).toMatchObject({ label: 'deploy-pipeline', tone: 'quiet' });
    expect(
      describeActor({ ...token, actor_id: 'signup-policy', actor_type: 'system' }, 'u-1').label,
    ).toBe('Sign-up policy');
    expect(
      describeActor({ ...token, actor_id: 'sign-in-provider', actor_type: 'system' }, 'u-1'),
    ).toMatchObject({ label: 'Sign-in provider', tone: 'quiet' });
    expect(
      describeActor({ ...token, actor_id: 'anonymous', actor_type: 'anonymous' }, 'u-1').label,
    ).toBe('Not signed in');
  });
});

describe('named admin tokens', () => {
  const viewer = '01KQHVXBB167G0EJ';
  const owner = '01KQGM0E6VEG598F';
  const byToken = entry('agent.runner_host.drain', null, {
    actor_id: 'token:atk_01KQ',
    actor_type: 'named_token',
    actor_account_id: null,
    actor_label: 'ada',
    actor_token: { id: 'atk_01KQ', name: 'deploy-bot', owner_account_id: '01KQGM0E6VEG598F' },
  });

  it('names the token and the administrator who owns it', () => {
    expect(describeActor(byToken, viewer)).toEqual({
      label: 'Admin token · deploy-bot',
      token: 'deploy-bot',
      title: 'token:atk_01KQ',
      owner: { name: 'ada (…EG598F)', id: '01KQGM0E6VEG598F' },
    });
    const ownerName = (actor: AdminAuditLogEntry, viewedBy: string | null) =>
      describeActor(actor, viewedBy).owner?.name;
    expect(ownerName(byToken, owner)).toBe('you');
    expect(ownerName({ ...byToken, actor_deleted: true }, null)).toBe(
      'ada (…EG598F), since closed',
    );
    expect(ownerName({ ...byToken, actor_deleted: true, actor_erased: true }, null)).toBe(
      'ada (…EG598F), since erased',
    );
  });

  it('falls back to the id when the token cannot be found', () => {
    const lost = { ...byToken, actor_label: null, actor_token: null };
    expect(describeActor(lost, null)).toMatchObject({
      label: 'Admin token · atk_01KQ',
      owner: { name: 'an account', id: null },
    });
  });

  it('says what was done with the tokens', () => {
    const owner = { target_user_id: '01KQGM0E6VEG598F', subject_label: 'ada' };
    expect(said('agent.admin_token.create', { name: 'deploy-bot', scope: 'deploy' }, owner)).toBe(
      'Created admin token deploy-bot with the deploy scope, owned by ada (…EG598F)',
    );
    expect(said('agent.admin_token.revoke', { name: 'deploy-bot' }, owner)).toBe(
      'Revoked admin token deploy-bot, owned by ada (…EG598F)',
    );
    expect(
      said('agent.admin_token.shared_use', {
        method: 'GET',
        route: '/admin/agent/runner-hosts',
        window_s: 3600,
      }),
    ).toBe(
      'Used the shared recovery token for GET /admin/agent/runner-hosts. Further uses from the same address in the next hour are not listed',
    );
    expect(
      said('agent.admin_token.shared_use', {
        method: 'GET',
        route: '/admin/agent/runner-hosts',
        window_s: 3600,
        user_agent_hash: '3f1c0a5e9b2d4c71',
      }),
    ).toBe(
      'Used the shared recovery token for GET /admin/agent/runner-hosts. Further uses from the same address and User-Agent in the next hour are not listed',
    );
    expect(said('agent.admin_token.shared_use', { window_s: 1800 })).toContain('in the next 30m');
  });
});

describe('accounts', () => {
  const about = {
    target_type: 'account',
    target_id: '01M6DMPERW045CW6',
    target_user_id: '01M6DMPERW045CW6',
    subject_label: 'alice@example.com',
  };
  const nameless = { ...about, subject_label: null };

  it('says which account an administrator decided about', () => {
    expect(said('agent.local_account.approve', {}, about)).toBe(
      'Approved alice@example.com (…045CW6)',
    );
    // The word that Users has for it.
    expect(said('agent.local_account.reject', {}, about)).toBe(
      'Declined alice@example.com (…045CW6)’s application',
    );
    expect(said('agent.local_account.grant_admin', {}, about)).toBe(
      'Made alice@example.com (…045CW6) an administrator',
    );
    expect(
      said(
        'agent.local_account.erase',
        {},
        { ...about, subject_deleted: true, subject_erased: true },
      ),
    ).toBe('Erased alice@example.com (…045CW6) and all of its data');
    expect(said('agent.local_account.signup', {}, about)).toBe(
      'alice@example.com (…045CW6) signed up',
    );
  });

  it("tells an account's limit on running turns, no limit and the default apart", () => {
    const change = (from: unknown, to: unknown) =>
      said(
        'agent.local_account.set_running_turns',
        { from: { running_turns: from }, to: { running_turns: to } },
        about,
      );
    expect(change('default', 5)).toBe(
      'Set alice@example.com (…045CW6)’s running turns limit to 5 (was the default)',
    );
    expect(change(5, 'no limit')).toBe(
      'Set alice@example.com (…045CW6)’s running turns limit to no limit (was 5)',
    );
    expect(change('no limit', 'default')).toBe(
      'Set alice@example.com (…045CW6)’s running turns limit to the default (was no limit)',
    );
  });

  it('words the stored delete and resume as Close and Reopen, old rows included', () => {
    // The action keys stay as stored; only the sentence names them as the console does.
    expect(said('agent.local_account.delete', {}, about)).toBe(
      'Closed account alice@example.com (…045CW6)',
    );
    expect(said('agent.local_account.delete', {}, { ...about, subject_deleted: true })).toBe(
      'Closed account alice@example.com (…045CW6)',
    );
    expect(said('agent.local_account.resume', {}, about)).toBe(
      'Reopened account alice@example.com (…045CW6)',
    );
    expect(said('agent.local_account.self_delete', {}, about)).toBe(
      'alice@example.com (…045CW6) closed its own account',
    );
    // Any other row about an account closed since says so.
    expect(said('agent.local_account.approve', {}, { ...about, subject_deleted: true })).toBe(
      'Approved alice@example.com (…045CW6), since closed',
    );
  });

  it('says erased, not closed, for an account erased since', () => {
    // Erasure keeps the stored `deleted` state, so `subject_erased` tells the two apart.
    const erased = { ...about, subject_deleted: true, subject_erased: true };
    expect(said('agent.local_account.suspend', {}, erased)).toBe(
      'Suspended alice@example.com (…045CW6), since erased',
    );
    expect(said('agent.local_account.delete', {}, erased)).toBe(
      'Closed account alice@example.com (…045CW6), since erased',
    );
    expect(said('agent.sandbox.delete.requested', { sandbox_id: 'asbx_1' }, erased)).toContain(
      'alice@example.com (…045CW6), since erased',
    );
    expect(accountName('01M6DMPERW045CW6', 'alice', since(true, true))).toBe(
      'alice (…045CW6), since erased',
    );
    expect(accountName('01M6DMPERW045CW6', 'alice', since(true, false))).toBe(
      'alice (…045CW6), since closed',
    );
    expect(accountName('01M6DMPERW045CW6', 'alice', since())).toBe('alice (…045CW6)');
  });

  it('calls an account with no recorded name Unnamed user, keeping its short id', () => {
    expect(accountName('01M6DMPERW045CW6', null)).toBe('Unnamed user (…045CW6)');
    expect(accountName('01M6DMPERW045CW6', '')).toBe('Unnamed user (…045CW6)');
    expect(said('agent.local_account.suspend', {}, nameless)).toBe(
      'Suspended Unnamed user (…045CW6)',
    );
    expect(accountName(null, null)).toBe('an account');
  });

  it('says an account removed its phone number', () => {
    expect(said('agent.local_account.remove_phone', {}, about)).toBe(
      'alice@example.com (…045CW6) removed its phone number',
    );
  });

  it('says an account linked or unlinked a sign-in provider', () => {
    expect(said('agent.local_account.link_provider', {}, about)).toBe(
      'alice@example.com (…045CW6) linked a sign-in provider',
    );
    expect(said('agent.local_account.unlink_provider', {}, about)).toBe(
      'alice@example.com (…045CW6) unlinked a sign-in provider',
    );
  });

  it('says whose sandbox an administrator acted on', () => {
    expect(
      said(
        'agent.sandbox.delete.requested',
        { sandbox_id: 'asbx_1' },
        {
          target_user_id: 'owner-1',
          subject_label: 'bob',
        },
      ),
    ).toBe('Requested deleting bob (owner-1)’s sandbox asbx_1');
  });

  it('describes sign-up domains and mail to accounts', () => {
    expect(said('agent.local_signup_domain.add', { domain: 'harvard.edu', wildcard: true })).toBe(
      'Allowed sign-up from *.harvard.edu',
    );
    expect(said('agent.local_broadcast.create', { recipients: 1 })).toBe('Sent mail to 1 account');
  });
});

describe('describeResult', () => {
  it('says what came of a request recorded before it ran', () => {
    const requested = entry('agent.compute.server.add', {}, { outcome: 'requested' });
    expect(describeResult(requested)).toBe('Still in progress');
    expect(
      describeResult({ ...requested, result: 'applied', result_at: '2026-10-09T12:02:30Z' }),
    ).toBe('Completed 2m 30s later');
    expect(
      describeResult({ ...requested, result: 'failed', result_at: '2026-10-09T15:08:10Z' }),
    ).toBe('Failed 3h 8m later');
    expect(
      describeResult({ ...requested, result: 'applied', result_at: '2026-10-09T12:00:59Z' }),
    ).toBe('Completed moments later');
    expect(describeResult({ ...requested, result: 'cancelled' })).toBe('Cancelled');
    expect(describeResult({ ...requested, result: 'unrecorded' })).toBe(
      'Outcome no longer recorded',
    );
    expect(describeResult(entry('agent.runner_host.drain'))).toBeNull();
  });
});

describe('describeStale', () => {
  const requested = entry('agent.compute.server.add', {}, { outcome: 'requested' });
  const at = (iso: string) => Date.parse(iso);

  it("counts from the operation's last change, once six hours have passed", () => {
    const running = { ...requested, progress_at: '2026-10-09T13:00:00Z' };
    expect(describeStale(running, at('2026-10-09T18:59:00Z'))).toBeNull();
    expect(describeStale(running, at('2026-10-09T19:00:00Z'))).toEqual({
      since: '2026-10-09T13:00:00Z',
      age: '6h',
    });
    expect(describeStale(running, at('2026-10-10T10:00:00Z'))?.age).toBe('21h');
    expect(describeStale(running, at('2026-10-12T13:00:00Z'))?.age).toBe('3d');
  });

  it('counts from the request when there is no operation to read', () => {
    expect(describeStale(requested, at('2026-10-09T20:00:00Z'))).toEqual({
      since: '2026-10-09T12:00:00Z',
      age: '8h',
    });
  });

  it('never marks a finished request or an action that ran at once', () => {
    const later = at('2026-10-12T00:00:00Z');
    expect(describeStale({ ...requested, result: 'failed' }, later)).toBeNull();
    expect(describeStale({ ...requested, result: 'unrecorded' }, later)).toBeNull();
    expect(describeStale(entry('agent.runner_host.drain'), later)).toBeNull();
  });
});

describe('an entry in a list', () => {
  const MEMORY = { ...TIMEOUT, key: 'sandbox_memory_mib', label: 'Memory', unit: 'MiB' as const };
  const NAMES = recordNames(
    new Map([['compute-1', { name: 'hazel', allocationId: 'a-1' }]]),
    [
      { id: 'conn-key', name: 'Lab key', provider_id: 'existing_ssh' },
      { id: 'conn-lab', name: 'Lab account', provider_id: 'cloudlab' },
    ],
    { gone: new Set(['conn-gone']) },
  );
  const row = (...args: Parameters<typeof entry>) =>
    describeRow(entry(...args), [TIMEOUT, MEMORY], NAMES);
  const memory = (previous: number | null, value: number | null) => ({
    sandbox_memory_mib: { previous, value },
  });

  it('names a changed setting, and has its values in their unit', () => {
    expect(row('agent.host_settings.set', { changes: memory(4096, 8192) })).toEqual({
      what: 'Changed Memory',
      target: 'All servers',
      values: ['4 GiB → 8 GiB'],
    });
    expect(
      row('agent.settings.update', {
        changes: { signup_enabled: { previous: false, value: true } },
      }),
    ).toEqual({ what: 'Changed signup enabled', target: null, values: ['Off → On'] });
  });

  it('says which domains came into the list and which went, though the list may be cut', () => {
    const domains = (added: string[], removed: string[]) =>
      row('agent.settings.update', {
        changes: {
          'accounts.signup_domains': { previous: 'a.edu, b…', value: 'a.edu, c…', added, removed },
        },
      }).values;
    expect(domains(['lab.edu'], [])).toEqual(['Added lab.edu']);
    expect(domains(['lab.edu', '*.lab.edu'], ['old.edu'])).toEqual([
      'Added lab.edu, *.lab.edu, removed old.edu',
    ]);
    // As text of another form, which means the same.
    expect(domains([], [])).toEqual(['a.edu, b… → a.edu, c…']);
    expect(domains([], ['1.edu', '2.edu', '3.edu', '4.edu', '5.edu'])).toEqual([
      'Removed 1.edu, 2.edu, 3.edu and 2 more',
    ]);
  });

  it('names the server it was changed on, and says what a cleared value goes back to', () => {
    const changes = memory(8192, null);
    expect(row('agent.runner_host.set_settings', { host: 'compute-1', changes })).toEqual({
      what: 'Changed Memory',
      target: 'hazel',
      values: ['8 GiB → As every server'],
    });
    expect(row('agent.runner_host.set_settings', { host: 'compute-2', changes }).target).toBe(
      'compute-2',
    );
    expect(row('agent.host_settings.set', { changes }).values).toEqual(['8 GiB → Default']);
    // In an export's sentence too.
    for (const [action, details, said] of [
      ['agent.runner_host.drain', { host: 'compute-1' }, 'Paused new work on hazel'],
      ['agent.runner_host.set_active', { new_host: 'compute-1' }, 'Sent new sandboxes to hazel'],
    ] as const) {
      expect(row(action, details).what).toBe(said);
      expect(describeAuditEntry(entry(action, details), [], NAMES)).toBe(said);
    }
  });

  it('counts several settings, and names each beside its values', () => {
    const changes = {
      ...memory(null, 8192),
      agent_timeout_s: { previous: 3600, value: 7200 },
      kata: { previous: false, value: true },
    };
    expect(row('agent.host_settings.set', { changes })).toEqual({
      what: 'Changed 3 settings',
      target: 'All servers',
      values: ['Memory: Default → 8 GiB', 'Longest turn: 1 hour → 2 hours', 'kata: Off → On'],
    });
  });

  it('adds the values that a general sentence leaves out, but not its revision', () => {
    expect(
      row('agent.sandbox_archive_settings.set', {
        old_revision: 1,
        new_revision: 2,
        old_settings: { enabled: true, region: 'a' },
        new_settings: { enabled: true, region: 'b' },
      }),
    ).toEqual({
      what: 'Changed sandbox archive settings',
      target: null,
      values: ['region: a → b'],
    });
  });

  it('is one line where the sentence has the values, or nothing changed', () => {
    expect(
      row('agent.runner_host.set_slots', { host: 'gpu-node-a', old_slots: 2, new_slots: 4 }),
    ).toEqual({ what: 'Set gpu-node-a to 4 turns at once (was 2)', target: null, values: [] });
    expect(
      row('agent.local_account.approve', {
        from: { admission: 'pending' },
        to: { admission: 'approved' },
      }).values,
    ).toEqual([]);
    expect(row('agent.host_settings.set', { changes: {} })).toEqual({
      what: 'Changed sandbox settings for all servers',
      target: null,
      values: [],
    });
  });

  it.each([
    ['create', 'conn-key', 'Added the SSH key Lab key'],
    ['update', 'conn-key', 'Updated the SSH key Lab key'],
    ['create', 'conn-lab', 'Added the cloud account Lab account'],
    ['create', 'conn-gone', 'Added the cloud account or SSH key conn-gone (removed)'],
    ['remove', 'conn-gone', 'Removed the cloud account or SSH key conn-gone'],
    ['create', 'conn-new', 'Added the cloud account or SSH key conn-new'],
  ])('names the account or key it was about: %s %s', (what, id, sentence) => {
    const over = { target_type: 'compute_connection', target_id: id };
    expect(row(`agent.compute.connection.${what}`, { connection_id: id }, over)).toEqual({
      what: sentence,
      target: null,
      values: [],
    });
  });

  it('has the name of an SSH key and of an account in the place of the ID', () => {
    expect(
      row('agent.compute.ssh_key.set', {
        changes: { ssh_connection_id: { previous: null, value: 'conn-key' } },
      }).values,
    ).toEqual(['SSH key: Not set → Lab key']);
    const account = (previous: string, value: string) =>
      row('agent.compute.cloudlab_autoscaling.set', {
        changes: { connection_id: { previous, value } },
      }).values;
    expect(account('conn-gone', 'conn-lab')).toEqual([
      'Cloud account: conn-gone (removed) → Lab account',
    ]);
    expect(account('conn-lab', 'conn-new')).toEqual(['Cloud account: Lab account → conn-new']);
  });

  it('names a setting as the document has it that the action changes', () => {
    const enabled = { previous: false, value: true };
    const known = [
      { document: 'sandbox-archive', key: 'enabled', label: 'Archive to S3' },
      { document: 'autoscaling', key: 'enabled', label: 'Auto-scaling' },
      { document: 'lease', key: 'enabled', label: 'Renew automatically' },
      { document: 'lease', key: 'reason', label: 'Reason given' },
      { document: 'server', key: 'slots', label: 'Turns at once' },
    ];
    const values = (action: string, changes: object, target_type = 'setting', target_id = '') =>
      describeRow(entry(action, { changes }, { target_type, target_id }), known).values;
    expect(values('agent.compute.allocation.policy', { enabled }, 'compute_server')).toEqual([
      'Renew automatically: Off → On',
    ]);
    expect(
      values(
        'agent.compute.cloudlab_autoscaling.set',
        { enabled },
        'setting',
        'cloudlab_autoscaling',
      ),
    ).toEqual(['Auto-scaling: Off → On']);
    // Of a lease alone.
    const reason = { previous: null, value: 'Left' };
    expect(values('agent.compute.defaults.set', { reason })).toEqual(['reason: Not set → Left']);
    const slots = entry('agent.runner_host.set_slots', {
      changes: { slots: { previous: 6, value: 8 } },
    });
    expect(recordedChanges(slots, known)[0].field).toBe('Turns at once');
  });

  it('writes a port as a port', () => {
    const port = { key: 'accounts.smtp_port', label: 'SMTP port', unit: 'port' };
    const change = { previous: 587, value: 39_135 };
    const saved = entry('agent.settings.update', { changes: { 'accounts.smtp_port': change } });
    expect(describeRow(saved, [port]).values).toEqual(['587 → 39135']);
  });

  it('names the account it was about, where the sentence does not', () => {
    expect(row('agent.compute.allocation.retire', {}, { target_label: 'elm' }).target).toBe('elm');
    expect(
      row(
        'agent.local_account.approve',
        {},
        {
          target_user_id: 'KIT01',
          subject_label: 'Kit Rowan',
          target_label: 'Kit Rowan',
        },
      ).target,
    ).toBeNull();
  });
});

describe('actionWords', () => {
  it('reads a dotted action as words', () => {
    expect(actionWords('agent.runner_host.drain')).toBe('Runner host drain');
    expect(actionWords('agent.compute.operation.confirm_absent')).toBe(
      'Compute operation confirm absent',
    );
  });
});

describe('models the deployment provides', () => {
  const connection = { connection_id: 'oconn_0123456789abcdef0123456789abcdef', name: 'House' };

  it('says a connection was added disabled, with how many models', () => {
    expect(
      said('agent.operator_model_connection.create', {
        ...connection,
        base_url: 'https://api.example.com/v1',
        models: ['house-fast', 'house-deep'],
      }),
    ).toBe('Added provided model connection House with 2 models, disabled');
    expect(said('agent.operator_model_connection.create', { ...connection, models: ['one'] })).toBe(
      'Added provided model connection House with 1 model, disabled',
    );
  });

  it('names what an edit changed, in the form’s words', () => {
    expect(
      said('agent.operator_model_connection.update', {
        ...connection,
        changed: ['base_url', 'models', 'name'],
      }),
    ).toBe('Changed provided model connection House: Base URL, models, name');
    expect(
      said('agent.operator_model_connection.update', {
        ...connection,
        changed: ['model_notes'],
      }),
    ).toBe('Changed provided model connection House: model descriptions');
    // A field the form no longer has reads as it was recorded.
    expect(
      said('agent.operator_model_connection.update', {
        ...connection,
        changed: ['name', 'user_daily_budget_microusd'],
      }),
    ).toBe('Changed provided model connection House: name, user_daily_budget_microusd');
    expect(said('agent.operator_model_connection.update', connection)).toBe(
      'Changed provided model connection House',
    );
  });

  it('says a key was replaced without ever showing one', () => {
    const sentence = said('agent.operator_model_connection.rotate_key', {
      ...connection,
      api_key: '[redacted]',
    });
    expect(sentence).toBe('Replaced the API key of provided model connection House');
    expect(sentence).not.toContain('redacted');
  });

  it('says a connection was enabled, disabled or deleted', () => {
    expect(said('agent.operator_model_connection.enable', connection)).toBe(
      'Enabled provided model connection House',
    );
    expect(said('agent.operator_model_connection.disable', connection)).toBe(
      'Disabled provided model connection House',
    );
    expect(said('agent.operator_model_connection.delete', connection)).toBe(
      'Deleted provided model connection House',
    );
    // A row recorded without its name still reads as a sentence.
    expect(said('agent.operator_model_connection.delete', {})).toBe(
      'Deleted a provided model connection',
    );
  });

  it('reads a row of a removed allowance action by its name', () => {
    const account = { target_type: 'account', target_user_id: 'u-22222222-3333' };
    const details = { ...connection, model: 'house-fast', daily_requests: 1 };
    expect(said('agent.operator_model_user_limit.set', details, account)).toBe(
      'Operator model user limit set',
    );
    expect(said('agent.operator_model_connection.set_terms', details)).toBe(
      'Operator model connection set terms',
    );
  });
});

describe('every declared action', () => {
  it('has a sentence of its own on this page', () => {
    // actions.json is the backend's registry, checked against it by
    // tests/unit/test_audit_registry.py.
    const missing = actions
      .map((item) => item.action)
      .filter((action) => said(action) === actionWords(action));
    expect(missing).toEqual([]);
  });
});
