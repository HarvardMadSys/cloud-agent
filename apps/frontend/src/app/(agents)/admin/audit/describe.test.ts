import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import { inTimeZone } from '@/test/timeZone';

import actions from './actions.json';
import {
  accountName,
  actionWords,
  auditOutcome,
  describeActor,
  describeAuditEntry,
  describeResult,
  describeStale,
  describeWhen,
  hasSentence,
  since,
} from './describe';

const TIMEOUT: HostSettingDefinition = {
  key: 'agent_timeout_s',
  env: 'AGENT_TIMEOUT_S',
  label: 'Turn time limit',
  description: '',
  unit: 'seconds',
  default: 3600,
  minimum: 60,
  maximum: 86400,
  scope: 'runner',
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

describe('describeAuditEntry', () => {
  it('describes archive policy changes from their settings snapshots', () => {
    expect(
      describeAuditEntry(
        entry('agent.sandbox_archive_settings.set', {
          old_settings: { enabled: false, region: 'us-east-1' },
          new_settings: { enabled: true, region: 'us-east-1' },
        }),
      ),
    ).toBe('Enabled sandbox archives');
    expect(
      describeAuditEntry(
        entry('agent.sandbox_archive_settings.set', {
          old_settings: { enabled: true },
          new_settings: { enabled: false },
        }),
      ),
    ).toBe('Disabled sandbox archives');
    expect(
      describeAuditEntry(
        entry('agent.sandbox_archive_settings.set', {
          old_settings: { enabled: true, region: 'us-east-1' },
          new_settings: { enabled: true, region: 'us-west-2' },
        }),
      ),
    ).toBe('Changed sandbox archive settings');
  });

  it('describes a sandbox stop as a request, before the host confirms the result', () => {
    expect(
      describeAuditEntry(
        entry('agent.sandbox.stop', { sandbox_id: 'sandbox-one', host: 'host-one' }),
      ),
    ).toBe('Requested stopping sandbox sandbox-one on host-one');
  });

  it('describes database reads using their table without exposing filter values', () => {
    expect(describeAuditEntry(entry('agent.database.query', { table: 'agent_jobs' }))).toBe(
      'Queried database table agent_jobs',
    );
    expect(describeAuditEntry(entry('agent.database.query'))).toBe('Queried the database');
    expect(describeAuditEntry(entry('agent.database.pgadmin.open'))).toBe('Opened pgAdmin');
  });

  it('says what a settings change was, in units, and what it replaced', () => {
    const global = entry('agent.host_settings.set', {
      changes: { agent_timeout_s: 7200 },
      old_values: { agent_timeout_s: null },
    });
    expect(describeAuditEntry(global, [TIMEOUT])).toBe(
      'Set Turn time limit to 2 h for all servers (was the deployment default)',
    );
    const cleared = entry('agent.runner_host.set_settings', {
      host: 'rtx6000b',
      changes: { agent_timeout_s: null },
      old_values: { agent_timeout_s: 1800 },
    });
    expect(describeAuditEntry(cleared, [TIMEOUT])).toBe(
      'Reset Turn time limit on rtx6000b to the Settings value (was 30 min)',
    );
    const reset = entry('agent.host_settings.set', {
      changes: { agent_timeout_s: null },
      old_values: { agent_timeout_s: 7200 },
    });
    expect(describeAuditEntry(reset, [TIMEOUT])).toBe(
      'Reset Turn time limit for all servers to the deployment default (was 2 h)',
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
      describeAuditEntry(
        entry('agent.runtime_version.set', {
          runtime: 'claude-code',
          old_version: null,
          new_version: '2.1.5',
        }),
      ),
    ).toBe('Switched new Claude Code sandboxes to 2.1.5 (was the server default)');
    expect(
      describeAuditEntry(
        entry('agent.runtime_version.set', {
          runtime: 'codex',
          old_version: '0.47.0',
          new_version: null,
        }),
      ),
    ).toBe('Put new Codex sandboxes back on the server default (was 0.47.0)');
  });

  it('describes server actions by the server they touched', () => {
    expect(describeAuditEntry(entry('agent.runner_host.drain', { host: 'rtx6000b' }))).toBe(
      'Paused new work on rtx6000b',
    );
    expect(describeAuditEntry(entry('agent.runner_host.undrain', { host: 'rtx6000b' }))).toBe(
      'Resumed new work on rtx6000b',
    );
    expect(
      describeAuditEntry(entry('agent.runner_host.remove', { host: 'gpu-2', force: true })),
    ).toBe('Removed gpu-2 from the pool while it was running work');
    expect(
      describeAuditEntry(
        entry('agent.runner_host.set_slots', { host: 'gpu-2', old_slots: null, new_slots: 6 }),
      ),
    ).toBe('Set gpu-2 to 6 turns at once (was its own)');
    expect(
      describeAuditEntry(
        entry('agent.runner_host.set_slots', { host: 'gpu-2', old_slots: 6, new_slots: 1 }),
      ),
    ).toBe('Set gpu-2 to 1 turn at once (was 6)');
    expect(
      describeAuditEntry(
        entry('agent.runner_host.set_active', { old_host: null, new_host: 'gpu-2' }),
      ),
    ).toBe('Sent new sandboxes to gpu-2');
    expect(describeAuditEntry(entry('agent.compute.allocation.policy'))).toBe(
      "Changed a server's lease policy",
    );
    expect(describeAuditEntry(entry('agent.compute.cloudlab_defaults.set'))).toBe(
      'Changed CloudLab defaults',
    );
    expect(describeAuditEntry(entry('agent.compute.chameleon_defaults.set'))).toBe(
      'Changed Chameleon defaults',
    );
  });

  it('counts the days of a sign-in history purge in the right number', () => {
    expect(
      describeAuditEntry(entry('agent.local_login_events.purge', { older_than_days: 1 })),
    ).toBe("Purged everyone's sign-in history older than 1 day");
    expect(
      describeAuditEntry(entry('agent.local_login_events.purge', { older_than_days: 30 })),
    ).toBe("Purged everyone's sign-in history older than 30 days");
  });

  it('reads a refused start and an unknown action', () => {
    expect(
      describeAuditEntry(entry('agent.profiling.start', { outcome: 'refused', reason: 'busy' })),
    ).toBe('Tried to turn measurements on (refused: busy)');
    expect(describeAuditEntry(entry('agent.something_new.happened'))).toBe(
      'Something new happened',
    );
  });
});

describe('requests and refusals', () => {
  it('reads a queued server operation as a request, not as its result', () => {
    // These are recorded when the route answers 202; the provider has not
    // acted yet and the operation can still fail.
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
      expect(describeAuditEntry(entry(action))).toBe(sentence);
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
    // Rows written before refusals were recorded as unsuccessful still say
    // success: true; the outcome in the details decides.
    expect(auditOutcome(refused)).toBe('refused');
    expect(auditOutcome({ ...refused, success: false })).toBe('refused');
    const applied = entry('agent.profiling.stop', { outcome: 'applied', run_id: 'admin-1' });
    expect(describeAuditEntry(applied)).toBe('Turned measurements off');
    expect(auditOutcome(applied)).toBe('done');
    expect(auditOutcome({ ...applied, outcome: 'failed' })).toBe('failed');
  });

  it('reads a replayed Start or Stop as a repeat that changed nothing', () => {
    // A retried request id, or a Stop with nothing running: the control did
    // not move, and an experiment started since may still be running.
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
      note: 'owned by ada (…EG598F)',
      title: 'token:atk_01KQ',
      owner: { name: 'ada (…EG598F)', id: '01KQGM0E6VEG598F' },
    });
    expect(describeActor(byToken, owner).note).toBe('owned by you');
    expect(describeActor({ ...byToken, actor_deleted: true }, null).note).toBe(
      'owned by ada (…EG598F), since closed',
    );
    expect(describeActor({ ...byToken, actor_deleted: true, actor_erased: true }, null).note).toBe(
      'owned by ada (…EG598F), since erased',
    );
  });

  it('falls back to the id when the token cannot be found', () => {
    const lost = { ...byToken, actor_label: null, actor_token: null };
    expect(describeActor(lost, null)).toMatchObject({
      label: 'Admin token · atk_01KQ',
      note: 'owned by an account',
      owner: { id: null },
    });
  });

  it('says what was done with the tokens', () => {
    const owner = { target_user_id: '01KQGM0E6VEG598F', subject_label: 'ada' };
    expect(
      describeAuditEntry(
        entry('agent.admin_token.create', { name: 'deploy-bot', scope: 'deploy' }, owner),
      ),
    ).toBe('Created admin token deploy-bot with the deploy scope, owned by ada (…EG598F)');
    expect(
      describeAuditEntry(entry('agent.admin_token.revoke', { name: 'deploy-bot' }, owner)),
    ).toBe('Revoked admin token deploy-bot, owned by ada (…EG598F)');
    expect(
      describeAuditEntry(
        entry('agent.admin_token.shared_use', {
          method: 'GET',
          route: '/admin/agent/runner-hosts',
          window_s: 3600,
        }),
      ),
    ).toBe(
      'Used the shared recovery token for GET /admin/agent/runner-hosts. Further uses from the same address in the next hour are not listed',
    );
    // Behind a proxy or a tunnel the row stands for one User-Agent at the address.
    expect(
      describeAuditEntry(
        entry('agent.admin_token.shared_use', {
          method: 'GET',
          route: '/admin/agent/runner-hosts',
          window_s: 3600,
          user_agent_hash: '3f1c0a5e9b2d4c71',
        }),
      ),
    ).toBe(
      'Used the shared recovery token for GET /admin/agent/runner-hosts. Further uses from the same address and User-Agent in the next hour are not listed',
    );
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
    expect(describeAuditEntry(entry('agent.local_account.approve', {}, about))).toBe(
      'Approved alice@example.com (…045CW6)',
    );
    expect(describeAuditEntry(entry('agent.local_account.grant_admin', {}, about))).toBe(
      'Made alice@example.com (…045CW6) an administrator',
    );
    expect(
      describeAuditEntry(
        entry(
          'agent.local_account.erase',
          {},
          { ...about, subject_deleted: true, subject_erased: true },
        ),
      ),
    ).toBe('Erased alice@example.com (…045CW6) and all of its data');
    expect(describeAuditEntry(entry('agent.local_account.signup', {}, about))).toBe(
      'alice@example.com (…045CW6) signed up',
    );
  });

  it("tells an account's limit on running turns, no limit and the default apart", () => {
    const change = (from: unknown, to: unknown) =>
      describeAuditEntry(
        entry(
          'agent.local_account.set_running_turns',
          { from: { running_turns: from }, to: { running_turns: to } },
          about,
        ),
      );
    expect(change('default', 5)).toBe(
      "Set alice@example.com (…045CW6)'s running turns limit to 5 (was the default)",
    );
    expect(change(5, 'no limit')).toBe(
      "Set alice@example.com (…045CW6)'s running turns limit to no limit (was 5)",
    );
    expect(change('no limit', 'default')).toBe(
      "Set alice@example.com (…045CW6)'s running turns limit to the default (was no limit)",
    );
  });

  it('words the stored delete and resume as Close and Reopen, old rows included', () => {
    // The action keys stay as stored; only the sentence names them as the console does.
    expect(describeAuditEntry(entry('agent.local_account.delete', {}, about))).toBe(
      'Closed account alice@example.com (…045CW6)',
    );
    expect(
      describeAuditEntry(
        entry('agent.local_account.delete', {}, { ...about, subject_deleted: true }),
      ),
    ).toBe('Closed account alice@example.com (…045CW6)');
    expect(describeAuditEntry(entry('agent.local_account.resume', {}, about))).toBe(
      'Reopened account alice@example.com (…045CW6)',
    );
    expect(describeAuditEntry(entry('agent.local_account.self_delete', {}, about))).toBe(
      'alice@example.com (…045CW6) closed its own account',
    );
    // Any other row about an account closed since says so.
    expect(
      describeAuditEntry(
        entry('agent.local_account.approve', {}, { ...about, subject_deleted: true }),
      ),
    ).toBe('Approved alice@example.com (…045CW6), since closed');
  });

  it('says erased, not closed, for an account erased since', () => {
    // Erasure keeps the stored `deleted` state, so `subject_erased` tells the two apart.
    const erased = { ...about, subject_deleted: true, subject_erased: true };
    expect(describeAuditEntry(entry('agent.local_account.suspend', {}, erased))).toBe(
      'Suspended alice@example.com (…045CW6), since erased',
    );
    // Closing does not say the account was erased later; this adds it.
    expect(describeAuditEntry(entry('agent.local_account.delete', {}, erased))).toBe(
      'Closed account alice@example.com (…045CW6), since erased',
    );
    expect(
      describeAuditEntry(entry('agent.sandbox.delete.requested', { sandbox_id: 'asbx_1' }, erased)),
    ).toContain('alice@example.com (…045CW6), since erased');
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
    expect(describeAuditEntry(entry('agent.local_account.suspend', {}, nameless))).toBe(
      'Suspended Unnamed user (…045CW6)',
    );
    expect(accountName(null, null)).toBe('an account');
  });

  it('says an account removed its phone number', () => {
    expect(describeAuditEntry(entry('agent.local_account.remove_phone', {}, about))).toBe(
      'alice@example.com (…045CW6) removed its phone number',
    );
  });

  it('says an account linked or unlinked a sign-in provider', () => {
    expect(describeAuditEntry(entry('agent.local_account.link_provider', {}, about))).toBe(
      'alice@example.com (…045CW6) linked a sign-in provider',
    );
    expect(describeAuditEntry(entry('agent.local_account.unlink_provider', {}, about))).toBe(
      'alice@example.com (…045CW6) unlinked a sign-in provider',
    );
  });

  it('says whose sandbox an administrator acted on', () => {
    expect(
      describeAuditEntry(
        entry(
          'agent.sandbox.delete.requested',
          { sandbox_id: 'asbx_1' },
          {
            target_user_id: 'owner-1',
            subject_label: 'bob',
          },
        ),
      ),
    ).toBe("Requested deleting bob (owner-1)'s sandbox asbx_1");
  });

  it('describes sign-up domains and mail to accounts', () => {
    expect(
      describeAuditEntry(
        entry('agent.local_signup_domain.add', { domain: 'harvard.edu', wildcard: true }),
      ),
    ).toBe('Allowed sign-up from *.harvard.edu');
    expect(describeAuditEntry(entry('agent.local_broadcast.create', { recipients: 1 }))).toBe(
      'Sent mail to 1 account',
    );
  });
});

describe('describeResult', () => {
  it('says what came of a request recorded before it ran', () => {
    const requested = entry('agent.compute.server.add', {}, { outcome: 'requested' });
    expect(describeResult(requested)).toBe('Still in progress');
    expect(
      describeResult({ ...requested, result: 'applied', result_at: '2026-10-09T12:02:30Z' }),
    ).toBe('Completed 2 min later');
    expect(
      describeResult({ ...requested, result: 'failed', result_at: '2026-10-09T15:00:00Z' }),
    ).toBe('Failed 3 h later');
    expect(describeResult({ ...requested, result: 'cancelled' })).toBe('Cancelled');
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
      age: '6 h',
    });
    expect(describeStale(running, at('2026-10-10T10:00:00Z'))?.age).toBe('21 h');
    expect(describeStale(running, at('2026-10-12T13:00:00Z'))?.age).toBe('3 d');
  });

  it('counts from the request when there is no operation to read', () => {
    expect(describeStale(requested, at('2026-10-09T20:00:00Z'))).toEqual({
      since: '2026-10-09T12:00:00Z',
      age: '8 h',
    });
  });

  it('never marks a finished request or an action that ran at once', () => {
    const later = at('2026-10-12T00:00:00Z');
    expect(describeStale({ ...requested, result: 'failed' }, later)).toBeNull();
    expect(describeStale(entry('agent.runner_host.drain'), later)).toBeNull();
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
      describeAuditEntry(
        entry('agent.operator_model_connection.create', {
          ...connection,
          base_url: 'https://api.example.com/v1',
          models: ['house-fast', 'house-deep'],
        }),
      ),
    ).toBe('Added provided model connection House with 2 models, disabled');
    expect(
      describeAuditEntry(
        entry('agent.operator_model_connection.create', { ...connection, models: ['one'] }),
      ),
    ).toBe('Added provided model connection House with 1 model, disabled');
  });

  it('names what an edit changed, in the form’s words', () => {
    expect(
      describeAuditEntry(
        entry('agent.operator_model_connection.update', {
          ...connection,
          changed: ['base_url', 'models', 'name'],
        }),
      ),
    ).toBe('Changed provided model connection House: Base URL, models, name');
    expect(
      describeAuditEntry(
        entry('agent.operator_model_connection.update', {
          ...connection,
          changed: ['model_notes'],
        }),
      ),
    ).toBe('Changed provided model connection House: model descriptions');
    // A field the form no longer has reads as it was recorded.
    expect(
      describeAuditEntry(
        entry('agent.operator_model_connection.update', {
          ...connection,
          changed: ['name', 'user_daily_budget_microusd'],
        }),
      ),
    ).toBe('Changed provided model connection House: name, user_daily_budget_microusd');
    expect(describeAuditEntry(entry('agent.operator_model_connection.update', connection))).toBe(
      'Changed provided model connection House',
    );
  });

  it('says a key was replaced without ever showing one', () => {
    const sentence = describeAuditEntry(
      entry('agent.operator_model_connection.rotate_key', { ...connection, api_key: '[redacted]' }),
    );
    expect(sentence).toBe('Replaced the API key of provided model connection House');
    expect(sentence).not.toContain('redacted');
  });

  it('says a connection was enabled, disabled or deleted', () => {
    expect(describeAuditEntry(entry('agent.operator_model_connection.enable', connection))).toBe(
      'Enabled provided model connection House',
    );
    expect(describeAuditEntry(entry('agent.operator_model_connection.disable', connection))).toBe(
      'Disabled provided model connection House',
    );
    expect(describeAuditEntry(entry('agent.operator_model_connection.delete', connection))).toBe(
      'Deleted provided model connection House',
    );
    // A row recorded without its name still reads as a sentence.
    expect(describeAuditEntry(entry('agent.operator_model_connection.delete', {}))).toBe(
      'Deleted a provided model connection',
    );
  });

  // What a removed form recorded: per-account budgets, access, request
  // allowances and hand-entered prices. Nothing writes these any more, so a
  // row of theirs reads by its action's name, like any action this page does
  // not know.
  it('reads a row of a removed allowance action by its name', () => {
    const account = { target_type: 'account', target_user_id: 'u-22222222-3333' };
    const details = { ...connection, model: 'house-fast', daily_requests: 1 };
    expect(describeAuditEntry(entry('agent.operator_model_user_limit.set', details, account))).toBe(
      'Operator model user limit set',
    );
    expect(describeAuditEntry(entry('agent.operator_model_connection.set_terms', details))).toBe(
      'Operator model connection set terms',
    );
    expect(hasSentence('agent.operator_model_user_budget.set')).toBe(false);
  });
});

describe('every declared action', () => {
  it('has a sentence of its own on this page', () => {
    // actions.json is the backend's registry, checked against it by
    // tests/unit/test_audit_registry.py.
    const missing = actions.map((item) => item.action).filter((action) => !hasSentence(action));
    expect(missing).toEqual([]);
  });
});

describe('describeWhen', () => {
  inTimeZone('America/New_York');

  it('is relative for the last day, then a date', () => {
    const now = Date.parse('2026-10-09T12:00:00Z');
    expect(describeWhen('2026-10-09T11:59:30Z', now)).toBe('Just now');
    expect(describeWhen('2026-10-09T11:58:00Z', now)).toBe('2 min ago');
    expect(describeWhen('2026-10-09T09:00:00Z', now)).toBe('3 h ago');
    expect(describeWhen('2026-10-08T09:00:00Z', now)).toBe('Yesterday');
    expect(describeWhen('2026-10-01T09:00:00Z', now)).not.toMatch(/ago/);
  });

  it("counts the viewer's local days, as the exact time on hover does, so Yesterday is only the day before", () => {
    // 8:00 on October 9 in New York.
    const now = Date.parse('2026-10-09T12:00:00Z');
    // 0:30 on October 8 there.
    expect(describeWhen('2026-10-08T04:30:00Z', now)).toBe('Yesterday');
    // Under two days old, but two days back there: 23:30 on October 7, which
    // is October 8 in UTC.
    expect(describeWhen('2026-10-08T03:30:00Z', now)).toBe('Oct 7');
    expect(describeWhen('2026-10-07T13:00:00Z', now)).toBe('Oct 7');
  });
});
