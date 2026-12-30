import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';

vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn() }));

import { listAdminAuditLog } from '@/lib/api/admin';

import { auditCsv, auditJson, collectAuditRows, EXPORT_LIMIT, exportFilename } from './exportRows';
import { recordNames } from './recordNames';

const list = vi.mocked(listAdminAuditLog);

function entry(id: number, over: Partial<AdminAuditLogEntry> = {}): AdminAuditLogEntry {
  return {
    id,
    action: 'agent.runner_host.drain',
    category: 'servers',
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
    target_id: 'rtx6000b',
    target_label: null,
    details: { host: 'rtx6000b' },
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: '2026-12-01T12:00:00Z',
    ...over,
  };
}

function page(entries: AdminAuditLogEntry[], next: number | null) {
  return { entries, next_before: next, write_failures: { count: 0, latest_at: null } };
}

beforeEach(() => {
  list.mockReset();
});

describe('reading what to export', () => {
  it('reads page after page with the same filters until the last', async () => {
    list.mockResolvedValueOnce(page([entry(3), entry(2)], 2));
    list.mockResolvedValueOnce(page([entry(1)], null));
    const progress = vi.fn();
    const signal = new AbortController().signal;

    const collected = await collectAuditRows({ q: 'rtx', actors: 'all' }, signal, progress);

    expect(collected.entries.map((item) => item.id)).toEqual([3, 2, 1]);
    expect(collected.truncated).toBe(false);
    expect(list.mock.calls).toEqual([
      [{ q: 'rtx', actors: 'all', before: null, limit: 100 }, signal],
      [{ q: 'rtx', actors: 'all', before: 2, limit: 100 }, signal],
    ]);
    expect(progress).toHaveBeenCalledWith(2);
  });

  it('stops at the limit and says more rows match', async () => {
    let id = 100_000;
    list.mockImplementation(async () => {
      const rows = Array.from({ length: 100 }, () => entry((id -= 1)));
      return page(rows, id);
    });

    const collected = await collectAuditRows({}, new AbortController().signal);

    expect(collected.entries).toHaveLength(EXPORT_LIMIT);
    expect(collected.truncated).toBe(true);
    expect(list).toHaveBeenCalledTimes(EXPORT_LIMIT / 100);
  });

  it('is not cut short when the last page ends at the limit', async () => {
    let id = 100_000;
    let pages = 0;
    list.mockImplementation(async () => {
      pages += 1;
      const rows = Array.from({ length: 100 }, () => entry((id -= 1)));
      return page(rows, pages === EXPORT_LIMIT / 100 ? null : id);
    });

    const collected = await collectAuditRows({}, new AbortController().signal);

    expect(collected).toMatchObject({ truncated: false });
    expect(collected.entries).toHaveLength(EXPORT_LIMIT);
  });
});

describe('the files', () => {
  it('writes CSV with the sentence beside each row, quoted where it must be', () => {
    const text = auditCsv(
      [
        entry(2, { reason: 'lab member, "core"', details: { host: 'rtx6000b', n: 1 } }),
        entry(1, { actor_label: '@admin', subject_label: '-1+1', target_id: '=cmd' }),
      ],
      [],
      recordNames(new Map(), []),
    );

    expect(text.startsWith('\uFEFF')).toBe(true);
    const [header, first, second] = text.slice(1).split('\r\n');
    expect(header.split(',').slice(0, 5)).toEqual([
      'id',
      'created_at',
      'action',
      'description',
      'category',
    ]);
    expect(header.split(',')).toContain('progress_at');
    expect(first).toContain(',Paused new work on rtx6000b,');
    expect(first).toContain('"lab member, ""core"""');
    expect(first).toContain('"{""host"":""rtx6000b"",""n"":1}"');
    expect(second).toContain(",'@admin,");
    expect(second).toContain(",'-1+1,");
    expect(second).toContain(",'=cmd,");
    expect(text.endsWith('\r\n')).toBe(true);
  });

  it('writes JSON with what was asked for and whether the limit cut it short', () => {
    const body = JSON.parse(
      auditJson(
        { entries: [entry(1)], truncated: false },
        { q: 'rtx', actor: null, actors: 'people' },
        [],
        recordNames(new Map([['rtx6000b', { name: 'hazel', allocationId: 'a-1' }]]), []),
        new Date('2026-12-21T15:30:00Z'),
      ),
    );

    expect(body).toMatchObject({
      exported_at: '2026-12-21T15:30:00.000Z',
      filters: { q: 'rtx', actors: 'people' },
      limit: EXPORT_LIMIT,
      truncated: false,
      count: 1,
    });
    expect(body.entries[0]).toMatchObject({
      id: 1,
      // As the page names it; its id is in the details.
      description: 'Paused new work on hazel',
      details: { host: 'rtx6000b' },
    });
  });

  it('names the file by when it was made, in UTC', () => {
    expect(exportFilename('csv', new Date('2026-12-21T15:30:59Z'))).toBe(
      'audit-log-2026-12-21T1530Z.csv',
    );
    expect(exportFilename('json', new Date('2026-12-21T15:30:59Z'))).toBe(
      'audit-log-2026-12-21T1530Z.json',
    );
  });
});
