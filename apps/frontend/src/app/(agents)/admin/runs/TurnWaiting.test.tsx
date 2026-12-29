// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import type { AdminTurnWait } from '@/lib/api/adminRuns';

import { TurnWaiting } from './TurnWaiting';

const RUN = { user_id: 'user-ada', runtime: 'claude-code' };

const NOTHING: Omit<AdminTurnWait, 'cause'> = {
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

const SERVERS = '/admin/servers';
const OAK = '/admin/servers/runner-a';
const SANDBOX = '/admin/sandboxes/asbx_1';

describe('why a turn waits', () => {
  it.each<[Partial<AdminTurnWait> & Pick<AdminTurnWait, 'cause'>, string, string[]]>([
    [
      { cause: 'not_set_up' },
      'No turn can start: the server signing key is empty.',
      ['/admin/settings#application-setting-control_signing_secret'],
    ],
    [
      { cause: 'handed_back', ...ON_OAK, reason: 'sandbox_disk_full' },
      'oak gave this turn back before it began: it has no disk space to save the task’s files. It is offered to the servers again.',
      [OAK],
    ],
    [
      { cause: 'handed_back', reason: 'some_new_code', retry_at: '2026-12-29T12:00:30Z' },
      'A server gave this turn back before it began (some_new_code). It is offered again at Dec 29, 2026',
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
      { cause: 'server_removed', ...ON_OAK },
      'Only oak can run this turn, and it was removed. The turn starts if the server is added back.',
      [OAK],
    ],
    [
      { cause: 'server_offline', ...ON_OAK },
      'Only oak can run this turn, and it is offline.',
      [OAK],
    ],
    [{ cause: 'server_offline' }, 'No server that can run this turn is online.', [SERVERS]],
    [
      { cause: 'server_outdated', ...ON_OAK },
      'Only oak can run this turn, and it has to be updated first.',
      [OAK],
    ],
    [
      { cause: 'server_outdated' },
      'No server that is online runs the current version, which a new sandbox needs.',
      [SERVERS],
    ],
    [
      { cause: 'server_held' },
      'Every server that could run this turn is kept from new turns by its lease or by an operation on it.',
      [SERVERS],
    ],
    [
      { cause: 'server_draining', ...ON_OAK },
      'Only oak can run this turn, and it takes no new turns while it is paused, updated or removed.',
      [OAK],
    ],
    [
      { cause: 'server_not_ready' },
      'Every server that could run this turn is not ready yet.',
      [SERVERS],
    ],
    [
      { cause: 'server_short_of_room' },
      'Every server that could run this turn is short of storage or memory.',
      [SERVERS],
    ],
    [
      { cause: 'server_full', ...ON_OAK, slots_used: 8, slots: 8 },
      'Only oak can run this turn, and it is full, with 8 of 8 places taken.',
      [OAK],
    ],
    [
      { cause: 'server_full', slots_used: 24, slots: 24 },
      'Every server that could run this turn is full, with 24 of 24 places taken.',
      [SERVERS],
    ],
    [
      { cause: 'sandbox_busy', ...ITS_SANDBOX },
      'Its sandbox is being stopped, deleted or copied.',
      [SANDBOX],
    ],
    [
      { cause: 'archives_off', ...ITS_SANDBOX },
      'Its sandbox is only in its S3 checkpoint, and Sandbox archives is off.',
      [SANDBOX, '/admin/settings?tab=sandbox'],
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
      '/admin/settings#application-setting-turns.max_running_per_user',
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
