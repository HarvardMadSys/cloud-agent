// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { downloadAgentWorkspace, getAgentJobFiles } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { APIError } from '@/lib/utils/errors';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';

// A conversation without a repository has nothing on GitHub: its Changes
// panel leads with the changed files as files, says where they are, and keeps
// the diff one view away.

vi.mock('../workspace/workspaceGitCache', () => ({ loadWorkspaceGit: vi.fn() }));
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentJobFiles: vi.fn(),
  downloadAgentWorkspace: vi.fn(),
}));

const PATCH = [
  'diff --git a/notes.md b/notes.md',
  'index 3b18e51..4c5d6e7 100644',
  '--- a/notes.md',
  '+++ b/notes.md',
  '@@ -1 +1,3 @@',
  ' # Notes',
  '+',
  '+A new paragraph.',
  'diff --git a/gone.txt b/gone.txt',
  'deleted file mode 100644',
  'index 1111111..0000000',
  '--- a/gone.txt',
  '+++ /dev/null',
  '@@ -1 +0,0 @@',
  '-old text',
].join('\n');

const SECOND = [
  'diff --git a/later.md b/later.md',
  'new file mode 100644',
  'index 0000000..3b18e51',
  '--- /dev/null',
  '+++ b/later.md',
  '@@ -0,0 +1 @@',
  '+# Later',
].join('\n');

const LIVE = {
  available: true,
  revision: 'r1',
  branch: 'main',
  changes: [],
  patch: PATCH,
  commits: [],
};

function job(repo: string) {
  return {
    id: 'job',
    threadId: 'job',
    repo,
    baseSha: 'abcdef1',
    branch: 'main',
  };
}

beforeEach(() => {
  vi.mocked(loadWorkspaceGit).mockResolvedValue(LIVE);
  vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => ({
    source: 'workspace',
    path,
    kind: 'file',
    content: '# Notes\n\nA new paragraph.\n',
    size: 27,
    binary: false,
    truncated: false,
    status: 'modified',
  }));
});

afterEach(() => {
  cleanup();
  vi.mocked(loadWorkspaceGit).mockReset();
  vi.mocked(getAgentJobFiles).mockReset();
  vi.mocked(downloadAgentWorkspace).mockReset();
});

function views() {
  return within(screen.getByRole('tablist', { name: 'Git views' }))
    .getAllByRole('tab')
    .map((tab) => [tab.textContent, tab.getAttribute('aria-selected')]);
}

describe('the Changes panel of a conversation without a repository', () => {
  it('leads with a preview of the changed file and says the files are not on GitHub', async () => {
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);

    const preview = await screen.findByRole('region', { name: 'Preview of notes.md' });
    expect(await within(preview).findByRole('heading', { name: 'Notes' })).toBeInTheDocument();
    expect(within(preview).getByText('A new paragraph.')).toBeInTheDocument();
    expect(getAgentJobFiles).toHaveBeenCalledWith('job', 'notes.md');
    // No pull request can come from it, so there is nothing to review.
    expect(views()).toEqual([
      ['preview', 'true'],
      ['diff', 'false'],
      ['commits', 'false'],
    ]);
    const git = screen.getByLabelText('Git workspace');
    expect(git).toHaveTextContent('Scratch');
    expect(git).toHaveTextContent(
      'Files stay in this task’s workspace and are not saved to GitHub.',
    );
    // Its Git leaves out generated folders, which the reader would otherwise look for.
    expect(git).toHaveTextContent(
      'Caches and installed packages, such as __pycache__, .venv and node_modules, are not listed.',
    );
    // The branch of a repository nobody pushes is not the reader's concern.
    expect(within(git).queryByText('main')).not.toBeInTheDocument();
    expect(within(git).getByRole('button', { name: 'Download workspace' })).toBeEnabled();
    expect(screen.queryByRole('region', { name: 'Diff for notes.md' })).not.toBeInTheDocument();
  });

  it('keeps the diff one view away', async () => {
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
    await screen.findByRole('region', { name: 'Preview of notes.md' });

    fireEvent.click(screen.getByRole('tab', { name: 'diff' }));

    const diff = screen.getByRole('region', { name: 'Diff for notes.md' });
    expect(diff).toHaveTextContent('+A new paragraph.');
    expect(screen.queryByRole('region', { name: 'Preview of notes.md' })).not.toBeInTheDocument();
  });

  it('says a deleted file was deleted, without reading the workspace for it', async () => {
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
    await screen.findByRole('region', { name: 'Preview of notes.md' });

    // Below the first file's preview, in the same scroll.
    const preview = screen.getByRole('region', { name: 'Preview of gone.txt' });
    expect(preview).toHaveTextContent('This file was deleted by the run.');
    expect(getAgentJobFiles).not.toHaveBeenCalledWith('job', 'gone.txt');
  });

  it('reads the file again on Refresh, and offers a retry when the read fails', async () => {
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
    const preview = await screen.findByRole('region', { name: 'Preview of notes.md' });
    await within(preview).findByText('A new paragraph.');
    expect(getAgentJobFiles).toHaveBeenCalledTimes(1);

    vi.mocked(getAgentJobFiles).mockRejectedValueOnce(
      new APIError('WORKSPACE_UNAVAILABLE', 'The workspace is not running.', 409),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await within(preview).findByRole('alert')).toHaveTextContent(
      'The workspace is not running.',
    );
    fireEvent.click(within(preview).getByRole('button', { name: 'Retry loading file' }));
    expect(await within(preview).findByText('A new paragraph.')).toBeInTheDocument();
    expect(getAgentJobFiles).toHaveBeenCalledTimes(3);
  });

  it('offers the diff when the workspace can no longer be read', async () => {
    vi.mocked(getAgentJobFiles).mockRejectedValue(
      new APIError('WORKSPACE_UNAVAILABLE', 'This chat has no retained workspace.', 409),
    );
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
    const preview = await screen.findByRole('region', { name: 'Preview of notes.md' });
    expect(await within(preview).findByRole('alert')).toHaveTextContent('no retained workspace');

    fireEvent.click(within(preview).getByRole('button', { name: 'Show the diff' }));

    expect(screen.getByRole('region', { name: 'Diff for notes.md' })).toHaveTextContent(
      '+A new paragraph.',
    );
    expect(screen.getByRole('tab', { name: 'diff' })).toHaveAttribute('aria-selected', 'true');
    // The diff shown is that file's, whichever of the stacked files it is.
    await waitFor(() => expect(screen.getByRole('heading', { name: 'notes.md' })).toHaveFocus());
  });

  it('reads a file for its preview only once its place comes near the visible part of the panel', async () => {
    const observed: [Element, IntersectionObserverCallback][] = [];
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(private readonly callback: IntersectionObserverCallback) {}
        observe(target: Element) {
          observed.push([target, this.callback]);
        }
        disconnect() {}
      },
    );
    vi.mocked(loadWorkspaceGit).mockResolvedValue({ ...LIVE, patch: `${PATCH}\n${SECOND}` });
    try {
      render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
      expect(await screen.findByRole('heading', { name: 'later.md' })).toBeInTheDocument();
      expect(getAgentJobFiles).not.toHaveBeenCalled();

      const [target, near] = observed.find(([node]) =>
        node.contains(screen.getByRole('heading', { name: 'later.md' })),
      )!;
      act(() =>
        near(
          [{ isIntersecting: true, target } as unknown as IntersectionObserverEntry],
          {} as IntersectionObserver,
        ),
      );

      expect(
        await screen.findByRole('region', { name: 'Preview of later.md' }),
      ).toBeInTheDocument();
      expect(getAgentJobFiles).toHaveBeenCalledTimes(1);
      expect(getAgentJobFiles).toHaveBeenCalledWith('job', 'later.md');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('reads nothing while the panel is not shown', async () => {
    const view = render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active={false} />);
    expect(loadWorkspaceGit).not.toHaveBeenCalled();
    expect(getAgentJobFiles).not.toHaveBeenCalled();

    view.rerender(<GitPanel job={job(TEMPORARY_WORKSPACE)} active />);
    await screen.findByRole('region', { name: 'Preview of notes.md' });
    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledTimes(1));
  });
});

describe('the Changes panel of a conversation with a repository', () => {
  it('keeps the diff first, with the branch and the pull request review', async () => {
    render(<GitPanel job={job('owner/repository')} active />);

    expect(await screen.findByRole('region', { name: 'Diff for notes.md' })).toBeInTheDocument();
    expect(views()).toEqual([
      ['diff', 'true'],
      ['review', 'false'],
      ['commits', 'false'],
    ]);
    const git = screen.getByLabelText('Git workspace');
    expect(within(git).getByText('owner/repository')).toBeInTheDocument();
    expect(within(git).getByText('main')).toBeInTheDocument();
    expect(within(git).queryByRole('button', { name: 'Download workspace' })).toBeNull();
    expect(git).not.toHaveTextContent('not saved to GitHub');
    expect(git).not.toHaveTextContent('are not listed');
    expect(getAgentJobFiles).not.toHaveBeenCalled();
  });
});

describe('in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  it('names the preview view and says where the files are', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <GitPanel job={job(TEMPORARY_WORKSPACE)} active />
      </LocaleProvider>,
    );

    const tabs = await screen.findByRole('tablist', { name: 'Git 视图' });
    expect(
      within(tabs)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual(['预览', '差异', '提交']);
    expect(await screen.findByRole('region', { name: 'notes.md 的预览' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '下载工作区' })).toBeInTheDocument();
    expect(
      screen.getByText(/不会列出 __pycache__、\.venv、node_modules 等缓存和已安装的依赖。/),
    ).toBeInTheDocument();
  });
});
