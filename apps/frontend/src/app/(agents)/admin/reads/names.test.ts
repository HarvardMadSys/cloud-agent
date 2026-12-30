// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { lookupAccounts } from '@/lib/api/accountLookup';
import { fetchWithAuth } from '@/lib/api/client';
import { deferred } from '@/test/deferred';

import { resetAccountNames } from '../accountNames';
import { session, turn } from './activity';
import { auditEntry } from './audit';
import { sandboxDetail, sandboxHistory } from './sandboxes';
import { settingHistory } from './settingHistory';
import { team } from './teams';
import { mailMessage } from './users';

vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  fetchWithAuth: vi.fn(),
}));

const ADA = '01ADA';
const BEN = '01BEN';

/** Each read behind a page whose facts name a person, with what it answers and whom it names. */
const READS: [string, () => Promise<unknown>, (path: string) => unknown, string[]][] = [
  ['a turn', () => turn.read('admin', 'job'), () => ({ run: { user_id: ADA } }), [ADA]],
  [
    'a task',
    () => session.read('admin', 'thread', {}),
    () => ({ conversation: { user_id: ADA } }),
    [ADA],
  ],
  [
    'an entry of the Audit log',
    () => auditEntry.read('admin', 7),
    () => ({ entries: [{ id: 7, actor_account_id: ADA, target_user_id: BEN }] }),
    [ADA, BEN],
  ],
  [
    'the history of a setting',
    () => settingHistory.read('admin', { document: 'application', key: 'max_attempts' }, 1, null),
    () => ({ changes: [{ by: { actor_account_id: ADA } }], next_before: null }),
    [ADA],
  ],
  [
    'a sandbox',
    () => sandboxDetail.read('admin', 'box'),
    () => ({ sandbox: { user_id: ADA } }),
    [ADA],
  ],
  [
    'the history of a sandbox',
    () => sandboxHistory.read('admin', 'box'),
    () => ({ sandbox: { user_id: ADA }, events: [] }),
    [ADA],
  ],
  [
    'a team',
    () => team.read('admin', 'team'),
    (path) => (path.includes('audit') ? { events: [] } : { team: { owner: { user_id: ADA } } }),
    [ADA],
  ],
  [
    'an announcement',
    () => mailMessage.read('admin', 'mail', 0),
    () => ({ broadcast: { created_by: `admin:${ADA}` }, recipients: [] }),
    [ADA],
  ],
];

beforeEach(() => {
  resetAccountNames();
  vi.mocked(lookupAccounts).mockReset();
});

describe('the read behind a page whose facts name a person', () => {
  it.each(READS)('waits for the name: %s', async (_what, read, answer, ids) => {
    vi.mocked(fetchWithAuth).mockImplementation(async (path) =>
      Response.json(answer(String(path))),
    );
    const names = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValue(names.promise);
    const arrived = vi.fn();
    const reading = read().then(arrived);
    await vi.waitFor(() => expect(lookupAccounts).toHaveBeenCalledWith(ids));
    await new Promise((resolve) => setTimeout(resolve));
    expect(arrived).not.toHaveBeenCalled();
    names.resolve({ accounts: [] });
    await reading;
    expect(arrived).toHaveBeenCalled();
  });
});
