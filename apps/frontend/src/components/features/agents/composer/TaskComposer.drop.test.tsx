// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import { uploadAttachment } from '@/lib/api/attachments';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';

import { TaskComposer } from './TaskComposer';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/',
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
}));
vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
  listRepoBranches: vi.fn(),
}));
vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn().mockResolvedValue(undefined),
}));
vi.mock('@/lib/api/environments', () => ({
  listEnvironments: vi.fn(),
  getGlobalEnvironment: vi.fn(),
}));
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));
vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));
vi.mock('@/lib/api/mcp', () => ({
  listMcpConnections: vi.fn(),
  getMcpConnectionCapabilities: vi.fn(),
}));
vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn() }));
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

function droppedFile(fullPath: string) {
  const name = fullPath.split('/').pop()!;
  return {
    isFile: true,
    isDirectory: false,
    fullPath,
    file: (ok: (file: File) => void) => ok(new File(['data'], name)),
    createReader: () => ({ readEntries: (ok: (entries: never[]) => void) => ok([]) }),
  };
}

/** A file the browser can no longer read, such as one moved since it was dragged. */
function unreadableFile(fullPath: string) {
  return {
    ...droppedFile(fullPath),
    file: (_ok: unknown, fail: (error: unknown) => void) => fail(new Error('NotFoundError')),
  };
}

function droppedFolder(fullPath: string, ...children: unknown[]) {
  let read = false;
  return {
    isFile: false,
    isDirectory: true,
    fullPath,
    file: () => {},
    createReader: () => ({
      readEntries: (ok: (entries: unknown[]) => void) => {
        const page = read ? [] : children;
        read = true;
        ok(page);
      },
    }),
  };
}

/** `leaf` inside `depth` nested folders below `parent`. */
function nestedIn(parent: string, depth: number, leaf: (path: string) => unknown): unknown {
  const path = `${parent}/level${depth}`;
  return droppedFolder(path, depth === 1 ? leaf(path) : nestedIn(path, depth - 1, leaf));
}

async function drop(items: unknown[]) {
  const card = (await screen.findByRole('textbox')).closest('div')!;
  await act(async () => {
    fireEvent.drop(card, {
      dataTransfer: { types: ['Files'], items, files: [] },
    });
  });
}

const asEntry = (entry: unknown) => ({ kind: 'file', webkitGetAsEntry: () => entry });

beforeEach(() => {
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  vi.mocked(listEnvironments).mockResolvedValue({
    environments: [],
    globals: {
      id: null,
      name: 'Global',
      repo: null,
      revision: 0,
      variables: [],
      setup_script: '',
      start_script: '',
      verify_script: '',
      actions: [],
    },
  });
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['model-a']),
      default_model: 'model-a',
      default_model_connection_id: TEST_CONNECTION,
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: 3 }));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

describe('a drop onto the new-task composer', () => {
  it('attaches what it can read and says how many items it left out, and why', async () => {
    render(<TaskComposer />);
    // A file inside 16 folders is the deepest one followed; one inside 17 is not.
    const deepest = nestedIn('/specs', 15, (path) => droppedFile(`${path}/deepest.md`));
    const tooDeep = nestedIn('/specs', 16, (path) => droppedFile(`${path}/lost.md`));
    await drop([
      asEntry(
        droppedFolder(
          '/specs',
          droppedFile('/specs/api.md'),
          unreadableFile('/specs/moved.md'),
          unreadableFile('/specs/locked.md'),
          deepest,
          tooDeep,
        ),
      ),
    ]);

    expect(
      await screen.findByText(
        '2 dropped items were not attached: they could not be read. ' +
          '1 dropped item was not attached: it is more than 16 folders deep.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('2 dropped items were not attached');
    expect(await screen.findByText('specs/')).toBeInTheDocument();
    expect(vi.mocked(uploadAttachment).mock.calls.map(([, path]) => path)).toEqual([
      'specs/api.md',
      `specs/${Array.from({ length: 15 }, (_, at) => `level${15 - at}`).join('/')}/deepest.md`,
    ]);
  });

  it('says nothing when it attaches everything it was given', async () => {
    render(<TaskComposer />);
    await drop([asEntry(droppedFile('/notes.md'))]);

    expect(await screen.findByText('notes.md')).toBeInTheDocument();
    expect(screen.queryByText(/not attached/)).not.toBeInTheDocument();
  });

  it('refuses a file while the task is being created, whose request would not name it', async () => {
    vi.mocked(createAgentJob).mockReturnValue(new Promise(() => {}));
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'main',
      branches: ['main'],
      truncated: false,
    });
    render(<TaskComposer initialRepo="owner/repository" />);
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Read these' } });
    const run = await screen.findByRole('button', { name: /^Run/ });
    await waitFor(() => expect(run).toBeEnabled());
    fireEvent.click(run);
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledOnce());
    await drop([asEntry(droppedFile('/late.md'))]);

    expect(uploadAttachment).not.toHaveBeenCalled();
    expect(screen.queryByText('late.md')).not.toBeInTheDocument();
  });

  it('says so when the drop cannot be read at all', async () => {
    render(<TaskComposer />);
    await drop([
      {
        kind: 'file',
        webkitGetAsEntry: () => {
          throw new Error('The drop is no longer available.');
        },
      },
    ]);

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not read dropped files');
    expect(uploadAttachment).not.toHaveBeenCalled();
  });
});
