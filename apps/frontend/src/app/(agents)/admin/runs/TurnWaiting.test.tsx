// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clockTime } from '@/components/features/admin/dates';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import type { AdminTurnWait } from '@/lib/api/adminRuns';

import { TurnWaiting } from './TurnWaiting';

const RUN = { user_id: 'user-ada', runtime: 'claude-code' };

const NOTHING: Omit<AdminTurnWait, 'cause'> = {
  said_of: null,
  host: null,
  physical_host: null,
  sandbox_id: null,
  slots_used: null,
  slots: null,
  earlier: null,
  running_turns: null,
  turn_limit: null,
  own_limit: null,
  retry_at: null,
  reason: null,
};
const ITS_SANDBOX = { sandbox_id: 'asbx_1' };
const ON_OAK = { host: 'runner-a', physical_host: 'oak' };
const ONLY_OAK = { ...ON_OAK, said_of: 'only' } as const;
const NEAREST_OAK = { ...ON_OAK, said_of: 'nearest' } as const;
const EVERY = { said_of: 'every' } as const;

function line(wait: Partial<AdminTurnWait> & Pick<AdminTurnWait, 'cause'>) {
  render(<TurnWaiting wait={{ ...NOTHING, ...wait }} run={RUN} />);
  return screen.getByRole('group', { name: 'Why it waits' });
}

function links(shown: HTMLElement): (string | null)[] {
  return within(shown)
    .queryAllByRole('link')
    .map((link) => link.getAttribute('href'));
}

beforeEach(() => {
  vi.mocked(lookupAccounts).mockResolvedValue({
    accounts: [
      {
        id: 'user-ada',
        email: 'ada@example.test',
        status: 'active',
        waitlist: { purpose: '' },
        identity: { user_name: 'Ada Marsh', label: 'ada@example.test' },
      } as AccountEntry,
    ],
  });
});
afterEach(cleanup);

const RETRY_AT = '2026-12-29T12:00:30Z';
const SERVERS = '/admin/servers';
const OAK = '/admin/servers/runner-a';
const SANDBOX = '/admin/sandboxes/asbx_1';

describe('why a turn waits', () => {
  it.each<[Partial<AdminTurnWait> & Pick<AdminTurnWait, 'cause'>, string, string[]]>([
    [
      { cause: 'not_set_up' },
      'No turn can start: the server signing key is empty.',
      ['/admin/settings#control_signing_secret'],
    ],
    [
      { cause: 'handed_back', ...ON_OAK, reason: 'sandbox_disk_full' },
      'oak gave this turn back before it began: it has no disk space to save the task’s files. It is offered to the servers again.',
      [OAK],
    ],
    [
      { cause: 'handed_back', ...ON_OAK, reason: 'credential_unavailable' },
      'The control plane gave this turn back before it began: something the turn needs, such as a credential, was not available. It is offered to the servers again.',
      [],
    ],
    [
      { cause: 'handed_back', ...ON_OAK, reason: 'some_code', retry_at: RETRY_AT },
      `This turn was given back before it began (some_code). It is offered again at ${clockTime(RETRY_AT)}.`,
      [],
    ],
    [
      { cause: 'handed_back', ...ON_OAK },
      'This turn was given back before it began. It is offered to the servers again.',
      [],
    ],
    [
      { cause: 'earlier_turn', earlier: { id: 'job-2', turn_no: 2, state: 'running' } },
      'Turn 2 of this task is still running.',
      ['/admin/runs/job-2'],
    ],
    [
      { cause: 'earlier_turn', earlier: { id: 'job-2', turn_no: 2, state: 'queued' } },
      'Turn 2 of this task comes first, and waits too.',
      ['/admin/runs/job-2'],
    ],
    [
      { cause: 'server_removed', ...ONLY_OAK },
      'Only oak can run this turn, and it was removed. The turn starts if the server is added back.',
      [OAK],
    ],
    [
      { cause: 'server_offline', ...ONLY_OAK },
      'Only oak can run this turn, and it is offline.',
      [OAK],
    ],
    [
      { cause: 'server_offline', ...EVERY },
      'No server that can run this turn is online.',
      [SERVERS],
    ],
    [
      { cause: 'server_outdated', ...ONLY_OAK },
      'Only oak can run this turn, and it has to be updated first.',
      [OAK],
    ],
    [
      { cause: 'server_outdated', ...EVERY },
      'No server that is online runs the current version, which a new sandbox needs.',
      [SERVERS],
    ],
    [
      { cause: 'server_held', ...EVERY },
      'Every server that could run this turn is kept from new turns by its lease or by an operation on it.',
      [SERVERS],
    ],
    [
      { cause: 'server_provider_not_ready', ...ONLY_OAK },
      'Only oak can run this turn, and it is not ready at its cloud provider.',
      [OAK],
    ],
    [
      { cause: 'server_provider_not_read', ...NEAREST_OAK },
      'No server can take this turn now. The nearest is oak, which takes no new sandbox while its state at the cloud provider is not known.',
      [SERVERS, OAK],
    ],
    [
      { cause: 'server_draining', ...ONLY_OAK },
      'Only oak can run this turn, and it is paused, being updated or being removed.',
      [OAK],
    ],
    [
      { cause: 'server_not_ready', ...EVERY },
      'Every server that could run this turn is not ready yet.',
      [SERVERS],
    ],
    [
      { cause: 'server_short_of_room', ...EVERY },
      'Every server that could run this turn is short of storage or memory.',
      [SERVERS],
    ],
    [
      { cause: 'server_full', ...ONLY_OAK, slots_used: 8, slots: 8 },
      'Only oak can run this turn, and it is full, with 8 of 8 places taken.',
      [OAK],
    ],
    [
      { cause: 'server_full', ...EVERY, slots_used: 24, slots: 24 },
      'Every server that could run this turn is full, with 24 of 24 places taken.',
      [SERVERS],
    ],
    [
      { cause: 'server_full', ...NEAREST_OAK, slots_used: 8, slots: 8 },
      'No server can take this turn now. The nearest is oak, which is full, with 8 of 8 places taken.',
      [SERVERS, OAK],
    ],
    [
      { cause: 'server_full', ...ONLY_OAK, slots_used: 11, slots: 10 },
      'Only oak can run this turn, and it is full, with 11 places taken, and its limit is 10.',
      [OAK],
    ],
    [
      { cause: 'server_full', ...EVERY, slots_used: 27, slots: 26 },
      'Every server that could run this turn is full, with 27 places taken, and their limit is 26.',
      [SERVERS],
    ],
    [
      { cause: 'server_without_isolation', ...ONLY_OAK },
      'Only oak can run this turn, and it has no virtual machine isolation (Kata), which the turn needs.',
      [OAK],
    ],
    [
      { cause: 'server_without_isolation', ...EVERY },
      'This turn needs a server with virtual machine isolation (Kata), and there is none.',
      [SERVERS],
    ],
    [
      { cause: 'restore_failed', ...NEAREST_OAK, ...ITS_SANDBOX },
      'No server can take this turn now. The nearest is oak, which failed to restore the sandbox, and waits a while.',
      [SERVERS, OAK],
    ],
    [
      { cause: 'sandbox_left_server', ...ON_OAK, ...ITS_SANDBOX },
      'Its sandbox was moved away from oak, which cannot take it back, and there is no other server that can run this turn.',
      [SANDBOX, OAK],
    ],
    [
      { cause: 'sandbox_busy', ...ITS_SANDBOX },
      'Its sandbox is being stopped, deleted, copied or restored.',
      [SANDBOX],
    ],
    [
      { cause: 'archives_off', ...ITS_SANDBOX },
      'Its sandbox is only in its S3 checkpoint, and Sandbox archives is off.',
      [SANDBOX, '/admin/settings/sandboxes#enabled'],
    ],
    [
      { cause: 'restore_failed', ...ITS_SANDBOX },
      'The last restore of its sandbox failed. The next one waits a while.',
      [SANDBOX],
    ],
    [
      { cause: 'restoring', ...ON_OAK, ...ITS_SANDBOX },
      'oak is restoring its sandbox.',
      [OAK, SANDBOX],
    ],
    [{ cause: 'starting', ...ON_OAK }, 'oak is starting it.', [OAK]],
  ])('says %o', (wait, words, hrefs) => {
    const shown = line(wait);
    expect(shown).toHaveTextContent(words);
    expect(links(shown)).toEqual(hrefs);
  });

  it.each<[string, string]>([
    ['control_plane_unavailable', 'the control plane did not answer it'],
    ['launch_failed', 'it could not start the turn’s process'],
    ['sandbox_busy', 'the sandbox was busy'],
    ['sandbox_checkpoint_invalid', 'it found the sandbox’s checkpoint invalid'],
    ['sandbox_manager_timeout', 'it did not load the environment’s snapshot in time'],
    ['sandbox_manager_unavailable', 'its sandbox service did not answer'],
    ['sandbox_out_of_processes', 'the sandbox had no process left for it'],
    ['sandbox_restore_failed', 'it could not restore the sandbox'],
    ['sandbox_stopped', 'the sandbox was not running'],
    ['source_stopped', 'the download of its repository was stopped'],
  ])('says what %s means of the server that sent it', (reason, words) => {
    const shown = line({ cause: 'handed_back', ...ON_OAK, reason });
    expect(shown).toHaveTextContent(`oak gave this turn back before it began: ${words}.`);
  });

  it.each<[string, string]>([
    ['claim_failed', 'it could not prepare the turn for a server'],
    ['fork_in_progress', 'the task was being forked'],
    ['host_not_online', 'the server had stopped taking new tasks'],
  ])('does not blame the server for %s, which the control plane decides', (reason, words) => {
    const shown = line({ cause: 'handed_back', ...ON_OAK, reason });
    expect(shown).toHaveTextContent(
      `The control plane gave this turn back before it began: ${words}.`,
    );
    expect(shown).not.toHaveTextContent('oak');
  });

  it('names the account, and links to where its limit is set', async () => {
    const own = line({ cause: 'account_limit', running_turns: 1, turn_limit: 1, own_limit: true });
    expect(await within(own).findByText('Ada Marsh')).toBeInTheDocument();
    expect(own).toHaveTextContent('is running 1 turn, and this account may run 1 at once.');
    expect(links(own)).toEqual(['/admin/users/user-ada']);
    cleanup();

    const shared = line({
      cause: 'account_limit',
      running_turns: 5,
      turn_limit: 3,
      own_limit: false,
    });
    await within(shared).findByText('Ada Marsh');
    expect(shared).toHaveTextContent('is running 5 turns, and an account may run 3 at once.');
    expect(links(shared)).toEqual([
      '/admin/users/user-ada',
      '/admin/settings#turns.max_running_per_user',
    ]);
  });

  it('says what the owner has to do, or may not do any more', async () => {
    const signIn = line({ cause: 'sign_in' });
    await within(signIn).findByText('Ada Marsh');
    expect(signIn).toHaveTextContent('has to sign in to Claude Code first.');
    cleanup();
    const gone = line({ cause: 'account_out_of_use' });
    await within(gone).findByText('Ada Marsh');
    expect(gone).toHaveTextContent('may not use agents any more, so this turn will be cancelled.');
  });

  it('guesses nothing for a cause that is not known, or that is new to this release', () => {
    for (const cause of ['unknown', 'a_later_cause' as AdminTurnWait['cause']] as const) {
      const { container } = render(<TurnWaiting wait={{ ...NOTHING, cause }} run={RUN} />);
      expect(container).toBeEmptyDOMElement();
    }
  });
});
