// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { listAllAgentThreadEvents, type AgentThreadEventApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import type { AgentJob } from '../types';
import { ThreadActions } from './ThreadActions';

// The task menu's Download log: named for what it does, with the download
// icon, and a notice once the file goes to the browser, since the menu closes
// and nothing else on the page changes.

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAllAgentThreadEvents: vi.fn(),
}));

const EVENT: AgentThreadEventApi = {
  id: 1,
  job_id: 'ajob_1',
  turn_no: 1,
  attempt_id: 1,
  seq: 1,
  event_type: 'message',
  payload: { text: 'hello' },
  created_at: null,
};

const JOB = { id: 'ajob_1', threadId: 'athr_1', title: 'A task', pinnedAt: null } as AgentJob;

function renderMenu() {
  render(
    <LocaleProvider>
      <ThreadActions
        job={JOB}
        forkBlocked={null}
        forking={false}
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
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('says it downloads, shows the download icon, and says when the download started', async () => {
    let finish!: (events: AgentThreadEventApi[]) => void;
    vi.mocked(listAllAgentThreadEvents).mockReturnValueOnce(
      new Promise((resolve) => (finish = resolve)),
    );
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
    fireEvent.click(item);
    expect(screen.getByRole('menuitem', { name: 'Downloading…' })).toBeDisabled();
    expect(started).not.toHaveBeenCalled();

    await act(async () => finish([EVENT]));

    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    expect(saved).toEqual(['task-log-athr_1.ndjson']);
    expect(started).toHaveBeenCalledWith('Download started: task-log-athr_1.ndjson');
  });

  it('names the item and the notice in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(listAllAgentThreadEvents).mockResolvedValueOnce([EVENT]);
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    const started = vi.spyOn(toast, 'success').mockImplementation(() => '');
    renderMenu();

    fireEvent.click(await screen.findByRole('menuitem', { name: '下载日志' }));

    await waitFor(() => expect(started).toHaveBeenCalledWith('已开始下载：task-log-athr_1.ndjson'));
  });
});
