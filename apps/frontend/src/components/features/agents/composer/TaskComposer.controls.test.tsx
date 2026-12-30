// @vitest-environment jsdom
import { agentConfig, offering, repoBranches, TEST_CONNECTION } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createAgentJob,
  createGitHubRepository,
  getAgentConfig,
  listAgentConversations,
  listRepoBranches,
} from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { getInsights } from '@/lib/api/insights';
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
import { getUserProfile } from '@/lib/api/userProfile';
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));

import { TaskComposer } from './TaskComposer';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
const account = vi.hoisted(() => ({ id: undefined as string | undefined }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: account.id ? { id: account.id } : null } }),
  useSignedInAccount: () => account.id,
}));
beforeAll(loadPopupParts);

beforeEach(() => {
  account.id = undefined;
  vi.mocked(getInsights).mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('Avatar unavailable'));
  vi.mocked(getUserProfile).mockReset();
  vi.mocked(getUserProfile).mockResolvedValue({
    email: 'owner@example.com',
    first_name: '',
    last_name: '',
    image_data_url: null,
    revision: 0,
    companion: 'pikachu',
    companion_chosen: false,
    companion_data_url: 'data:image/svg+xml,<svg id="fixed"></svg>',
  });
  localStorage.clear();
});

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  usePathname: () => '/',
}));

import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
vi.mock('@/lib/api/environments', () => ({
  listEnvironments: vi.fn(),
  getGlobalEnvironment: vi.fn(),
}));

// A temporary workspace has no repository, so its environment is the owner's
// global variables alone.
beforeEach(() => {
  vi.mocked(getGlobalEnvironment).mockReset();
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globalEnvironment({ revision: 3 }));
});

import { listSkills } from '@/lib/api/skills';
vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));

import { getMcpConnectionCapabilities, listMcpConnections } from '@/lib/api/mcp';
vi.mock('@/lib/api/mcp', () => ({
  listMcpConnections: vi.fn(),
  getMcpConnectionCapabilities: vi.fn(),
}));

import { listSshServers, type SshServerApi } from '@/lib/api/sshServers';
vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn() }));

import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(),
}));

vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
  listRepoBranches: vi.fn(),
}));

// Leaving for GitHub is a real navigation; the test stands in for the browser.
import { githubAccessUrl, leaveFor } from '../githubAccess';
import { chooseIn, chosen } from '@/test/runSettings';
import { mcpCapability, mcpConnection } from '@/test/mcp';
import { skillSummary } from '@/test/skills';
import { environmentList, globalEnvironment } from '@/test/environments';
import '@/test/composerParts';
import { loadPopupParts } from '@/test/popupParts';
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code'],
    ...offering(['model-a']),
    default_model: 'model-a',
    default_model_connection_id: TEST_CONNECTION,
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

// Skills no longer sits in the control row: it is reached through the plus
// menu, which is where everything a task *carries* now lives.
async function openMcpSubmenu() {
  await openAttachMenu();
  fireEvent.click(await screen.findByRole('menuitem', { name: /MCP/ }));
}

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

function folderFile(name: string, relative: string): File {
  const made = new File(['data'], name);
  Object.defineProperty(made, 'webkitRelativePath', { value: relative });
  return made;
}

// The menu item clicks this input; a test drives it directly because the
// operating system's picker is what sits between the two in a real browser.
async function pick(container: HTMLElement, files: File[]) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
  await act(async () => {
    fireEvent.change(input, { target: { files } });
  });
}

// The composer is busy until the chosen repository's environments arrive: the
// plus menu is disabled for exactly that long, and a paste is ignored.
async function untilIdle() {
  await waitFor(() => expect(screen.getByRole('button', { name: 'Add to message' })).toBeEnabled());
}

async function openAttachMenu() {
  await untilIdle();
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  return screen.findByRole('menu');
}

async function skillsMenuItem() {
  await openAttachMenu();
  return screen.findByRole('menuitem', { name: /Skills/ });
}

// Given a name, waits for it: a repository the link asked for lands a render later.
function repositoryButton(shown?: string) {
  return screen.findByRole('button', { name: shown ? `Project: ${shown}` : /^Project:/ });
}

function repositoryOptions(dialog: HTMLElement) {
  return within(dialog)
    .getAllByRole('button')
    .filter((button) => button.hasAttribute('data-repository-option'))
    .map((button) => button.getAttribute('aria-label'));
}

const TEMPORARY_OPTION = 'Scratch';

// Run stays disabled until the composer has its config and the repository's
// environments. A click or Enter before then sends nothing, so a test that
// sends waits for it, as a person would.
async function untilRunnable() {
  await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
}

async function runWhenReady() {
  await untilRunnable();
  fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
}

// Nothing is chosen for the owner, so every test that runs a task picks where
// first — through the control a person would use.
async function chooseRepository(name = 'owner/repository') {
  fireEvent.click(await repositoryButton());
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
  fireEvent.click(within(dialog).getByRole('button', { name }));
  await screen.findByLabelText('Branch');
}

describe('TaskComposer source-control controls', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.mocked(githubAccessUrl).mockReset();
    vi.mocked(leaveFor).mockReset();
    vi.mocked(listEnvironments).mockReset().mockResolvedValue(environmentList());
    vi.mocked(listSkills).mockResolvedValue([]);
    vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    vi.mocked(uploadAttachment).mockReset();
    vi.mocked(deleteAttachment).mockReset();
    vi.mocked(deleteAttachment).mockResolvedValue(undefined);
    navigation.push.mockReset();
    vi.mocked(createAgentJob).mockReset();
    vi.mocked(createGitHubRepository).mockReset();
    vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
    vi.mocked(listAgentConversations).mockReset();
    vi.mocked(listRepoBranches).mockReset();
    vi.mocked(listRepoBranches).mockResolvedValue(repoBranches('dev', 'main'));
  });

  afterEach(() => cleanup());

  const chooseModel = (value: string) => chooseIn('Model', value);

  it('starts on the model the owner last used, and lets them change it', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-b']), default_model: 'model-b' }),
    );
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);

    await chooseRepository();
    expect(chosen('Model')).toHaveAccessibleName('model-b');

    chooseModel('model-a');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Fix the flaky test' } });
    fireEvent.click(screen.getByRole('button', { name: /Run/ }));

    await waitFor(() => expect(createAgentJob).toHaveBeenCalled());
    expect(vi.mocked(createAgentJob).mock.calls[0][0].model).toBe('model-a');
  });

  it('leaves the model empty rather than guessing when the resolved one is gone', async () => {
    // `default_model` is narrowed server-side, but the config can be stale: the composer must not
    // pick another model for the owner.
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-b']), default_model: 'retired-model' }),
    );

    render(<TaskComposer />);

    await chooseRepository();
    expect(chosen('Model')).toHaveTextContent('retired-model (unavailable)');
    expect(chosen('Model')).not.toHaveTextContent('model-a');
    expect(screen.getByRole('button', { name: 'Run' })).toBeDisabled();
  });

  it('waits for a model instead of choosing the first one in the list', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-b']), default_model: null }),
    );
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Fix the flaky test' } });

    const run = screen.getByRole('button', { name: /Run/ });
    expect(run).toBeDisabled();
    expect(run).toHaveAttribute('title', 'Choose a model first');
    fireEvent.click(run);
    expect(createAgentJob).not.toHaveBeenCalled();

    chooseModel('model-b');
    expect(run).toBeEnabled();
    fireEvent.click(run);
    await waitFor(() => expect(createAgentJob).toHaveBeenCalled());
    expect(vi.mocked(createAgentJob).mock.calls[0][0].model).toBe('model-b');
  });

  it('submits default skills and lets the conversation explicitly clear them', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(listSkills).mockResolvedValue([
      skillSummary({
        id: 9,
        name: 'Review',
        description: 'Review changes',
        revision: 2,
        default_enabled: true,
      }),
    ]);
    render(<TaskComposer />);
    await chooseRepository();
    const skills = await skillsMenuItem();
    expect(skills).toHaveTextContent('1');
    fireEvent.click(skills);
    fireEvent.click(await screen.findByRole('switch'));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(await skillsMenuItem()).toHaveTextContent('0');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Review the diff' } });
    await runWhenReady();
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(expect.objectContaining({ skill_ids: [] }), {
        account: account.id,
      }),
    );
  });

  it('lets the server resolve unchanged account defaults for a new task', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(listSkills).mockResolvedValue([
      skillSummary({
        id: 9,
        name: 'Review',
        description: 'Review changes',
        revision: 2,
        default_enabled: true,
      }),
    ]);
    render(<TaskComposer />);
    await chooseRepository();
    expect(await skillsMenuItem()).toHaveTextContent('1');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Review the diff' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('skill_ids');
  });

  it.each(['loading', 'failed'])(
    'allows starting with account defaults while skills are %s',
    async (state) => {
      vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
      if (state === 'loading') {
        vi.mocked(listSkills).mockReturnValue(new Promise(() => {}));
      } else {
        vi.mocked(listSkills).mockRejectedValue(
          new Error(state === 'empty error' ? '' : 'Skills unavailable'),
        );
      }
      render(<TaskComposer />);
      await chooseRepository();
      if (state !== 'loading') {
        expect(await screen.findByRole('alert')).toHaveTextContent(
          'You can still start a task with your account defaults.',
        );
      }
      expect(await skillsMenuItem()).toHaveTextContent('defaults');
      fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Review the diff' } });
      expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled();
      fireEvent.click(screen.getByRole('button', { name: /Run/ }));
      await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
      expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('skill_ids');
      expect(navigation.push).toHaveBeenCalledWith('/ajob_1');
    },
  );

  it('restores the skills picker after retrying a failed defaults load', async () => {
    vi.mocked(listSkills)
      .mockRejectedValueOnce(new Error('Skills unavailable'))
      .mockResolvedValue([]);
    render(<TaskComposer />);
    await chooseRepository();
    await untilIdle();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Review the diff' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('Skills unavailable');
    expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Retry loading skills' }));
    expect(await skillsMenuItem()).toHaveTextContent('0');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    await waitFor(() => expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('sends the uploads it staged, and shows them in the message rather than the control row', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(uploadAttachment).mockResolvedValue({
      id: 41,
    });
    const view = render(<TaskComposer />);
    await chooseRepository();
    await pick(view.container, [new File(['hello world!'], 'notes.md')]);

    expect(await screen.findByText('notes.md')).toBeInTheDocument();
    expect(screen.getByRole('textbox').closest('div')).toContainElement(
      screen.getByText('notes.md'),
    );

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Read my notes' } });
    await runWhenReady();
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({ attachment_ids: [41] }),
        { account: account.id },
      ),
    );
  });

  it('pastes images synchronously and sends uploads with unique names across repeated pastes and remounts', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    let attachmentId = 41;
    vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: attachmentId++ }));
    const view = render(<TaskComposer />);
    await chooseRepository();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'Compare these screenshots' } });
    const image = new File(['pixels'], 'image.png', { type: 'image/png' });
    const textFile = new File(['notes'], 'notes.txt', { type: 'text/plain' });
    const pasteImage = (target: HTMLElement) => {
      const getAsFile = vi.fn<() => File | null>(() => image);
      const event = createEvent.paste(target, {
        clipboardData: {
          items: [
            { kind: 'string', type: 'text/plain', getAsFile: () => null },
            { kind: 'file', type: 'image/png', getAsFile },
            { kind: 'file', type: 'text/plain', getAsFile: () => textFile },
          ],
          files: [image, textFile],
        },
      });
      fireEvent(target, event);
      expect(getAsFile).toHaveBeenCalledOnce();
      expect(event.defaultPrevented).toBe(true);
      // Clipboard file access expires when the synchronous paste handler exits.
      getAsFile.mockReturnValue(null);
    };

    await untilIdle();
    pasteImage(box);
    pasteImage(box);
    await waitFor(() => expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled());
    expect(uploadAttachment).toHaveBeenCalledTimes(2);
    expect(box).toHaveValue('Compare these screenshots');
    fireEvent.click(screen.getByRole('button', { name: /Run/ }));
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({ attachment_ids: [41, 42] }),
        { account: account.id },
      ),
    );

    view.unmount();
    render(<TaskComposer />);
    await chooseRepository();
    await untilIdle();
    pasteImage(screen.getByRole('textbox'));
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(3));
    const paths = vi.mocked(uploadAttachment).mock.calls.map(([file, path]) => {
      expect(file).toEqual(
        expect.objectContaining({ name: path, type: 'image/png', size: image.size }),
      );
      expect(path).toMatch(/^pasted-image-[a-f0-9-]+\.png$/);
      return path;
    });
    expect(new Set(paths).size).toBe(3);
  });

  it.each(['non-image file'])(
    'leaves a %s paste to the browser without uploading it',
    async (kind) => {
      render(<TaskComposer />);
      await chooseRepository();
      const box = screen.getByRole('textbox');
      fireEvent.change(box, { target: { value: 'Existing task' } });
      const file = new File(['notes'], 'notes.txt', { type: 'text/plain' });
      const event = createEvent.paste(box, {
        clipboardData: {
          items:
            kind === 'plain text'
              ? [{ kind: 'string', type: 'text/plain', getAsFile: () => null }]
              : [{ kind: 'file', type: 'text/plain', getAsFile: () => file }],
          files: kind === 'plain text' ? [] : [file],
          getData: () => 'Pasted text',
        },
      });
      fireEvent(box, event);
      expect(event.defaultPrevented).toBe(false);
      expect(uploadAttachment).not.toHaveBeenCalled();
      expect(box).toHaveValue('Existing task');
    },
  );

  it('does not upload pasted images while a task is being created', async () => {
    vi.mocked(createAgentJob).mockReturnValue(new Promise(() => {}));
    render(<TaskComposer />);
    await chooseRepository();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'Start the task' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledOnce());
    fireEvent.paste(box, {
      clipboardData: {
        items: [],
        files: [new File(['pixels'], 'image.png', { type: 'image/png' })],
      },
    });
    expect(uploadAttachment).not.toHaveBeenCalled();
  });

  it('keeps a folder’s structure and shows it as one chip', async () => {
    vi.mocked(uploadAttachment).mockImplementation(async (_file, path) => ({
      id: path === 'specs/api.md' ? 1 : 2,
    }));
    const view = render(<TaskComposer />);
    await chooseRepository();
    await pick(view.container, [
      folderFile('api.md', 'specs/api.md'),
      folderFile('flow.svg', 'specs/diagrams/flow.svg'),
    ]);

    expect(await screen.findByText('specs/')).toBeInTheDocument();
    expect(vi.mocked(uploadAttachment).mock.calls.map(([, path]) => path)).toEqual([
      'specs/api.md',
      'specs/diagrams/flow.svg',
    ]);
  });

  it('refuses an oversized file next to the file, and attaches the rest', async () => {
    vi.mocked(uploadAttachment).mockResolvedValue({
      id: 5,
    });
    const view = render(<TaskComposer />);
    await chooseRepository();
    const huge = new File(['x'], 'dump.sql');
    Object.defineProperty(huge, 'size', { value: 6 * 1024 * 1024 });
    await pick(view.container, [new File(['tiny'], 'small.txt'), huge]);

    expect(await screen.findByText('dump.sql')).toBeInTheDocument();
    expect(screen.getByText(/over 5 MB, not attached/)).toBeInTheDocument();
    expect(screen.getByText('small.txt')).toBeInTheDocument();
    expect(vi.mocked(uploadAttachment).mock.calls.map(([file]) => file.name)).toEqual([
      'small.txt',
    ]);
  });

  it('will not start a task while a file is still on its way', async () => {
    let land: (value: never) => void = () => {};
    vi.mocked(uploadAttachment).mockReturnValue(
      new Promise((resolve) => {
        land = resolve as never;
      }),
    );
    const view = render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Read my notes' } });
    await pick(view.container, [new File(['hello'], 'notes.md')]);

    await waitFor(() => expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled());
    await act(async () => {
      land({ id: 9, path: 'notes.md', size_bytes: 5, content_type: 'text/plain' } as never);
    });
    await waitFor(() => expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled());
  });

  it('drops a removed upload from the request and from the server', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(uploadAttachment).mockResolvedValue({
      id: 41,
    });
    const view = render(<TaskComposer />);
    await chooseRepository();
    await pick(view.container, [new File(['hello world!'], 'notes.md')]);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove notes.md' }));

    await waitFor(() => expect(deleteAttachment).toHaveBeenCalledWith(41));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Read my notes' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('attachment_ids');
  });

  it('will not start a task while a dropped folder is still being read', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: 3 }));
    render(<TaskComposer />);
    await chooseRepository();
    const textbox = screen.getByRole('textbox');
    fireEvent.change(textbox, { target: { value: 'Read my notes' } });

    let readFile: () => void = () => {};
    const slow = {
      ...droppedFile('/specs/api.md'),
      file: (ok: (file: File) => void) => {
        readFile = () => ok(new File(['data'], 'api.md'));
      },
    };
    const entry = droppedFolder('/specs', slow);
    await act(async () => {
      fireEvent.drop(textbox.closest('div')!, {
        dataTransfer: {
          types: ['Files'],
          items: [{ kind: 'file', webkitGetAsEntry: () => entry }],
          files: [],
        },
      });
    });

    const run = screen.getByRole('button', { name: /Run/ });
    expect(run).toBeDisabled();
    fireEvent.keyDown(textbox, { key: 'Enter' });
    await act(async () => {});
    expect(createAgentJob).not.toHaveBeenCalled();

    await act(async () => readFile());
    expect(await screen.findByText('specs/')).toBeInTheDocument();
    await waitFor(() => expect(run).toBeEnabled());
    fireEvent.click(run);
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ attachment_ids: [3] });
  });

  it('waits for every dropped folder, not just the first one read', async () => {
    vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: 3 }));
    render(<TaskComposer />);
    await chooseRepository();
    const textbox = screen.getByRole('textbox');
    fireEvent.change(textbox, { target: { value: 'Read my notes' } });
    const reads: Array<() => void> = [];
    for (const folder of ['/specs', '/notes']) {
      const slow = {
        ...droppedFile(`${folder}/readme.md`),
        file: (ok: (file: File) => void) => {
          reads.push(() => ok(new File(['data'], 'readme.md')));
        },
      };
      const entry = droppedFolder(folder, slow);
      await act(async () => {
        fireEvent.drop(textbox.closest('div')!, {
          dataTransfer: {
            types: ['Files'],
            items: [{ kind: 'file', webkitGetAsEntry: () => entry }],
            files: [],
          },
        });
      });
    }

    const run = screen.getByRole('button', { name: /Run/ });
    await act(async () => reads[0]());
    expect(await screen.findByText('specs/')).toBeInTheDocument();
    expect(run).toBeDisabled();
    await act(async () => reads[1]());
    expect(await screen.findByText('notes/')).toBeInTheDocument();
    await waitFor(() => expect(run).toBeEnabled());
  });

  it('lets a task call a chosen MCP server, naming its tools rather than binding it blank', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ mcp_runtimes: ['claude-code'] }));
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(listMcpConnections).mockResolvedValue({
      connections: [mcpConnection()],
      templates: [],
    });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([
      mcpCapability('tool', 'search_pages'),
      mcpCapability('tool', 'create_page'),
      mcpCapability('resource', 'page'),
    ]);
    render(<TaskComposer />);
    await chooseRepository();
    await openMcpSubmenu();
    fireEvent.click(await screen.findByRole('switch', { name: 'Notion' }));

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Sync the spec' } });
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Notion' })).toBeChecked());
    await runWhenReady();

    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    // Every tool named at `allow`: the control plane denies what a binding
    // omits and derives `enabled` from what is left, so an empty map would
    // arrive switched off.
    expect(vi.mocked(createAgentJob).mock.calls[0][0].mcp_bindings).toEqual([
      {
        connection_id: 1,
        enabled: true,
        tools: { search_pages: 'allow', create_page: 'allow' },
      },
    ]);
  });

  it('lets a new chat reach only the checked SSH servers its owner turned on', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    const server = (overrides: Partial<SshServerApi>): SshServerApi =>
      ({
        id: 'srv-ready',
        name: 'gpu',
        username: 'ubuntu',
        address: 'gpu.example.org',
        pinned_address: '93.184.216.34',
        port: 22,
        status: 'ready',
        ...overrides,
      }) as SshServerApi;
    vi.mocked(listSshServers).mockResolvedValue({
      configured: true,
      servers: [server({}), server({ id: 'srv-new', name: 'lab', status: 'pending' })],
    });
    render(<TaskComposer />);
    await chooseRepository();
    expect(listSshServers).not.toHaveBeenCalled();
    await openAttachMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /SSH/ }));

    expect(await screen.findByText('ubuntu@93.184.216.34:22')).toBeInTheDocument();
    expect(screen.getByText('Not checked')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Manage SSH connections' })).toHaveAttribute(
      'href',
      '/settings/ssh-connections',
    );
    expect(screen.queryByRole('switch', { name: 'lab' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: 'gpu' }));
    await waitFor(() => expect(screen.getByRole('switch', { name: 'gpu' })).toBeChecked());

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run it on gpu' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0].ssh_server_ids).toEqual(['srv-ready']);
  });

  it('says a runtime cannot take MCP before the job is created, not after', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ runtimes: ['codex', 'claude-code'], mcp_runtimes: ['claude-code'] }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    await openAttachMenu();
    const row = await screen.findByRole('menuitem', { name: /MCP/ });
    expect(row).toHaveTextContent('codex cannot be given MCP connections');
    expect(row).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(row);
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
  });

  it('reports why an unusable server cannot be chosen, and offers no switch', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ mcp_runtimes: ['claude-code'] }));
    vi.mocked(listMcpConnections).mockResolvedValue({
      connections: [
        mcpConnection({
          id: 3,
          label: 'lwiki',
          status: 'error',
          error_kind: 'needs_authorization',
        }),
      ],
      templates: [],
    });
    render(<TaskComposer />);
    await chooseRepository();
    await openMcpSubmenu();
    expect(await screen.findByText('lwiki')).toBeInTheDocument();
    expect(screen.getByText('needs sign-in')).toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'lwiki' })).not.toBeInTheDocument();
  });

  it('refuses to bind a server that advertises no tools', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ mcp_runtimes: ['claude-code'] }));
    vi.mocked(listMcpConnections).mockResolvedValue({
      connections: [mcpConnection()],
      templates: [],
    });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    render(<TaskComposer />);
    await chooseRepository();
    await openMcpSubmenu();
    fireEvent.click(await screen.findByRole('switch', { name: 'Notion' }));
    expect(await screen.findByText(/advertises no tools yet/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Notion' })).not.toBeChecked();
  });

  it('says a requested repository is unavailable instead of choosing another one', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: ['owner/default', 'owner/another'] }),
    );

    render(<TaskComposer initialRepo="owner/deleted" />);

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('owner/deleted is not available to you'),
    );
    expect(await repositoryButton()).toHaveAccessibleName('Project: Select project');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Fix it' } });
    expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled();
    expect(listRepoBranches).not.toHaveBeenCalled();

    await chooseRepository('owner/another');
    expect(screen.queryByText(/owner\/deleted/)).not.toBeInTheDocument();
  });

  it('asks where to run on Enter, then sends once a repository is chosen', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);
    const box = await screen.findByRole('textbox');
    fireEvent.change(box, { target: { value: 'Fix the flaky test' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    expect(within(dialog).getByRole('searchbox')).toHaveFocus();
    expect(createAgentJob).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(box).toHaveFocus();
    await screen.findByLabelText('Branch');
    await untilRunnable();
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({ repo: 'owner/repository', base_ref: 'dev' }),
        { account: account.id },
      ),
    );
  });

  it('finds the temporary workspace by its name, after any repository that matches', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: ['owner/repository', 'owner/scrapbook'] }),
    );

    render(<TaskComposer />);
    fireEvent.click(await repositoryButton());
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    const search = within(dialog).getByRole('searchbox');

    fireEvent.change(search, { target: { value: 'repo' } });
    expect(repositoryOptions(dialog)).toEqual(['owner/repository']);
    fireEvent.change(search, { target: { value: 'scr' } });
    expect(repositoryOptions(dialog)).toEqual(['owner/scrapbook', TEMPORARY_OPTION]);
    fireEvent.change(search, { target: { value: 'scratch' } });
    expect(repositoryOptions(dialog)).toEqual([TEMPORARY_OPTION]);
    expect(dialog).not.toHaveTextContent('Nothing matches');

    fireEvent.keyDown(search, { key: 'Enter' });
    expect(await screen.findByRole('button', { name: 'Project: Scratch' })).toHaveFocus();
    expect(screen.queryByLabelText('Branch')).not.toBeInTheDocument();
  });

  it('reads the list again on Refresh and keeps the repository already chosen', async () => {
    vi.mocked(getAgentConfig)
      .mockResolvedValueOnce(config({ repos: ['owner/repository'] }))
      .mockResolvedValue(config({ repos: ['owner/new', 'owner/repository'] }));

    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.click(await repositoryButton());
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));
    });

    expect(getAgentConfig).toHaveBeenCalledTimes(2);
    expect(getAgentConfig).toHaveBeenLastCalledWith({ fresh: true });
    expect(await within(dialog).findByRole('button', { name: 'owner/new' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Project: owner/repository' })).toBeInTheDocument();
  });

  it('chooses a requested repository that a refresh makes available', async () => {
    vi.mocked(getAgentConfig)
      .mockResolvedValueOnce(config({ repos: ['owner/repository'] }))
      .mockResolvedValue(config({ repos: ['owner/repository', 'owner/requested'] }));

    render(<TaskComposer initialRepo="owner/requested" />);
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('owner/requested'));
    fireEvent.click(await repositoryButton());
    await act(async () => {
      fireEvent.click(await screen.findByRole('button', { name: 'Refresh' }));
    });

    expect(
      await screen.findByRole('button', { name: 'Project: owner/requested' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('starts a plain new task empty after a project link chose a repository', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: ['owner/repository', 'owner/requested'] }),
    );

    const view = render(<TaskComposer initialRepo="owner/requested" />);
    await screen.findByRole('button', { name: 'Project: owner/requested' });

    // "New task" in the sidebar is the same page without `?repo=`, so React
    // keeps this composer and only the request changes.
    view.rerender(<TaskComposer />);

    expect(
      await screen.findByRole('button', { name: 'Project: Select project' }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Branch')).not.toBeInTheDocument();
  });

  it("never sends one repository's branch with another", async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ repos: ['owner/a', 'owner/b'] }));
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    vi.mocked(listRepoBranches)
      .mockResolvedValueOnce(repoBranches('release'))
      .mockReturnValueOnce(new Promise(() => {}));

    render(<TaskComposer />);
    await chooseRepository('owner/a');
    expect(screen.getByLabelText('Branch')).toHaveValue('release');

    fireEvent.click(await repositoryButton());
    fireEvent.click(
      within(await screen.findByRole('dialog', { name: 'Project' })).getByRole('button', {
        name: 'owner/b',
      }),
    );
    await waitFor(() => expect(screen.queryByLabelText('Branch')).not.toBeInTheDocument());

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Ship it' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ repo: 'owner/b' });
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('base_ref');
  });

  it('runs the task on Enter, and keeps Shift+Enter a newline and Enter to the IME while it composes', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);
    await chooseRepository();

    const composer = screen.getByRole('textbox');
    fireEvent.change(composer, { target: { value: 'Fix the flaky test' } });
    await untilRunnable();

    expect(fireEvent.keyDown(composer, { key: 'Enter', shiftKey: true })).toBe(true);
    expect(fireEvent.keyDown(composer, { key: 'Enter', altKey: true })).toBe(true);
    // Committing a Chinese, Japanese or Korean candidate reaches the page as an
    // Enter keypress. Sending on it would cut the message off mid-word.
    fireEvent.keyDown(composer, { key: 'Enter', isComposing: true });
    fireEvent.keyDown(composer, { key: 'Enter', keyCode: 229 });
    expect(createAgentJob).not.toHaveBeenCalled();

    fireEvent.keyDown(composer, { key: 'Enter' });

    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        {
          repo: 'owner/repository',
          task_prompt: 'Fix the flaky test',
          runtime: 'claude-code',
          model: 'model-a',
          model_connection_id: TEST_CONNECTION,
          base_ref: 'dev',
          environment_id: null,
          environment_revision: 0,
          global_revision: 0,
        },
        { account: account.id },
      ),
    );
    expect(createAgentJob).toHaveBeenCalledTimes(1);
    expect(navigation.push).toHaveBeenCalledWith('/ajob_1');
  });

  it('swallows Enter on an empty task rather than growing a blank line', async () => {
    render(<TaskComposer />);
    await chooseRepository();

    const composer = screen.getByRole('textbox');
    fireEvent.change(composer, { target: { value: '   ' } });

    expect(fireEvent.keyDown(composer, { key: 'Enter' })).toBe(false);
    expect(fireEvent.keyDown(composer, { key: 'Enter', shiftKey: true })).toBe(true);
    expect(createAgentJob).not.toHaveBeenCalled();
  });
});
