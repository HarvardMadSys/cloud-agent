// @vitest-environment jsdom

import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  downloadAgentJobFile,
  getAgentJobFiles,
  getAgentJobImage,
  type AgentJobFileApi,
  type AgentJobFilesApi,
} from '@/lib/api/agents';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { toDiffFileDetails } from '../adapt/diff';
import type { AgentJob } from '../types';
import { WorkspaceFiles } from './WorkspaceFiles';
import { held, press } from '@/test/heldRequest';
import {
  workspaceDirectory,
  workspaceEntry,
  workspaceFile,
  workspaceSymlink,
} from '@/test/workspace';

vi.mock('@/lib/api/agents', () => ({
  FILE_DOWNLOAD_MAX_BYTES: 10 * 1024 * 1024,
  downloadAgentJobFile: vi.fn(),
  getAgentJobFiles: vi.fn(),
  getAgentJobImage: vi.fn(),
}));
vi.mock('./WorkspacePdf', () => ({
  WorkspacePdf: ({ name, read }: { name: string; read: () => Promise<Uint8Array> }) => (
    <button
      type="button"
      onClick={() => void read().then((bytes) => pdfBytes(new TextDecoder().decode(bytes)))}
    >
      {`Pages of ${name}`}
    </button>
  ),
}));
const pdfBytes = vi.fn<(text: string) => void>();

const JOB: AgentJob = {
  id: 'ajob_workspace',
  threadId: 'ajob_workspace',
  turnNo: 1,
  title: 'Generate artifacts',
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repo',
  baseSha: 'abcdef1',
  branch: 'agent/ajob_workspace',
  runtime: 'claude-code',
  model: 'model',
  attempts: [],
  events: [],
  diffFiles: [],
};

const binaryFile = (overrides: Partial<AgentJobFileApi> = {}): AgentJobFileApi =>
  workspaceFile({
    path: 'artifact.png',
    content: null,
    content_base64: 'iVBORw0KGgoAaW1hZ2U=',
    media_type: 'image/png',
    size: 14,
    binary: true,
    ...overrides,
  });

const createObjectURL = vi.fn<(blob: Blob) => string>();
const revokeObjectURL = vi.fn<(url: string) => void>();
const writeClipboard = vi.fn<(value: string) => Promise<void>>();

const textFile = (content: string, overrides: Partial<AgentJobFileApi> = {}): AgentJobFileApi =>
  workspaceFile({
    path: 'notes.txt',
    content,
    size: content.length,
    ...overrides,
  });

function openPath(path: string) {
  const input = screen.getByRole('textbox', { name: 'Repository-relative file or folder path' });
  fireEvent.change(input, { target: { value: path } });
  fireEvent.submit(input.closest('form')!);
  return input;
}

function respondWith(file: AgentJobFilesApi) {
  vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
    path ? { ...file, path } : workspaceDirectory(),
  );
}

beforeEach(() => {
  vi.mocked(getAgentJobFiles).mockReset();
  vi.mocked(downloadAgentJobFile).mockReset();
  createObjectURL
    .mockReset()
    .mockImplementation(() => `blob:workspace-${createObjectURL.mock.calls.length}`);
  revokeObjectURL.mockReset();
  writeClipboard.mockReset().mockResolvedValue(undefined);
  localStorage.clear();
  vi.stubGlobal('navigator', {
    clipboard: { writeText: writeClipboard },
    languages: ['en-US'],
    language: 'en-US',
  });
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = revokeObjectURL;
    },
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('workspace navigation and copying', () => {
  it('submits an exact repository path without escaping or rewriting its characters', async () => {
    respondWith(textFile('const answer = 42;'));
    render(<WorkspaceFiles job={JOB} active />);
    const path = 'src/a #%.ts';
    const input = openPath(path);

    await screen.findByRole('button', { name: 'Copy contents' });
    expect(input).toHaveValue(path);
    expect(vi.mocked(getAgentJobFiles).mock.calls.filter(([, value]) => value === path)).toEqual([
      [JOB.id, path],
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Copy path' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Path copied'));
    expect(writeClipboard).toHaveBeenCalledWith(path);
  });

  it('reveals a directly opened nested folder even when its tree was hidden', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
      workspaceDirectory({
        path,
        entries:
          path === ''
            ? [workspaceEntry({ path: 'src', kind: 'directory' })]
            : path === 'src'
              ? [workspaceEntry({ path: 'src/nested', kind: 'directory' })]
              : [workspaceEntry({ path: 'src/nested/notes.txt' })],
      }),
    );
    render(<WorkspaceFiles job={JOB} active />);
    fireEvent.click(screen.getByRole('button', { name: 'Hide file tree' }));
    openPath('src/nested');

    expect(await screen.findByRole('button', { name: 'src/nested/notes.txt' })).toBeVisible();
    expect(screen.getByText('src/nested')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Workspace root' }));
    expect(screen.getByRole('button', { name: 'src' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'src/nested' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it.each(['empty root', 'omitted root entry', 'omitted ancestor entry'] as const)(
    'shows directly opened folder contents despite an %s',
    async (listing) => {
      vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
        workspaceDirectory({
          path,
          entries:
            path === 'new/child'
              ? [workspaceEntry({ path: 'new/child/created.txt' })]
              : path === '' && listing === 'omitted ancestor entry'
                ? [workspaceEntry({ path: 'new', kind: 'directory' })]
                : listing === 'empty root'
                  ? []
                  : [workspaceEntry({ path: `${path ? `${path}/` : ''}other`, kind: 'directory' })],
        }),
      );
      render(<WorkspaceFiles job={JOB} active />);
      await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledWith(JOB.id, ''));
      openPath('new/child');

      expect(await screen.findByRole('button', { name: 'new/child/created.txt' })).toBeVisible();
      expect(screen.getByText('new/child')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Workspace root' })).toBeVisible();
    },
  );

  it.each(['directory', 'file', 'error'] as const)(
    'keeps the root tree after cancelling an unfinished path that returns a %s',
    async (outcome) => {
      const pending = held<AgentJobFilesApi>();
      vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
        if (path === 'next') return pending.promise;
        return workspaceDirectory({
          path,
          entries:
            path === ''
              ? [workspaceEntry({ path: 'first', kind: 'directory' })]
              : [workspaceEntry({ path: 'first/notes.txt' })],
        });
      });
      render(<WorkspaceFiles job={JOB} active />);
      openPath('first');
      await screen.findByRole('button', { name: 'first/notes.txt' });
      openPath('next');
      expect(screen.getByText('Loading file…')).toBeVisible();

      fireEvent.click(screen.getByRole('button', { name: 'Workspace root' }));

      expect(screen.getByRole('button', { name: 'first' })).toBeVisible();
      expect(screen.queryByText('Loading file…')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Copy path' })).not.toBeInTheDocument();
      await act(async () => {
        if (outcome === 'error') pending.reject(new Error('Cancelled read failed'));
        else if (outcome === 'file') pending.resolve(textFile('Cancelled file', { path: 'next' }));
        else
          pending.resolve(
            workspaceDirectory({
              path: 'next',
              entries: [workspaceEntry({ path: 'next/late.txt' })],
            }),
          );
      });

      expect(screen.getByRole('button', { name: 'first' })).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Workspace root' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'next/late.txt' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Copy path' })).not.toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      vi.mocked(getAgentJobFiles).mockClear();
      fireEvent.click(screen.getByRole('button', { name: 'Refresh files' }));
      await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledWith(JOB.id, ''));
      expect(getAgentJobFiles).not.toHaveBeenCalledWith(JOB.id, 'next');
    },
  );

  it('preserves a loaded file preview when returning from its folder to the root tree', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (path === 'src/notes.txt') return textFile('Keep this preview', { path });
      return workspaceDirectory({
        path,
        entries:
          path === ''
            ? [workspaceEntry({ path: 'src', kind: 'directory' })]
            : [workspaceEntry({ path: 'src/notes.txt' })],
      });
    });
    render(<WorkspaceFiles job={JOB} active />);
    openPath('src');
    fireEvent.click(await screen.findByRole('button', { name: 'src/notes.txt' }));
    await screen.findByRole('button', { name: 'Copy contents' });

    fireEvent.click(screen.getByRole('button', { name: 'Workspace root' }));

    expect(screen.getByRole('button', { name: 'src' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Copy contents' })).toBeVisible();
    expect(screen.getByText('Keep this preview')).toBeVisible();
  });

  it('keeps focused-folder navigation associated with the All files tab', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
      workspaceDirectory({
        path,
        entries: path
          ? [workspaceEntry({ path: 'src/notes.txt' })]
          : [workspaceEntry({ path: 'src', kind: 'directory' })],
      }),
    );
    render(<WorkspaceFiles job={{ ...JOB, diffFiles: ['changed.txt'] }} active />);
    openPath('src');
    await screen.findByRole('button', { name: 'src/notes.txt' });
    const files = screen.getByRole('tab', { name: 'All files' });
    expect(screen.getByRole('tabpanel')).toHaveAttribute('id', files.getAttribute('aria-controls'));

    fireEvent.click(screen.getByRole('tab', { name: /Changes/ }));

    expect(screen.getByRole('button', { name: 'changed.txt' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Workspace root' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'src/notes.txt' })).not.toBeInTheDocument();
    fireEvent.click(files);
    expect(screen.getByRole('button', { name: 'src/notes.txt' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Workspace root' }));
    expect(screen.getByRole('button', { name: 'src' })).toBeVisible();
  });

  it('focuses typed files and restores the focused folder in a narrow pane', async () => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(420);
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (path === 'src/notes.txt') return textFile('Narrow preview', { path });
      return workspaceDirectory({
        path,
        entries: path
          ? [workspaceEntry({ path: 'src/notes.txt' })]
          : [workspaceEntry({ path: 'src', kind: 'directory' })],
      });
    });
    render(<WorkspaceFiles job={JOB} active />);
    const input = screen.getByRole('textbox', { name: 'Repository-relative file or folder path' });
    input.focus();
    openPath('src');
    await screen.findByRole('button', { name: 'src/notes.txt' });
    expect(screen.getByRole('tab', { name: 'All files' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Workspace root' })).toBeVisible();

    openPath('src/notes.txt');

    await screen.findByRole('button', { name: 'Copy contents' });
    expect(screen.getByRole('region', { name: 'Preview of src/notes.txt' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Back to file list' }));
    expect(screen.getByRole('button', { name: 'src/notes.txt' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Workspace root' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Workspace root' }));
    expect(screen.getByRole('button', { name: 'src' })).toBeVisible();
  });

  it('writes a size just under a megabyte in megabytes', async () => {
    respondWith(textFile('x', { size: 1024 * 1024 - 1 }));
    render(<WorkspaceFiles job={JOB} active />);
    openPath('notes.txt');
    expect(await screen.findByText('1 MB')).toBeInTheDocument();
  });

  it('keeps a refused path editable and retries just that file', async () => {
    let fileReads = 0;
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (!path) return workspaceDirectory();
      if (++fileReads === 1) throw new Error('File not found');
      return textFile('Recovered', { path });
    });
    render(<WorkspaceFiles job={JOB} active />);
    const input = openPath('missing.txt');
    expect(await screen.findByRole('alert')).toHaveTextContent('File not found');
    expect(input).toHaveValue('missing.txt');
    vi.mocked(getAgentJobFiles).mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Retry loading file' }));

    await screen.findByRole('button', { name: 'Copy contents' });
    expect(getAgentJobFiles).toHaveBeenCalledExactlyOnceWith(JOB.id, 'missing.txt');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a changed file the run deleted was deleted, rather than failing to read it', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (!path) return workspaceDirectory();
      throw new APIError('NOT_FOUND', 'workspace path does not exist', 404);
    });
    const patch = [
      'diff --git a/kept.ts b/kept.ts',
      'index 1111111..2222222 100644',
      '--- a/kept.ts',
      '+++ b/kept.ts',
      '@@ -1 +1 @@',
      '-old',
      '+new',
      'diff --git a/old.ts b/old.ts',
      'deleted file mode 100644',
      'index 3333333..0000000',
      '--- a/old.ts',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-gone',
      '',
    ].join('\n');
    const job = {
      ...JOB,
      diffFiles: toDiffFileDetails(patch).map((file) => file.path),
      diffFileDetails: toDiffFileDetails(patch),
    };
    render(<WorkspaceFiles job={job} active />);
    fireEvent.click(screen.getByRole('tab', { name: /^Changes/ }));

    fireEvent.click(await screen.findByRole('button', { name: 'old.ts' }));
    expect(await screen.findByText('This file was deleted by the run.')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry loading file' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'kept.ts' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('workspace path does not exist');
    expect(screen.getByRole('button', { name: 'Retry loading file' })).toBeVisible();
  });

  it('does not call a file that became a symlink deleted', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (!path) return workspaceDirectory();
      throw new APIError('NOT_FOUND', 'workspace path does not exist', 404);
    });
    // A change of file type deletes the path and creates it again.
    const patch = [
      'diff --git a/config.yml b/config.yml',
      'deleted file mode 100644',
      'index a52e282..0000000',
      '--- a/config.yml',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-plain text',
      'diff --git a/config.yml b/config.yml',
      'new file mode 120000',
      'index 0000000..0190743',
      '--- /dev/null',
      '+++ b/config.yml',
      '@@ -0,0 +1 @@',
      '+shared/config.yml',
      '\\ No newline at end of file',
      '',
    ].join('\n');
    const job = {
      ...JOB,
      diffFiles: toDiffFileDetails(patch).map((file) => file.path),
      diffFileDetails: toDiffFileDetails(patch),
    };
    render(<WorkspaceFiles job={job} active />);
    fireEvent.click(screen.getByRole('tab', { name: /^Changes/ }));

    const changed = await screen.findByRole('button', { name: 'config.yml' });
    expect(changed).toHaveTextContent('+1 −1');
    fireEvent.click(changed);
    expect(await screen.findByRole('alert')).toHaveTextContent('workspace path does not exist');
    expect(screen.queryByText('This file was deleted by the run.')).not.toBeInTheDocument();
  });

  it('retries a failed folder beside its error without refreshing the rest of the tree', async () => {
    let folderReads = 0;
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (!path)
        return workspaceDirectory({
          entries: [workspaceEntry({ path: 'src', kind: 'directory' })],
        });
      if (++folderReads === 1) throw new Error('Folder unavailable');
      return workspaceDirectory({
        path: 'src',
        entries: [workspaceEntry({ path: 'src/notes.txt' })],
      });
    });
    render(<WorkspaceFiles job={JOB} active />);
    fireEvent.click(await screen.findByRole('button', { name: 'src' }));
    await screen.findByRole('alert');
    vi.mocked(getAgentJobFiles).mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Retry loading folder src' }));

    expect(await screen.findByRole('button', { name: 'src/notes.txt' })).toBeVisible();
    expect(getAgentJobFiles).toHaveBeenCalledExactlyOnceWith(JOB.id, 'src');
  });

  it('says which folders list only some of their entries', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (!path)
        return workspaceDirectory({
          entries: [
            workspaceEntry({ path: 'src', kind: 'directory' }),
            workspaceEntry({ path: 'docs', kind: 'directory' }),
          ],
        });
      return workspaceDirectory({
        path,
        entries: [workspaceEntry({ path: `${path}/kept.txt` })],
        // The host leaves out names past its entry limit, and names that are
        // not UTF-8, and says so.
        truncated: path === 'src',
      });
    });
    render(<WorkspaceFiles job={JOB} active />);
    fireEvent.click(await screen.findByRole('button', { name: 'docs' }));
    await screen.findByRole('button', { name: 'docs/kept.txt' });
    expect(screen.queryByText('Some entries in this folder are not listed.')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'src' }));
    await screen.findByRole('button', { name: 'src/kept.txt' });
    expect(screen.getAllByText('Some entries in this folder are not listed.')).toHaveLength(1);

    openPath('lib');
    await screen.findByRole('button', { name: 'lib/kept.txt' });
    expect(screen.queryByText('Some entries in this folder are not listed.')).toBeNull();
    openPath('src');
    await screen.findByRole('button', { name: 'src/kept.txt' });
    expect(screen.getByText('Some entries in this folder are not listed.')).toBeVisible();
  });

  // Workspace names are the agent's to choose. As plain-object keys they used
  // to find Object.prototype members: such a file crashed its row's glyph,
  // and such a folder rendered open with no listing, or crashed the tree.
  it('shows a file whose extension names an Object.prototype member', async () => {
    vi.mocked(getAgentJobFiles).mockResolvedValue(
      workspaceDirectory({
        entries: [
          workspaceEntry({ path: 'x.constructor' }),
          workspaceEntry({ path: 'y.__proto__' }),
        ],
      }),
    );
    render(<WorkspaceFiles job={JOB} active />);

    expect(await screen.findByRole('button', { name: 'x.constructor' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'y.__proto__' })).toBeVisible();
  });

  it.each(['constructor', '__proto__'])(
    'keeps a folder named %s closed until it is opened, then lists it',
    async (name) => {
      vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
        workspaceDirectory({
          path,
          entries: path
            ? [workspaceEntry({ path: `${path}/inside.txt` })]
            : [workspaceEntry({ path: name, kind: 'directory' })],
        }),
      );
      render(<WorkspaceFiles job={JOB} active />);
      const folder = await screen.findByRole('button', { name });
      expect(folder).toHaveAttribute('aria-expanded', 'false');

      fireEvent.click(folder);
      expect(await screen.findByRole('button', { name: `${name}/inside.txt` })).toBeVisible();
      expect(folder).toHaveAttribute('aria-expanded', 'true');
    },
  );

  it('does not call a folder empty when every entry was left out of its listing', async () => {
    vi.mocked(getAgentJobFiles).mockResolvedValue(
      workspaceDirectory({
        entries: [],
        truncated: true,
      }),
    );
    render(<WorkspaceFiles job={JOB} active />);

    expect(await screen.findByText('Some entries in this folder are not listed.')).toBeVisible();
    expect(screen.queryByText('This folder is empty.')).not.toBeInTheDocument();
    expect(screen.queryByText('No files yet')).not.toBeInTheDocument();
  });

  it.each(['', Array.from({ length: 4002 }, (_, index) => `line ${index + 1}`).join('\n')])(
    'copies all authorized text, including empty files and lines beyond the display limit',
    async (content) => {
      respondWith(textFile(content));
      render(<WorkspaceFiles job={JOB} active requestedPath="notes.txt" />);
      fireEvent.click(await screen.findByRole('button', { name: 'Copy contents' }));

      await waitFor(() =>
        expect(screen.getByRole('status')).toHaveTextContent('File contents copied'),
      );
      expect(writeClipboard).toHaveBeenCalledExactlyOnceWith(content);
    },
  );

  it.each([
    ['truncated', textFile('Partial', { truncated: true })],
    ['deleted', textFile('Old contents', { status: 'deleted' })],
  ] as const)('does not offer to copy %s file contents', async (_kind, file) => {
    respondWith(file);
    render(<WorkspaceFiles job={JOB} active requestedPath={file.path} />);
    await waitFor(() => expect(screen.queryByText('Loading file…')).not.toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Copy contents' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy path' })).toBeVisible();
  });

  it('announces clipboard failure in the selected language', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    writeClipboard.mockRejectedValue(new Error('Clipboard denied'));
    respondWith(textFile('中文内容'));
    render(
      <LocaleProvider>
        <WorkspaceFiles job={JOB} active requestedPath="notes.txt" />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '复制内容' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('无法复制。请选中文本后手动复制。');
  });

  it('names the pane, its path box and an unavailable workspace in Chinese', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(getAgentJobFiles).mockRejectedValue(
      new APIError('UNAVAILABLE', 'workspace is not running', 503),
    );
    render(
      <LocaleProvider>
        <WorkspaceFiles job={JOB} active />
      </LocaleProvider>,
    );

    const pane = await screen.findByRole('region', { name: '工作区文件' });
    expect(await within(pane).findByText('不可用')).toBeInTheDocument();
    expect(
      within(pane).getByRole('textbox', { name: '相对于仓库根目录的文件或文件夹路径' }),
    ).toHaveAttribute('placeholder', '输入路径以打开文件或文件夹…');
    const list = within(pane).getByRole('tablist', { name: '文件列表' });
    expect(
      within(list)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual(['全部文件', '更改']);
    expect(within(pane).getByRole('button', { name: '刷新文件' })).toBeInTheDocument();
    expect(within(pane).getByRole('button', { name: '隐藏文件树' })).toBeInTheDocument();
    expect(within(pane).getAllByText('workspace is not running')).not.toHaveLength(0);
  });

  it('discards clipboard feedback after another file is selected', async () => {
    const finishCopy = held<void>();
    writeClipboard.mockReturnValue(finishCopy.promise);
    respondWith(textFile('Text'));
    render(<WorkspaceFiles job={JOB} active requestedPath="first.txt" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Copy contents' }));
    openPath('second.txt');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Copy contents' })).toBeEnabled(),
    );
    await finishCopy.answer();

    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('workspace file navigation', () => {
  function respondWithFiles(paths: string[]) {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (path) {
        return binaryFile({
          path,
          binary: false,
          content: 'export const ready = true;',
          content_base64: null,
          media_type: null,
        });
      }
      return workspaceDirectory({
        entries: paths.map((filePath) => workspaceEntry({ path: filePath })),
      });
    });
  }

  it('uses one list-tab stop with arrow, Home and End navigation and associated panels', async () => {
    respondWithFiles(['README.md']);
    render(<WorkspaceFiles job={JOB} active />);
    await screen.findByRole('button', { name: 'README.md' });
    const list = screen.getByRole('tablist', { name: 'File list' });
    const tabs = within(list).getAllByRole('tab');
    tabs[0].focus();
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[0]]);
    expect(tabs[0]).toHaveAttribute('aria-controls', screen.getByRole('tabpanel').id);
    expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', tabs[0].id);
    expect(within(list).queryByRole('button', { name: 'Refresh files' })).not.toBeInTheDocument();

    fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' });
    expect(tabs[1]).toHaveFocus();
    expect(tabs[1]).toHaveAttribute('aria-selected', 'true');
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[1]]);
    expect(tabs[1]).toHaveAttribute('aria-controls', screen.getByRole('tabpanel').id);
    fireEvent.keyDown(tabs[1], { key: 'ArrowRight' });
    expect(tabs[0]).toHaveFocus();
    fireEvent.keyDown(tabs[0], { key: 'End' });
    expect(tabs[1]).toHaveFocus();
    fireEvent.keyDown(tabs[1], { key: 'Home' });
    expect(tabs[0]).toHaveFocus();
  });

  it.each(['Back', 'Escape'])(
    'focuses narrow previews and restores the file row with %s',
    async (action) => {
      vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(420);
      respondWithFiles(['src/auth/index.ts', 'src/ui/index.ts']);
      render(
        <WorkspaceFiles
          job={{ ...JOB, diffFiles: ['src/auth/index.ts', 'src/ui/index.ts'] }}
          active
        />,
      );
      fireEvent.click(screen.getByRole('tab', { name: /Changes/ }));
      const row = screen.getByRole('button', { name: 'src/auth/index.ts' });
      expect(within(row).getByText('src/auth')).toBeVisible();
      expect(
        within(screen.getByRole('button', { name: 'src/ui/index.ts' })).getByText('src/ui'),
      ).toBeVisible();
      press(row);

      const preview = screen.getByRole('region', { name: 'Preview of src/auth/index.ts' });
      await waitFor(() => expect(preview).toHaveAttribute('aria-busy', 'false'));
      expect(preview).toHaveFocus();
      expect(screen.queryByRole('tablist', { name: 'File list' })).not.toBeInTheDocument();
      expect(screen.getByText('src/auth')).toBeVisible();
      const back = screen.getByRole('button', { name: 'Back to file list' });
      expect(back).toHaveTextContent('Back');

      if (action === 'Back') fireEvent.click(back);
      else fireEvent.keyDown(preview, { key: 'Escape' });

      expect(screen.getByRole('button', { name: 'src/auth/index.ts' })).toHaveFocus();
      expect(screen.getByRole('tab', { name: /Changes/ })).toHaveAttribute('aria-selected', 'true');
      expect(screen.queryByRole('button', { name: 'Back to file list' })).not.toBeInTheDocument();
    },
  );

  it('exposes the selected full path and a keyboard-scrollable preview in a wide pane', async () => {
    respondWithFiles(['src/auth/index.ts']);
    render(<WorkspaceFiles job={JOB} active />);
    const row = await screen.findByRole('button', { name: 'src/auth/index.ts' });
    press(row);
    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Preview of src/auth/index.ts' })).toHaveAttribute(
        'aria-busy',
        'false',
      ),
    );
    expect(row).toHaveFocus();
    expect(row).toHaveAttribute('aria-current', 'true');
    expect(screen.getByRole('region', { name: 'Preview of src/auth/index.ts' })).toHaveAttribute(
      'tabindex',
      '0',
    );
    expect(screen.getByText('src/auth')).toBeVisible();
  });
});

describe('connected workspace previews', () => {
  it('opens a requested file and reopens the same file when its request token changes', async () => {
    respondWith(binaryFile());
    const { rerender } = render(
      <WorkspaceFiles job={JOB} active requestedPath="artifact.png" requestToken={1} />,
    );
    await screen.findByAltText('Preview of artifact.png');
    expect(getAgentJobFiles).toHaveBeenCalledWith(JOB.id, 'artifact.png');

    rerender(<WorkspaceFiles job={JOB} active requestedPath="artifact.png" requestToken={2} />);
    await waitFor(() =>
      expect(
        vi.mocked(getAgentJobFiles).mock.calls.filter(([, path]) => path === 'artifact.png'),
      ).toHaveLength(2),
    );
  });

  it('waits until the Files tab is active before opening a requested path', async () => {
    respondWith(binaryFile());
    const { rerender } = render(
      <WorkspaceFiles job={JOB} active={false} requestedPath="artifact.png" requestToken={1} />,
    );
    expect(getAgentJobFiles).not.toHaveBeenCalled();

    rerender(<WorkspaceFiles job={JOB} active requestedPath="artifact.png" requestToken={1} />);
    await screen.findByAltText('Preview of artifact.png');
  });

  it('preserves the file chosen from the tree when returning to the Files tab', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (path) return binaryFile({ path });
      return workspaceDirectory({
        entries: [workspaceEntry({ path: 'other.png' })],
      });
    });
    const { rerender } = render(
      <WorkspaceFiles job={JOB} active requestedPath="artifact.png" requestToken={1} />,
    );
    await screen.findByAltText('Preview of artifact.png');
    fireEvent.click(screen.getByRole('button', { name: 'other.png' }));
    await screen.findByAltText('Preview of other.png');
    rerender(
      <WorkspaceFiles job={JOB} active={false} requestedPath="artifact.png" requestToken={1} />,
    );
    rerender(<WorkspaceFiles job={JOB} active requestedPath="artifact.png" requestToken={1} />);

    await screen.findByAltText('Preview of other.png');
    expect(
      vi.mocked(getAgentJobFiles).mock.calls.filter(([, path]) => path === 'artifact.png'),
    ).toHaveLength(1);
  });

  it('creates a passive image preview and a separate attachment download, then releases both', async () => {
    respondWith(binaryFile());
    const { unmount } = render(<WorkspaceFiles job={JOB} active requestedPath="artifact.png" />);
    const image = await screen.findByAltText('Preview of artifact.png');
    const link = screen.getByRole('link', { name: 'Download file' });

    expect(image).toHaveAttribute('src', 'blob:workspace-2');
    expect(link).toHaveAttribute('href', 'blob:workspace-1');
    expect(link).toHaveAttribute('download', 'artifact.png');
    expect(createObjectURL.mock.calls.map(([blob]) => [blob.type, blob.size])).toEqual([
      ['application/octet-stream', 14],
      ['image/png', 14],
    ]);
    expect(screen.queryByRole('button', { name: 'Copy contents' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy path' })).toBeVisible();
    unmount();
    expect(revokeObjectURL.mock.calls.map(([url]) => url)).toEqual([
      'blob:workspace-1',
      'blob:workspace-2',
    ]);
  });

  it('offers a download for unsupported binary formats without rendering them', async () => {
    respondWith(binaryFile({ media_type: null, path: 'archive.bin' }));
    render(<WorkspaceFiles job={JOB} active requestedPath="archive.bin" />);

    expect(await screen.findByRole('link', { name: 'Download file' })).toHaveAttribute(
      'download',
      'archive.bin',
    );
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(
      screen.getByText('Preview is unavailable for this file type. Download the file to open it.'),
    ).toBeVisible();
  });

  it('shows HTML as escaped code with an inert download', async () => {
    const content = '<svg onload="alert(1)"><script>alert(1)</script></svg>';
    respondWith(
      binaryFile({
        path: 'drawing.html',
        content,
        binary: false,
        media_type: null,
        content_base64: null,
      }),
    );
    const { container } = render(<WorkspaceFiles job={JOB} active requestedPath="drawing.html" />);

    await screen.findByRole('link', { name: 'Download file' });
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('svg[onload]')).toBeNull();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(container.textContent).toContain(content);
    expect(createObjectURL.mock.calls[0][0].type).toBe('application/octet-stream');
  });

  it('draws an SVG only as a picture, and shows its text as escaped code on request', async () => {
    const content =
      '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script></svg>';
    respondWith(textFile(content));
    const { container } = render(<WorkspaceFiles job={JOB} active requestedPath="plot.svg" />);

    const picture = await screen.findByRole('img', { name: 'Preview of plot.svg' });
    // Not an address in this app's origin, where a tab of its own would run the script.
    expect(picture).toHaveAttribute('sandbox', '');
    expect(picture.getAttribute('srcdoc')).toContain(
      `src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(content)}"`,
    );
    expect(createObjectURL.mock.calls.map(([blob]) => blob.type)).toEqual([
      'application/octet-stream',
    ]);
    const inert = () => {
      expect(container.querySelector('script')).toBeNull();
      expect(container.querySelector('svg[onload]')).toBeNull();
    };
    inert();

    fireEvent.click(screen.getByRole('button', { name: 'Source' }));

    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(container.textContent).toContain(content);
    inert();
  });

  it('shows an SVG whose references draw too much as its text', async () => {
    const parts = `<g id="a">${'<g/>'.repeat(1000)}</g>${'<use href="#a"/>'.repeat(60)}`;
    respondWith(textFile(`<svg xmlns="http://www.w3.org/2000/svg">\n${parts}</svg>`));
    render(<WorkspaceFiles job={JOB} active requestedPath="plot.svg" />);

    await waitFor(() =>
      expect(screen.getByLabelText('Workspace files')).toHaveTextContent('1<svg xmlns'),
    );
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('shows a CSV file as a table and its text on request', async () => {
    respondWith(textFile('name,score\nb,10\na,9\n'));
    render(<WorkspaceFiles job={JOB} active requestedPath="out/scores.csv" />);

    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('columnheader')).toHaveLength(2);
    expect(screen.getByText('2 rows')).toBeVisible();

    fireEvent.click(
      within(screen.getByRole('group', { name: 'File view' })).getByRole('button', {
        name: 'Source',
      }),
    );
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Workspace files')).toHaveTextContent('1name,score');
  });

  it('shows a notebook as its cells, and one it cannot read as its text', async () => {
    const notebook = JSON.stringify({
      nbformat: 4,
      metadata: {},
      cells: [{ cell_type: 'markdown', source: ['# Findings'] }],
    });
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
      path
        ? textFile(path === 'good.ipynb' ? notebook : notebook.slice(0, -1), { path })
        : workspaceDirectory(),
    );
    render(<WorkspaceFiles job={JOB} active requestedPath="good.ipynb" />);
    expect(await screen.findByRole('heading', { name: 'Findings' })).toBeInTheDocument();

    openPath('cut.ipynb');
    await waitFor(() =>
      expect(screen.getByLabelText('Workspace files')).toHaveTextContent('1{"nbformat":4'),
    );
    expect(screen.queryByRole('group', { name: 'File view' })).not.toBeInTheDocument();
  });

  it('does not create partial downloads for files omitted by the size bound', async () => {
    vi.mocked(getAgentJobImage).mockRejectedValue(new Error('image_too_large'));
    respondWith(binaryFile({ truncated: true, content_base64: null, omitted_reason: 'too_large' }));
    render(<WorkspaceFiles job={JOB} active requestedPath="large.png" />);

    expect(await screen.findByText(/This file exceeds the workspace preview limit/)).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Download file' })).not.toBeInTheDocument();
    expect(createObjectURL).not.toHaveBeenCalled();
  });

  it('downloads a file past the preview limit on request, up to the limit of downloads', async () => {
    vi.mocked(downloadAgentJobFile).mockRejectedValueOnce(new Error('Host is away.'));
    vi.mocked(downloadAgentJobFile).mockResolvedValue(new Blob(['whole']));
    const large = { content: null, truncated: true, omitted_reason: 'too_large' };
    respondWith(textFile('', { ...large, size: 10 * 1024 * 1024 }));
    render(<WorkspaceFiles job={JOB} active requestedPath="run.log" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Download file' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Host is away.');
    expect(createObjectURL).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Download file' }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
    expect(downloadAgentJobFile).toHaveBeenLastCalledWith(JOB.id, 'run.log');

    respondWith(textFile('', { ...large, size: 10 * 1024 * 1024 + 1 }));
    openPath('huge.log');
    expect(await screen.findByText(/Preview and download are unavailable/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Download file' })).not.toBeInTheDocument();
  });

  it('shows a PDF from the bytes it has, and reads a larger one whole', async () => {
    const encoded = btoa('%PDF-1.7 small');
    respondWith(binaryFile({ content_base64: encoded, media_type: null }));
    render(<WorkspaceFiles job={JOB} active requestedPath="fig.pdf" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Pages of fig.pdf' }));
    await waitFor(() => expect(pdfBytes).toHaveBeenLastCalledWith('%PDF-1.7 small'));
    expect(downloadAgentJobFile).not.toHaveBeenCalled();

    vi.mocked(downloadAgentJobFile).mockResolvedValue(new Blob(['%PDF-1.7 large']));
    respondWith(textFile('', { content: null, truncated: true, size: 2_000_000 }));
    openPath('paper.pdf');
    fireEvent.click(await screen.findByRole('button', { name: 'Pages of paper.pdf' }));
    await waitFor(() => expect(pdfBytes).toHaveBeenLastCalledWith('%PDF-1.7 large'));

    respondWith(binaryFile({ content_base64: btoa('not one'), media_type: null }));
    openPath('fake.pdf');
    expect(await screen.findByText(/Preview is unavailable for this file type/)).toBeVisible();
  });

  it('never previews or offers downloads for symlinks', async () => {
    respondWith(workspaceSymlink({ path: 'linked.png', omitted_reason: 'symlink' }));
    render(<WorkspaceFiles job={JOB} active requestedPath="linked.png" />);

    expect(await screen.findByText('Symlinks are not previewed.')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Download file' })).not.toBeInTheDocument();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Copy contents' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy path' })).toBeVisible();
  });

  it('keeps the download usable if the raster image cannot be decoded', async () => {
    respondWith(binaryFile());
    render(<WorkspaceFiles job={JOB} active requestedPath="artifact.png" />);
    fireEvent.error(await screen.findByAltText('Preview of artifact.png'));

    expect(
      screen.getByText('This image could not be decoded. You can still download the file.'),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Download file' })).toBeVisible();
  });
});

describe('Markdown files', () => {
  function respondWithText(content: (path: string) => string) {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') =>
      path ? textFile(content(path), { path }) : workspaceDirectory(),
    );
  }

  it('reads a Markdown file as a document and shows its source on request', async () => {
    const source = '# Project\n\n| Step | Done |\n| --- | --- |\n| build | yes |\n';
    respondWithText(() => source);
    render(<WorkspaceFiles job={JOB} active requestedPath="README.md" />);

    expect(await screen.findByRole('heading', { level: 1, name: 'Project' })).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    const views = screen.getByRole('group', { name: 'Markdown view' });
    expect(within(views).getByRole('button', { name: 'Preview' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Copy contents' }));
    await waitFor(() => expect(writeClipboard).toHaveBeenCalledWith(source));

    fireEvent.click(within(views).getByRole('button', { name: 'Source' }));

    expect(within(views).getByRole('button', { name: 'Source' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByRole('heading', { name: 'Project' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    const pane = screen.getByLabelText('Workspace files');
    expect(pane).toHaveTextContent('1# Project');
    expect(pane).toHaveTextContent('4| --- | --- |');
  });

  it('keeps the chosen view from file to file and across a refresh', async () => {
    respondWithText((path) => `# Title of ${path}`);
    render(<WorkspaceFiles job={JOB} active requestedPath="README.md" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Source' }));
    const pane = screen.getByLabelText('Workspace files');

    openPath('docs/guide.md');
    await waitFor(() => expect(pane).toHaveTextContent('# Title of docs/guide.md'));
    expect(screen.queryByRole('heading', { name: /Title of/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Refresh files' }));
    await waitFor(() =>
      expect(
        vi.mocked(getAgentJobFiles).mock.calls.filter(([, path]) => path === 'docs/guide.md'),
      ).toHaveLength(2),
    );
    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Preview of docs/guide.md' })).toHaveAttribute(
        'aria-busy',
        'false',
      ),
    );
    expect(screen.getByRole('button', { name: 'Source' })).toHaveAttribute('aria-pressed', 'true');
    expect(pane).toHaveTextContent('# Title of docs/guide.md');

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Title of docs/guide.md' }),
    ).toBeInTheDocument();
  });

  it('opens the file a document links to, from the folder the document is in', async () => {
    respondWithText((path) =>
      path === 'docs/README.md' ? 'Read [the guide](guide.md) next.' : 'Guide text',
    );
    render(<WorkspaceFiles job={JOB} active requestedPath="docs/README.md" />);

    fireEvent.click(await screen.findByRole('button', { name: 'the guide' }));

    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Preview of docs/guide.md' })).toHaveTextContent(
        'Guide text',
      ),
    );
    expect(getAgentJobFiles).toHaveBeenCalledWith(JOB.id, 'docs/guide.md');
  });

  it('limits a long document as it limits code, and keeps other text files as code', async () => {
    const lines = Array.from({ length: 4001 }, (_, line) =>
      line === 3999 ? 'last shown line' : line === 4000 ? 'first hidden line' : `line ${line}`,
    );
    respondWithText((path) => (path === 'long.md' ? lines.join('\n') : '# not a heading'));
    // The count is in the app's language, whatever the browser's.
    setBrowserNumberLocale('de-DE');
    render(<WorkspaceFiles job={JOB} active requestedPath="long.md" />);
    const pane = screen.getByLabelText('Workspace files');

    await waitFor(() => expect(pane).toHaveTextContent('last shown line'));
    expect(screen.getByText('Preview limited to the first 4,000 lines.')).toBeVisible();
    expect(pane).not.toHaveTextContent('first hidden line');

    openPath('notes.txt');
    await waitFor(() => expect(pane).toHaveTextContent('# not a heading'));
    expect(screen.queryByRole('group', { name: 'Markdown view' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'not a heading' })).not.toBeInTheDocument();
  });

  it('waits for a cold Markdown viewer import before showing the preview-limit notice', async () => {
    const lines = Array.from({ length: 4001 }, (_, line) =>
      line === 3999 ? 'last cold line' : line === 4000 ? 'hidden cold line' : `line ${line}`,
    );
    let releaseMarkdown!: () => void;
    const markdownReady = new Promise<void>((resolve) => {
      releaseMarkdown = resolve;
    });
    vi.resetModules();
    vi.doMock('./WorkspaceMarkdown', async (importOriginal) => {
      await markdownReady;
      return importOriginal();
    });
    try {
      await import('@/lib/i18n/dictionaries/taskPage');
      const { getAgentJobFiles: freshGetFiles } = await import('@/lib/api/agents');
      vi.mocked(freshGetFiles).mockImplementation(async (_jobId, path = '') =>
        path ? textFile(lines.join('\n'), { path }) : workspaceDirectory(),
      );
      const { WorkspaceFiles: ColdWorkspaceFiles } = await import('./WorkspaceFiles');
      render(<ColdWorkspaceFiles job={JOB} active requestedPath="long.md" />);
      const pane = screen.getByLabelText('Workspace files');

      await waitFor(() =>
        expect(screen.getByRole('region', { name: 'Preview of long.md' })).toHaveAttribute(
          'aria-busy',
          'false',
        ),
      );
      expect(screen.queryByText('Preview limited to the first 4,000 lines.')).toBeNull();
      expect(pane).not.toHaveTextContent('last cold line');

      releaseMarkdown();
      await waitFor(() => expect(pane).toHaveTextContent('last cold line'));
      expect(screen.getByText('Preview limited to the first 4,000 lines.')).toBeVisible();
      expect(pane).not.toHaveTextContent('hidden cold line');
    } finally {
      vi.doUnmock('./WorkspaceMarkdown');
    }
  });
});
