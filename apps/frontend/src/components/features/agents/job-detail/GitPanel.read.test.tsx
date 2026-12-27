// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { loadWorkspaceGit } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';

// "No changes yet." is said only once a read of the workspace found none.

vi.mock('../workspace/workspaceGitCache', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../workspace/workspaceGitCache')>()),
  loadWorkspaceGit: vi.fn(),
}));

/** The host's answer when the workspace's Git output passes its bound. */
const TOO_LARGE = new APIError(
  'workspace_unavailable',
  'workspace command output is too large',
  413,
);

const EMPTY: AgentGitWorkspaceApi = {
  available: true,
  revision: 'r1',
  branch: 'main',
  changes: [],
  change_count: 0,
  patch: '',
  commits: [],
  left_out: [],
};

function job(repo = 'owner/repository') {
  return { id: 'job', threadId: 'job', repo, baseSha: 'abcdef1', branch: 'main' };
}

afterEach(() => {
  cleanup();
  vi.mocked(loadWorkspaceGit).mockReset();
  localStorage.clear();
});

describe('Git panel without a file to draw', () => {
  it('says changes too large to read are too large, and offers the Files tab, in place of the host’s words', async () => {
    vi.mocked(loadWorkspaceGit).mockRejectedValue(TOO_LARGE);
    const onShowFiles = vi.fn();
    render(<GitPanel job={job()} active onShowFiles={onShowFiles} />);

    expect(
      await screen.findByText('These changes are too large to preview here.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Open Files and choose Changes to see which files changed.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/workspace command output/i)).not.toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();
    expect(screen.queryByText('Unavailable')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Open Files' }));
    expect(onShowFiles).toHaveBeenCalledTimes(1);
  });

  it('offers the download too when the workspace has no repository', async () => {
    vi.mocked(loadWorkspaceGit).mockRejectedValue(TOO_LARGE);
    render(<GitPanel job={job(TEMPORARY_WORKSPACE)} active onShowFiles={vi.fn()} />);

    expect(
      await screen.findByText(
        'Download the workspace, or open Files and choose Changes to see which files changed.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();
  });

  it('keeps another failure’s words, and says nothing about changes under them', async () => {
    vi.mocked(loadWorkspaceGit).mockRejectedValue(
      new APIError('workspace_unavailable', 'The sandbox manager is not reachable.', 503),
    );
    render(<GitPanel job={job()} active />);

    expect(await screen.findByText('The sandbox manager is not reachable.')).toBeInTheDocument();
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();
    expect(screen.queryByText('These changes are too large to preview here.')).toBeNull();
  });

  it('says it is loading while the first read is on its way', async () => {
    vi.mocked(loadWorkspaceGit).mockReturnValue(new Promise(() => {}));
    render(<GitPanel job={job()} active />);

    expect(screen.getByRole('status')).toHaveTextContent('Loading changes…');
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();
    expect(screen.queryByText('Unavailable')).not.toBeInTheDocument();
  });

  it('says it is loading while the workspace status is still being read', () => {
    render(<GitPanel job={{ ...job(), workspaceGitMetadataPending: true }} active />);

    expect(screen.getByRole('status')).toHaveTextContent('Loading changes…');
    expect(loadWorkspaceGit).not.toHaveBeenCalled();
  });

  it('says the workspace is not ready when no host has it, rather than that nothing changed', () => {
    render(<GitPanel job={{ ...job(), workspaceGitAvailable: false }} active />);

    expect(screen.getByText('Workspace not ready')).toBeInTheDocument();
    expect(screen.getByText('Changes show here once the workspace is ready.')).toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();
  });

  it('says there are no changes once a read of the workspace found none', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue(EMPTY);
    render(<GitPanel job={job()} active />);

    expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByText('Unavailable')).not.toBeInTheDocument();
  });

  it('names the changes it cannot show, and does not say there are none', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue({
      ...EMPTY,
      left_out: [
        { path: 'app/', reason: 'no_commit' },
        ...Array.from({ length: 21 }, (_, index) => ({
          path: `key-${index}.pem`,
          reason: 'unreadable' as const,
        })),
      ],
    });
    render(<GitPanel job={job()} active />);

    const list = await screen.findByRole('region', { name: 'Not shown' });
    expect(within(list).getByText('app/')).toBeInTheDocument();
    expect(within(list).getByText('A Git repository without a commit')).toBeInTheDocument();
    expect(within(list).getAllByText('Its permissions do not allow reading it')).toHaveLength(19);
    expect(within(list).getByText('And 2 more')).toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'review' }));
    expect(screen.getByText('22 changed files')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'commits' }));
    expect(screen.queryByRole('region', { name: 'Not shown' })).not.toBeInTheDocument();
  });

  it('names the repositories of a project it could not read, in the list and in the count', async () => {
    const unread = (['web', 'docs'] as const).map((mount) => ({
      path: `${mount}/`,
      reason: mount === 'web' ? ('no_repository' as const) : ('too_slow' as const),
      repo: `org/${mount}`,
      mount_path: mount,
    }));
    vi.mocked(loadWorkspaceGit).mockResolvedValue({
      ...EMPTY,
      left_out: unread,
      repositories: ['api', 'web', 'docs'].map((mount) => ({
        repo: `org/${mount}`,
        mount_path: mount,
        base_sha: null,
        revision: 'a'.repeat(64),
        branch: '',
        changes: [],
        change_count: mount === 'api' ? 0 : 1,
        patch: '',
        left_out: unread.filter((item) => item.mount_path === mount),
        commits: [],
      })),
    });
    render(<GitPanel job={job()} active />);

    const list = await screen.findByRole('region', { name: 'Not shown' });
    expect(within(list).getByText('web/')).toBeInTheDocument();
    expect(within(list).getByText('docs/')).toBeInTheDocument();
    expect(within(list).getByText('Reading the repositories took too long')).toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();

    const filter = screen.getByRole('group', { name: 'Filter by repository' });
    fireEvent.click(within(filter).getByRole('button', { name: /^web/ }));
    expect(within(filter).getByRole('button', { name: /^web/ })).toHaveTextContent('(1)');
    expect(within(list).queryByText('docs/')).not.toBeInTheDocument();
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument();

    fireEvent.click(within(filter).getByRole('button', { name: /^api/ }));
    expect(screen.getByText('No changes yet.')).toBeInTheDocument();
  });

  it('reads again on Refresh and shows the files once the read fits', async () => {
    vi.mocked(loadWorkspaceGit).mockRejectedValueOnce(TOO_LARGE).mockResolvedValueOnce(EMPTY);
    render(<GitPanel job={job()} active />);
    await screen.findByText('These changes are too large to preview here.');

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
    expect(screen.queryByText('These changes are too large to preview here.')).toBeNull();
  });
});

describe('the number of changed files under Review', () => {
  const PATCH = 'diff --git a/a.ts b/a.ts\ndiff --git a/b.ts b/b.ts';
  const review = () => fireEvent.click(screen.getByRole('tab', { name: 'review' }));

  it('is the page’s count until the files are here, then theirs', async () => {
    const read = deferred<AgentGitWorkspaceApi>();
    vi.mocked(loadWorkspaceGit).mockReturnValue(read.promise);
    render(<GitPanel job={job()} changeCount={3} active />);
    review();
    expect(screen.getByText('3 changed files')).toBeInTheDocument();

    await act(async () => read.resolve({ ...EMPTY, patch: PATCH }));
    expect(screen.getByText('2 changed files')).toBeInTheDocument();
  });

  it('is the page’s count of changes too large to read', async () => {
    vi.mocked(loadWorkspaceGit).mockRejectedValue(TOO_LARGE);
    render(<GitPanel job={job()} changeCount={2464} active />);
    review();
    await screen.findByText('These changes are too large to preview here.');
    expect(screen.getByText('2,464 changed files')).toBeInTheDocument();
  });

  it('is not zero while no read has counted them', async () => {
    const read = deferred<AgentGitWorkspaceApi>();
    vi.mocked(loadWorkspaceGit).mockReturnValue(read.promise);
    render(<GitPanel job={job()} active />);
    review();
    expect(screen.getByText('Counting changed files…')).toBeInTheDocument();

    await act(async () => read.reject(new APIError('workspace_unavailable', 'Gone.', 503)));
    expect(screen.getByText('Changed files could not be counted')).toBeInTheDocument();
    expect(screen.queryByText('0 changed files')).not.toBeInTheDocument();
  });

  it('says that a workspace that is not ready has not been counted', () => {
    const unready = { ...job(), workspaceGitAvailable: false };
    render(<GitPanel job={unready} changeCount="jobPage.changesNotCounted" active />);
    review();
    expect(screen.getByText('Changed files have not been counted yet')).toBeInTheDocument();
    expect(screen.getByText('Workspace not ready')).toBeInTheDocument();
  });
});

describe('Git panel for changes the status read found too large', () => {
  const large = (revision: string) => ({
    ...job(),
    workspaceGitRevision: revision,
    workspaceGitTooLarge: true,
  });

  it('says so in its first render, without asking for them', () => {
    render(<GitPanel job={large('r1')} active />);

    expect(screen.getByText('These changes are too large to preview here.')).toBeInTheDocument();
    expect(screen.queryByText('Loading changes…')).not.toBeInTheDocument();
    expect(loadWorkspaceGit).not.toHaveBeenCalled();
  });

  it('asks for them on Refresh', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue(EMPTY);
    render(<GitPanel job={large('r1')} active />);

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
    expect(loadWorkspaceGit).toHaveBeenCalledTimes(1);
    expect(loadWorkspaceGit).toHaveBeenCalledWith(expect.anything(), { refresh: true });
  });

  it('reads them once the workspace has changed and they fit', async () => {
    vi.mocked(loadWorkspaceGit).mockResolvedValue(EMPTY);
    const { rerender } = render(<GitPanel job={large('r1')} active />);

    rerender(<GitPanel job={{ ...job(), workspaceGitRevision: 'r2' }} active />);

    expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
    expect(screen.queryByText('These changes are too large to preview here.')).toBeNull();
  });
});

describe('Git panel without a file to draw, in Chinese', () => {
  // Loaded first: these tests read Chinese synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('says what to do with changes too large to read', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(loadWorkspaceGit).mockRejectedValue(TOO_LARGE);
    render(
      <LocaleProvider>
        <GitPanel job={job(TEMPORARY_WORKSPACE)} active onShowFiles={vi.fn()} />
      </LocaleProvider>,
    );

    expect(await screen.findByText('改动太大，无法在这里预览。')).toBeInTheDocument();
    expect(
      screen.getByText('可以下载工作区，或打开“文件”并选择“更改”，查看哪些文件有改动。'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '打开文件' })).toBeInTheDocument();
  });

  it('says the workspace is not ready', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <GitPanel job={{ ...job(), workspaceGitAvailable: false }} active />
      </LocaleProvider>,
    );

    expect(screen.getByText('工作区未就绪')).toBeInTheDocument();
    expect(screen.getByText('工作区就绪后，改动会显示在这里。')).toBeInTheDocument();
  });
});
