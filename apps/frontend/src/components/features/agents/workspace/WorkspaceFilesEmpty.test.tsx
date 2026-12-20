// @vitest-environment jsdom

import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentJobFiles, type AgentJobFileEntryApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import type { AgentJob } from '../types';
import { WorkspaceFiles } from './WorkspaceFiles';

vi.mock('@/lib/api/agents', () => ({ getAgentJobFiles: vi.fn(), getAgentJobImage: vi.fn() }));

/** A new conversation without a repository: its workspace starts empty. */
const SCRATCH: AgentJob = {
  id: 'ajob_scratch',
  threadId: 'ajob_scratch',
  turnNo: 1,
  title: 'Sketch a script',
  state: 'done',
  conversationState: 'idle',
  repo: TEMPORARY_WORKSPACE,
  baseSha: 'abcdef1',
  branch: 'main',
  runtime: 'claude-code',
  model: 'model',
  sandbox: '',
  attempts: [],
  events: [],
  diffFiles: [],
  gates: [],
};

/** The workspace answers each folder from `tree`, and nothing else. */
function serve(tree: Record<string, AgentJobFileEntryApi[]>) {
  vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => ({
    path,
    kind: 'directory',
    entries: tree[path] ?? [],
  }));
}

beforeEach(() => vi.mocked(getAgentJobFiles).mockReset());
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('an empty workspace', () => {
  it('says the workspace has no files yet and what to do, in place of the tree and preview', async () => {
    serve({ '': [] });
    render(<WorkspaceFiles job={SCRATCH} active />);
    const pane = screen.getByRole('region', { name: 'Workspace files' });

    expect(await within(pane).findByText('No files yet')).toBeVisible();
    expect(
      within(pane).getByText(
        'Files the agent writes in this workspace appear here. You can also add files from a terminal, then refresh.',
      ),
    ).toBeVisible();
    // Nothing to choose between, select or preview.
    expect(within(pane).queryByRole('tablist', { name: 'File list' })).not.toBeInTheDocument();
    expect(within(pane).queryByText('Select a file to preview it here.')).not.toBeInTheDocument();
    // The workspace tab is the one place that says Files; the header says what it shows.
    expect(within(pane).getByText('No file open')).toBeVisible();
    expect(within(pane).queryByText('Files')).not.toBeInTheDocument();
    expect(within(pane).queryByText('Empty')).not.toBeInTheDocument();
  });

  it('reads the workspace again from its Refresh button, and lists what is there now', async () => {
    serve({ '': [] });
    render(<WorkspaceFiles job={SCRATCH} active />);
    await screen.findByText('No files yet');
    const refresh = screen.getByRole('button', { name: 'Refresh files' });
    expect(getAgentJobFiles).toHaveBeenCalledTimes(1);

    serve({ '': [{ path: 'hello.py', name: 'hello.py', kind: 'file' }] });
    fireEvent.click(refresh);

    expect(await screen.findByRole('button', { name: 'hello.py' })).toBeVisible();
    expect(getAgentJobFiles).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('No files yet')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'All files' })).toHaveAttribute('aria-selected', 'true');
  });

  it('offers no file-tree toggle while there is no tree, and offers it again with the list', async () => {
    serve({ '': [] });
    render(<WorkspaceFiles job={SCRATCH} active />);
    await screen.findByText('No files yet');
    // It would say a tree is shown, and toggle nothing on screen.
    expect(screen.queryByRole('button', { name: 'Hide file tree' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show file tree' })).not.toBeInTheDocument();

    serve({ '': [{ path: 'hello.py', name: 'hello.py', kind: 'file' }] });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh files' }));

    expect(await screen.findByRole('button', { name: 'hello.py' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Hide file tree' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('keeps the file list when a change names a file, such as one the run deleted', async () => {
    serve({ '': [] });
    render(<WorkspaceFiles job={{ ...SCRATCH, diffFiles: ['old.txt'] }} active />);

    expect(await screen.findByText('This folder is empty.')).toBeVisible();
    expect(screen.queryByText('No files yet')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: /Changes/ }));
    expect(screen.getByRole('button', { name: 'old.txt' })).toBeVisible();
  });

  it('says an opened folder with nothing in it is empty', async () => {
    serve({ '': [{ path: 'build', name: 'build', kind: 'directory' }], build: [] });
    render(<WorkspaceFiles job={SCRATCH} active />);

    fireEvent.click(await screen.findByRole('button', { name: 'build' }));

    expect(await screen.findByText('This folder is empty.')).toBeVisible();
    expect(screen.queryByText('No files yet')).not.toBeInTheDocument();
  });
});

describe('in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('names the empty workspace, the open file and the full file list', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    serve({ '': [] });
    const view = render(
      <LocaleProvider>
        <WorkspaceFiles job={SCRATCH} active />
      </LocaleProvider>,
    );

    expect(await screen.findByText('还没有文件')).toBeVisible();
    expect(screen.getByText('未打开文件')).toBeVisible();
    expect(screen.getByRole('button', { name: '刷新文件' })).toBeEnabled();

    serve({ '': [{ path: 'a.txt', name: 'a.txt', kind: 'file' }] });
    view.rerender(
      <LocaleProvider>
        <WorkspaceFiles job={{ ...SCRATCH, state: 'running' }} active />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getByRole('tab', { name: '全部文件' })).toBeVisible());
  });
});
