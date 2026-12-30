import { describe, expect, it, vi } from 'vitest';

import type { Change } from '@/components/features/admin/values/types';
import { ANSWER_LOST } from '@/components/features/admin/values/words';
import {
  CONFIGURATION_CHANGED,
  SAVED_NOT_LOADED,
  SETTINGS_REFUSED,
} from '@/lib/api/adminConfiguration';
import { APIError } from '@/lib/utils/errors';
import { settingsServer } from '@/test/settings';

import { configurationSave } from './configurationSave';

const HOST = 'accounts.smtp_host';
const PASSWORD = 'accounts.smtp_password';
const FROM = 'accounts.smtp_from';

const change = (key: string, from: Change['from'], to: Change['to'], revision = 1): Change => ({
  document: 'application',
  key,
  from,
  to,
  revision,
});
const MINE = change(HOST, '', 'mine.example.org');

/** What saves to `server`, which refuses what somebody else has changed since. */
function store(server = settingsServer()) {
  const readAgain = vi.fn(async () => server.read());
  const send = vi.fn(async (sent: Parameters<typeof server.save>[0]) => {
    const settings = server.changedSince(sent);
    if (settings.length) throw new APIError(CONFIGURATION_CHANGED, 'Changed.', 409, { settings });
    return server.save(sent);
  });
  const parts = { current: async () => server.read(), readAgain, send };
  const elsewhere = (changes: Record<string, unknown>) =>
    server.save({ documents: [{ document: 'application', reviewed_revision: 0, changes }] });
  return {
    server,
    send,
    readAgain,
    elsewhere,
    save: configurationSave(parts),
  };
}

describe('saving settings', () => {
  it('sends each change with the revision it was made from', async () => {
    const { send, save } = store();
    const bucket = { ...change('bucket', '', 'copies', 4), document: 'sandbox-archive' };
    await save([change(FROM, '', 'a@example.org', 7), { ...MINE, revision: 3 }, bucket], 'Why');
    expect(send).toHaveBeenCalledExactlyOnceWith({
      note: 'Why',
      documents: [
        {
          document: 'application',
          reviewed_revision: 3,
          reviewed: { [FROM]: 7, [HOST]: 3 },
          changes: { [FROM]: 'a@example.org', [HOST]: 'mine.example.org' },
        },
        {
          document: 'sandbox-archive',
          reviewed_revision: 4,
          reviewed: { bucket: 4 },
          changes: { bucket: 'copies' },
        },
      ],
    });
  });

  it('asks nothing when only other settings were saved meanwhile', async () => {
    const { save, elsewhere } = store();
    elsewhere({ [FROM]: 'theirs@example.org' });
    expect(await save([MINE], '')).toEqual({
      saved: [{ document: 'application', revision: 3, replaced: [{ key: HOST, previous: '' }] }],
    });
  });

  it('reports what somebody else changed, read by this page or not, and saves nothing', async () => {
    const { server, save, elsewhere, readAgain } = store();
    elsewhere({ [HOST]: 'theirs.example.org' });
    expect(await save([MINE, change(FROM, '', 'me@example.org')], '')).toEqual({
      conflicts: [
        {
          document: 'application',
          key: HOST,
          value: 'theirs.example.org',
          revision: 2,
          by: 'Ada Marsh',
          at: '2026-12-29T10:00:00.000Z',
        },
      ],
    });
    expect(readAgain).toHaveBeenCalled();
    expect(server.savesOf('application')).toBe(1);
  });

  it('asks about a secret that somebody replaced, which looks the same', async () => {
    const { save, elsewhere } = store(
      settingsServer({ [`application/${PASSWORD}`]: { configured: true } }),
    );
    elsewhere({ [PASSWORD]: 'theirs' });
    expect(await save([change(PASSWORD, true, 'mine')], '')).toMatchObject({
      conflicts: [{ key: PASSWORD, value: true, revision: 2 }],
    });
  });

  it('counts as saved, with what is wrong, where the server cannot load what it saved', async () => {
    const { server, send, save, readAgain } = store();
    const warning = 'The changes are saved, but settings secrets cannot be loaded.';
    send.mockImplementationOnce(async (sent) => {
      server.save(sent);
      throw new APIError(SAVED_NOT_LOADED, warning, 503);
    });
    readAgain.mockRejectedValueOnce(new Error('No answer'));
    expect(await save([MINE], '')).toEqual({ saved: [], warning });
    expect(readAgain).toHaveBeenCalledOnce();
  });

  it('has nothing to take back where the server had it already', async () => {
    const { save, elsewhere } = store();
    elsewhere({ [HOST]: 'mine.example.org' });
    expect(await save([MINE], '')).toEqual({
      saved: [{ document: 'application', revision: 2, replaced: [] }],
    });
  });

  it('says what was replaced as its control takes it, and what of a long text is known', async () => {
    const { send, save } = store();
    const start = 'x'.repeat(4096);
    const one = { secret: false, value: 1 };
    send.mockResolvedValueOnce({
      documents: [
        {
          document: 'application',
          host: null,
          revision: 2,
          changes: [
            { ...one, key: 'repo_allowlist', previous: 'org/a, org/b' },
            { ...one, key: PASSWORD, secret: true, previous: true, final: 'Not recorded.' },
            {
              ...one,
              key: 'accounts.terms_text',
              previous: `${start}…`,
              final: 'Only the start.',
              previous_cut: { start, length: 5000 },
            },
          ],
        },
        {
          document: 'server',
          host: 'cedar',
          revision: 7,
          changes: [{ ...one, key: 'slots', previous: null, final: null, previous_cut: null }],
        },
      ],
    });
    expect(await save([MINE], '')).toEqual({
      saved: [
        {
          document: 'application',
          revision: 2,
          replaced: [
            { key: 'repo_allowlist', previous: ['org/a', 'org/b'] },
            { key: PASSWORD, previous: true, final: 'Not recorded.' },
            {
              key: 'accounts.terms_text',
              previous: `${start}…`,
              final: 'Only the start.',
              cut: { start, length: 5000 },
            },
          ],
        },
        {
          document: 'server',
          host: 'cedar',
          revision: 7,
          replaced: [{ key: 'slots', previous: null }],
        },
      ],
    });
  });

  it('says which destination of a secret somebody changed, and nothing of the secret', async () => {
    const { save, elsewhere } = store();
    elsewhere({ [HOST]: 'theirs.example.org' });
    expect(await save([change(PASSWORD, false, 'mine')], '')).toEqual({
      conflicts: [
        {
          document: 'application',
          key: PASSWORD,
          value: false,
          revision: 2,
          destinations: [
            {
              key: HOST,
              value: 'theirs.example.org',
              by: 'Ada Marsh',
              at: '2026-12-29T10:00:00.000Z',
            },
          ],
        },
      ],
    });
  });

  it('asks nothing while the page cannot show what somebody else saved', async () => {
    const { save, elsewhere, readAgain } = store();
    elsewhere({ [HOST]: 'theirs.example.org' });
    readAgain.mockRejectedValueOnce(new Error('The connection was lost.'));
    expect(await save([MINE], '')).toEqual({ failed: 'The connection was lost.' });
    expect(await save([MINE], '')).toHaveProperty('conflicts');
  });

  it('says to save again after the update where a conflict has no revision', async () => {
    const { send, save } = store();
    const settings = [{ document: 'application', key: HOST, value: 'theirs' }];
    send.mockRejectedValueOnce(new APIError(CONFIGURATION_CHANGED, 'Changed.', 409, { settings }));
    expect(await save([MINE], '')).toEqual({
      failed:
        'Nothing was saved, because the server is being updated. Save again when the update is finished.',
    });
  });

  it('has nothing to take back where the server does not say what it changed', async () => {
    const { send, save } = store();
    const saved = { document: 'application', host: null, revision: 2 };
    send.mockResolvedValueOnce({ documents: [saved] } as never);
    expect(await save([MINE], '')).toEqual({
      saved: [{ document: 'application', revision: 2, replaced: [] }],
    });
  });

  it('tells a refusal that names settings from one that names none', async () => {
    const { send, save } = store();
    const settings = [{ document: 'application', key: HOST, message: 'No such host.' }];
    send.mockRejectedValueOnce(new APIError(SETTINGS_REFUSED, 'Refused.', 422, { settings }));
    expect(await save([MINE], '')).toEqual({ refused: settings });
    send.mockRejectedValueOnce(new APIError('CONFLICT', 'The Terms come from a file.', 409));
    expect(await save([MINE], '')).toEqual({ failed: 'The Terms come from a file.' });
    send.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    // It may have been made, which nothing tells here, and the editor may look again.
    expect(await save([MINE], '')).toEqual({ failed: ANSWER_LOST, look: expect.any(Function) });
  });
});
