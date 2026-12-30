// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { readAttemptRecords, readTrajectory } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { expectWaiting, press } from '@/test/heldRequest';
import { attemptLog } from '@/test/trajectories';
import type { AgentJob } from '../types';
import { ThreadActions } from './ThreadActions';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  readTrajectory: vi.fn(),
  readAttemptRecords: vi.fn(async () => ({ records: [], whole: true })),
}));

const JOB = { id: 'ajob_1', threadId: 'athr_1', title: 'A task', pinnedAt: null } as AgentJob;

function renderMenu() {
  render(
    <LocaleProvider>
      <ThreadActions
        job={JOB}
        forkBlocked={null}
        making={null}
        onFork={vi.fn()}
        onRename={vi.fn()}
      />
    </LocaleProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: /^(Task actions|任务操作)$/ }));
}

// jsdom has no object URLs; saving a file needs one.
const objectUrls = { createObjectURL: URL.createObjectURL, revokeObjectURL: URL.revokeObjectURL };

beforeEach(() => {
  Object.assign(URL, { createObjectURL: () => 'blob:log', revokeObjectURL: () => undefined });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  Object.assign(URL, objectUrls);
});

describe('Download log in the task menu', () => {
  it('says it downloads, shows the download icon, and says when the download started', async () => {
    let finish!: (attempts: AttemptLog[]) => void;
    vi.mocked(readTrajectory).mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push(this.download);
    });
    const started = vi.spyOn(toast, 'success').mockImplementation(() => '');
    renderMenu();

    const item = screen.getByRole('menuitem', { name: 'Download log' });
    expect(item.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    press(item);
    expectWaiting(screen.getByRole('menuitem', { name: 'Downloading…' }), readTrajectory);
    expect(started).not.toHaveBeenCalled();

    await act(async () => finish([attemptLog()]));

    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    expect(readAttemptRecords).toHaveBeenCalledWith('ajob_1', 1, expect.anything());
    expect(saved).toEqual(['task-log-athr_1.ndjson']);
    expect(started).toHaveBeenCalledWith('Download started: task-log-athr_1.ndjson');
  });
});
