// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { adminSandbox } from '@/test/adminSandboxes';
import { inTimeZone } from '@/test/timeZone';

import { SandboxState } from './SandboxState';

inTimeZone('America/New_York');
afterEach(cleanup);

const shown = (fields: Partial<AdminSandbox>, removed = false) =>
  render(<SandboxState sandbox={adminSandbox('one', fields)} removed={removed} />).container;

describe('the state of a sandbox', () => {
  it.each<[Partial<AdminSandbox>, string]>([
    [{ active_attempt_count: 1 }, 'Running a turn'],
    [{ active_attempt_count: 2 }, 'Running 2 turns'],
    [{ active_operation_count: 1 }, 'In use'],
    [{}, 'Idle'],
    [{ state: 'cold' }, 'Checkpoint only'],
    [{ state: 'lost' }, 'Lost'],
    // A finished deletion stands in the place of the lost state it leaves.
    [{ state: 'lost', deletion_state: 'deleted', deletion_discard: true }, 'Deleted'],
  ])('%j is %s', (fields, label) => {
    expect(shown(fields)).toHaveTextContent(new RegExp(`^${label}$`));
  });

  it.each<[Partial<AdminSandbox>, string]>([
    [{ deletion_state: 'pending', deletion_discard: true }, 'Deletion pending'],
    [{ deletion_state: 'archived' }, 'Deletion pending'],
    [{ deletion_state: 'failed' }, 'Deletion failed'],
    [
      { deletion_state: 'archived', deletion_retry_exhausted_at: '2026-11-11T10:00:00Z' },
      'Deletion failed',
    ],
  ])('keeps its word with a deletion %j, and adds “%s”', (fields, note) => {
    shown({ state: 'stopped', ...fields });
    expect(screen.getByText('Stopped')).toBeInTheDocument();
    expect(screen.getByText(note)).toBeInTheDocument();
  });

  it('names the newest incident of the day, with when it was', () => {
    shown({
      last_incident: 'out_of_memory.repeated',
      last_incident_at: '2026-11-05T10:00:00Z',
    });
    expect(screen.getByText('Incident: out of memory repeated')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Nov 5, 2026, 5:00:00\sAM EST\nNov 5, 2026, 10:00:00\sAM UTC$/),
    );
  });

  it('says that a sandbox was removed only where others stand beside it', () => {
    const removed = { state: 'stopped', archived_at: '2026-11-05T10:00:00Z' } as const;
    expect(shown(removed, true)).toHaveTextContent('Removed from the list');
    cleanup();
    expect(shown(removed)).not.toHaveTextContent('Removed');
  });
});
