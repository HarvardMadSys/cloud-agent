import { describe, expect, it, vi } from 'vitest';

import type { Change } from '@/components/features/admin/values/types';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import { applicationSave } from './applicationSave';
import { accountProviderSnapshot } from './settingsTestFixtures';

const HOST = 'accounts.smtp_host';
const PASSWORD = 'accounts.smtp_password';
const FROM = 'accounts.smtp_from';

const change = (key: string, from: Change['from'], to: Change['to']): Change => ({
  document: 'application',
  key,
  from,
  to,
});
const MINE = change(HOST, 'old.example.org', 'mine.example.org');

const at = (revision: number, host: string, over: Partial<AgentAdminSettings> = {}) =>
  accountProviderSnapshot({ [HOST]: host }, { revision, ...over });
const outOfDate = () => new APIError('UNKNOWN_ERROR', 'Settings changed after this review.', 409);

/** A server that holds `now` and refuses a save made at another revision. */
function store(shown: AgentAdminSettings, now = shown) {
  const send = vi.fn(async (_values: Record<string, unknown>, revision: number) => {
    if (revision !== now.revision) throw outOfDate();
    return { ...now, revision: revision + 1 };
  });
  const readAgain = vi.fn(async () => now);
  return {
    send,
    readAgain,
    save: applicationSave({ current: async () => shown, readAgain, send }),
  };
}

describe('saving application settings', () => {
  it('sends the new values at the revision that is shown', async () => {
    const { send, readAgain, save } = store(at(3, 'old.example.org'));
    expect(await save([MINE, change(PASSWORD, true, null)], '')).toEqual({
      saved: [{ document: 'application', revision: 4 }],
    });
    expect(send).toHaveBeenCalledExactlyOnceWith(
      { [HOST]: 'mine.example.org', [PASSWORD]: null },
      3,
    );
    expect(readAgain).not.toHaveBeenCalled();
  });

  it('saves again without a question when only other settings were saved meanwhile', async () => {
    const { send, save } = store(at(3, 'old.example.org'), at(7, 'old.example.org'));
    expect(await save([MINE], '')).toEqual({ saved: [{ document: 'application', revision: 8 }] });
    expect(send.mock.calls.map(([, revision]) => revision)).toEqual([3, 7]);
  });

  it('reports a reviewed setting that somebody else changed, and saves nothing', async () => {
    const { send, save } = store(at(3, 'old.example.org'), at(4, 'theirs.example.org'));
    expect(await save([MINE, change(FROM, '', 'me@example.org')], '')).toEqual({
      conflicts: [{ document: 'application', key: HOST, value: 'theirs.example.org' }],
    });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('has no conflict where the value already is what I want, or the default I chose', async () => {
    const same = store(at(3, 'old.example.org'), at(4, 'mine.example.org'));
    expect(await same.save([MINE], '')).toHaveProperty('saved');
    const usual = store(at(3, 'old.example.org'), at(4, ''));
    expect(await usual.save([change(HOST, 'old.example.org', null)], '')).toHaveProperty('saved');
  });

  it('asks about a secret that somebody set or removed meanwhile', async () => {
    const holds = (set: boolean) => ({ secret_configured: { [PASSWORD]: set } });
    const removed = store(at(3, '', holds(true)), at(4, '', holds(false)));
    expect(await removed.save([change(PASSWORD, true, 'new')], '')).toEqual({
      conflicts: [{ document: 'application', key: PASSWORD, value: false }],
    });
    const both = store(at(3, '', holds(true)), at(4, '', holds(false)));
    expect(await both.save([change(PASSWORD, true, null)], '')).toHaveProperty('saved');
    const set = store(at(3, '', holds(false)), at(4, '', holds(true)));
    expect(await set.save([change(PASSWORD, false, 'new')], '')).toEqual({
      conflicts: [{ document: 'application', key: PASSWORD, value: true }],
    });
  });

  it('tells a refusal that names a setting from one that names none', async () => {
    const { send, save } = store(at(3, 'old.example.org'));
    send.mockRejectedValueOnce(
      new APIError('invalid_setting', 'No such host.', 422, { setting: HOST }),
    );
    expect(await save([MINE], '')).toEqual({
      refused: [{ document: 'application', key: HOST, message: 'No such host.' }],
    });
    send.mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'One of the two is required.', 422));
    expect(await save([MINE], '')).toEqual({ failed: 'One of the two is required.' });
    send.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    expect(await save([MINE], '')).toEqual({ failed: 'Failed to fetch' });
  });

  it('says why a save is refused at the revision that is saved', async () => {
    const { send, save } = store(at(3, 'old.example.org'));
    send.mockRejectedValueOnce(new APIError('CONFLICT', 'The Terms come from a file.', 409));
    expect(await save([MINE], '')).toEqual({ failed: 'The Terms come from a file.' });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('gives up when others keep saving', async () => {
    let revision = 3;
    const send = vi.fn().mockImplementation(async () => {
      throw outOfDate();
    });
    const save = applicationSave({
      current: async () => at(revision, 'old.example.org'),
      readAgain: async () => at((revision += 1), 'old.example.org'),
      send,
    });
    expect(await save([MINE], '')).toEqual({
      failed: 'Others are saving settings at the same time. Try again.',
    });
    expect(send).toHaveBeenCalledTimes(5);
  });
});
