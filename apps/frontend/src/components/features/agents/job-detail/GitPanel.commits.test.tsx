// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE, TEMPORARY_WORKSPACE_COMMIT } from '@/lib/temporaryWorkspace';
import { inTimeZone } from '@/test/timeZone';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';

vi.mock('../workspace/workspaceGitCache', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../workspace/workspaceGitCache')>()),
  loadWorkspaceGit: vi.fn(),
}));

type Commit = AgentGitWorkspaceApi['commits'][number];

/** The first commit of a Scratch task, as the host reads it. */
const BASE: Commit = {
  sha: TEMPORARY_WORKSPACE_COMMIT,
  short_sha: TEMPORARY_WORKSPACE_COMMIT.slice(0, 7),
  subject: 'Start temporary workspace',
  author: 'Cloud Agent',
  authored_at: '2026-10-14T00:00:00+00:00',
};
const OWN: Commit = {
  sha: 'c'.repeat(40),
  short_sha: 'ccccccc',
  subject: 'Add the notes',
  author: 'Ada',
  authored_at: '2026-12-22T14:05:09-05:00',
};

inTimeZone('America/New_York');
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => {
  cleanup();
  vi.mocked(loadWorkspaceGit).mockReset();
  localStorage.clear();
});

async function openCommits(...commits: Commit[]) {
  vi.mocked(loadWorkspaceGit).mockResolvedValue({
    available: true,
    revision: 'r1',
    branch: 'main',
    changes: [],
    change_count: 0,
    patch: '',
    commits,
    left_out: [],
  });
  render(
    <LocaleProvider>
      <GitPanel
        job={{
          id: 'job',
          threadId: 'job',
          repo: TEMPORARY_WORKSPACE,
          baseSha: BASE.sha,
          branch: 'main',
        }}
        active
      />
    </LocaleProvider>,
  );
  fireEvent.click(screen.getAllByRole('tab').at(-1)!);
  return screen.findAllByRole('listitem');
}

/** With the narrow no-break space that Intl writes before AM and PM as a plain one. */
const text = (row: HTMLElement) => row.textContent!.replaceAll('\u202f', ' ');

it('dates a commit in the reader’s language and time zone, and gives its exact time on hover', async () => {
  const [row] = await openCommits(OWN);
  expect(text(row)).toContain('Ada · Dec 22, 2026, 2:05 PM');
  expect(row).not.toHaveTextContent('T14:05');
  const time = within(row).getByText(/Dec 22/);
  expect(time).toHaveAttribute('datetime', OWN.authored_at);
  expect(time.title).toContain('2:05:09');
  cleanup();

  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  const [chinese] = await openCommits(OWN);
  expect(chinese).toHaveTextContent('Ada · 2026年12月22日 14:05');
});

it('gives no date for the commit the platform starts a Scratch task from, and one for a copy of it', async () => {
  const copy = { ...BASE, sha: 'd'.repeat(40), short_sha: 'ddddddd' };
  const [platform, own] = await openCommits(BASE, copy);

  expect(platform).toHaveTextContent(`${BASE.short_sha}Start temporary workspaceCloud Agent`);
  expect(platform).not.toHaveTextContent(/2026|·/);
  expect(text(own)).toContain('Cloud Agent · Oct 13, 2026, 8:00 PM');
});

it('gives no date for a commit whose date Git could not write', async () => {
  const [row] = await openCommits({ ...OWN, authored_at: '' });
  expect(row).toHaveTextContent('Ada');
  expect(row).not.toHaveTextContent('·');
});
