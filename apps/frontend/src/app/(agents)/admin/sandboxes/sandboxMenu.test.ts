import { describe, expect, it, vi } from 'vitest';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { adminSandbox } from '@/test/adminSandboxes';

import { sandboxMenu } from './sandboxMenu';

const at = '2026-10-10T10:00:00Z';
const labels = (fields: Partial<AdminSandbox>) =>
  sandboxMenu(adminSandbox('one', fields), vi.fn()).map(({ label }) => label);

describe('what a sandbox’s menu offers', () => {
  it.each<[string, Partial<AdminSandbox>, string[]]>([
    [
      'an idle one',
      {},
      ['Stop', 'Remove from the list', 'Archive and delete', 'Delete without archive'],
    ],
    [
      'one that runs a turn',
      { active_attempt_count: 1 },
      ['Remove from the list', 'Archive and delete', 'Delete without archive'],
    ],
    [
      'a lost one whose checkpoint can be restored',
      { state: 'lost', container_id: null, restorable: true },
      [
        'Restore a checkpoint',
        'Remove from the list',
        'Archive and delete',
        'Delete without archive',
      ],
    ],
    [
      'one whose deletion ran out of retries before its archive was verified',
      { state: 'stopped', deletion_state: 'pending', deletion_retry_exhausted_at: at },
      ['Remove from the list', 'Resume deletion', 'Delete without archive'],
    ],
    [
      'one whose deletion ran out of retries with its archive verified',
      { state: 'stopped', deletion_state: 'archived', deletion_retry_exhausted_at: at },
      ['Remove from the list', 'Resume deletion'],
    ],
    ['a deleted one', { state: 'lost', deletion_state: 'deleted' }, ['Remove from the list']],
    [
      'a deleted one that was removed',
      { state: 'lost', deletion_state: 'deleted', archived_at: at },
      ['Put back on the list'],
    ],
  ])('%s', (_, fields, offered) => expect(labels(fields)).toEqual(offered));

  it('asks about the sandbox it is of, and calls a resumed deletion that', () => {
    const onAsk = vi.fn();
    const stopped = adminSandbox('one', {
      state: 'stopped',
      deletion_state: 'pending',
      deletion_retry_exhausted_at: at,
    });
    const item = sandboxMenu(stopped, onAsk).find(({ label }) => label === 'Resume deletion')!;
    (item.onSelect as () => void)();
    expect(onAsk).toHaveBeenCalledWith({
      kind: 'delete',
      targets: [{ id: 'one', title: 'Task one' }],
      resume: true,
    });
  });
});
