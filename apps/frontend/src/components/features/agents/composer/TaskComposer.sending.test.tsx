// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { startTransition, use, useState, type ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, onTestFinished, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentJobApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { environmentList, globalEnvironment } from '@/test/environments';
import { held } from '@/test/heldRequest';

import { githubAccessUrl } from '../githubAccess';
import { requestGitHubAccess } from '../githubReturn';
import { useTaskOpening } from '../taskOpening';
import { TaskComposer } from './TaskComposer';
import { clearComposerDrafts } from './useComposerDraft';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => navigation, usePathname: () => '/' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
  useSignedInAccount: () => 'alice',
}));
vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
  listRepoBranches: vi.fn(),
}));
vi.mock('@/lib/api/attachments', () => ({ uploadAttachment: vi.fn(), deleteAttachment: vi.fn() }));
vi.mock('@/lib/api/environments', () => ({
  getGlobalEnvironment: vi.fn(),
  listEnvironments: vi.fn(),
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

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(createAgentJob).mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('No insights'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('No profile'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ configured: true, servers: [] });
  vi.mocked(listEnvironments).mockResolvedValue(environmentList());
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globalEnvironment());
  vi.mocked(listRepoBranches).mockResolvedValue({
    default: 'main',
    branches: ['main'],
    truncated: false,
  });
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      goal_runtimes: ['claude-code'],
      ...offering(['model-a']),
      default_model: 'model-a',
      default_model_connection_id: TEST_CONNECTION,
      github_connected: true,
      github_install_url: null,
    }),
  );
});
afterEach(cleanup);

const box = () => screen.getByRole('textbox', { name: 'What shall we build?' });
const run = () => screen.getByRole('button', { name: /^(Run|Starting)/ });
const write = (text: string) => fireEvent.change(box(), { target: { value: text } });
const enter = () => fireEvent.keyDown(box(), { key: 'Enter' });

/** Ends the move under way, on a page or on New task. */
let arrive: (page: ReactNode) => Promise<void>;

/** The app's router: it keeps the page until the one it moves to has come. */
function Router({ children }: { children: ReactNode }) {
  const [page, setPage] = useState<ReactNode | Promise<ReactNode>>(children);
  navigation.push.mockImplementation(() => {
    const next = Promise.withResolvers<ReactNode>();
    startTransition(() => setPage(next.promise));
    arrive = (to) => act(async () => next.resolve(to));
  });
  return page instanceof Promise ? use(page) : page;
}

const newTask = <TaskComposer initialRepo="owner/repository" />;

async function open(text: string) {
  const view = render(<Router>{newTask}</Router>);
  await screen.findByRole('textbox', { name: 'What shall we build?' });
  write(text);
  await waitFor(() => expect(run()).toBeEnabled());
  return view;
}

function expectHeld() {
  expect(run()).toBeDisabled();
  expect(run()).toHaveTextContent('Starting');
}

const presses: Array<[string, () => void]> = [
  ['a click', () => fireEvent.click(run())],
  ['Enter', enter],
];

it.each(presses)('creates one task for %s twice with nothing drawn between', async (_, press) => {
  vi.mocked(createAgentJob).mockReturnValue(new Promise(() => {}));
  await open('Ship the release');
  act(() => {
    press();
    press();
  });
  await waitFor(expectHeld);
  expect(createAgentJob).toHaveBeenCalledTimes(1);
});

it.each(presses)('holds Run after %s until the page of the task is there', async (_, press) => {
  const created = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValue(created.promise);
  await open('Ship the release');
  press();
  await waitFor(expectHeld);
  fireEvent.click(run());
  enter();
  expect(createAgentJob).toHaveBeenCalledTimes(1);

  // The task is there, and its page is not yet: the text still in the box must not go again.
  await created.answer({ id: 'new-job' } as AgentJobApi);
  expect(navigation.push).toHaveBeenCalledWith('/new-job');
  expectHeld();
  await act(async () => {
    fireEvent.click(run());
    enter();
    write('Ship the release now');
    enter();
  });
  expectHeld();
  expect(createAgentJob).toHaveBeenCalledTimes(1);
  expect(navigation.push).toHaveBeenCalledTimes(1);

  await arrive(<p>The task</p>);
  expect(await screen.findByText('The task')).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
});

it('gives a new New task to a reader who stays on it before the page of the task is there', async () => {
  const created = { id: 'new-job', thread_id: 'new-thread' } as AgentJobApi;
  vi.mocked(createAgentJob).mockResolvedValueOnce(created);
  const toldSidebar = vi.fn();
  onTestFinished(onAgentSessionsChanged(toldSidebar));
  await open('Ship the release');
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  expect(box()).toHaveValue('Ship the release');
  const { result: opening } = renderHook(useTaskOpening);
  expect(opening.current?.jobId).toBe('new-job');
  // On the task's page the sidebar reads its list by itself.
  expect(toldSidebar).not.toHaveBeenCalled();
  await arrive(newTask);
  expect(box()).toHaveValue('');
  expect(run()).toHaveTextContent('Run');
  expect(toldSidebar).toHaveBeenCalledExactlyOnceWith({ threadIds: ['new-thread'] });
  expect(opening.current).toBeNull();

  vi.mocked(createAgentJob).mockResolvedValueOnce({ id: 'next-job' } as AgentJobApi);
  write('Write the notes');
  await waitFor(() => expect(run()).toBeEnabled());
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenLastCalledWith('/next-job'));
  expect(createAgentJob).toHaveBeenCalledTimes(2);
});

/** Runs a task, does `act` before or after its create is answered, and gives the answer's use. */
async function sendAnd(when: 'before' | 'after', act: () => Promise<void> | void) {
  const created = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(created.promise);
  const page = await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  if (when === 'before') await act();
  await created.answer({ id: 'new-job' } as AgentJobApi);
  if (when === 'after') await act();
  return page;
}
const moments = ['before', 'after'] as const;

it.each(moments)(
  'keeps what was written %s the task was there for the new New task',
  async (when) => {
    await sendAnd(when, () => void write('Write the notes'));
    await arrive(newTask);
    expect(box()).toHaveValue('Write the notes');
    await waitFor(() => expect(run()).toBeEnabled());
  },
);

const project = () => screen.getByRole('button', { name: /^Project:/ });
/** The asynchronous `act` matters: after a synchronous one the page under way is not drawn. */
const press = (control: HTMLElement) => act(async () => void fireEvent.click(control));

async function pick(name: string | RegExp) {
  await press(project());
  const menu = await screen.findByRole('dialog', { name: 'Project' });
  await press(within(menu).getByRole('button', { name }));
}
async function pickScratch() {
  await pick(/^Scratch/);
  await waitFor(() => expect(project()).toHaveAccessibleName(/Scratch/));
}

/** New task as its next visit finds it. */
async function openAgain() {
  cleanup();
  render(<TaskComposer />);
  await screen.findByRole('textbox', { name: 'What shall we build?' });
  await waitFor(() => expect(project()).toHaveAccessibleName(/Scratch/));
}

it.each(moments)(
  'takes the sent text away and keeps the project picked %s the task was there',
  async (when) => {
    await sendAnd(when, pickScratch);
    expectHeld();
    await arrive(<TaskComposer />);
    await waitFor(() => expect(box()).toHaveValue(''));
    await waitFor(() => expect(project()).toHaveAccessibleName(/Scratch/));
    expect(run()).toBeDisabled();
    await openAgain();
    expect(box()).toHaveValue('');
  },
);

it('takes the sent text away when a project’s New task was left for New task meanwhile', async () => {
  const created = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(created.promise);
  const page = render(<TaskComposer initialRepo="owner/repository" />);
  await screen.findByRole('textbox', { name: 'What shall we build?' });
  write('Ship the release');
  await waitFor(() => expect(run()).toBeEnabled());
  enter();
  await waitFor(expectHeld);
  page.rerender(<TaskComposer />);
  await waitFor(() => expect(project()).toHaveAccessibleName(/Select project/));
  expectHeld();
  await created.answer({ id: 'new-job' } as AgentJobApi);
  expect(box()).toHaveValue('');
  cleanup();
  render(<TaskComposer />);
  expect(await screen.findByRole('textbox')).toHaveValue('');
});

it('takes the sent text away when the reader left before the task was there', async () => {
  const created = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(created.promise);
  await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  await pickScratch();
  cleanup();
  await created.answer({ id: 'new-job' } as AgentJobApi);
  await openAgain();
  expect(box()).toHaveValue('');
});

it('keeps a text rewritten before the reader left and came back', async () => {
  await sendAnd('before', async () => {
    write('Write the notes');
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Write the notes');
  });
  expect(box()).toHaveValue('Write the notes');
});

it.each([
  ['a project', () => {}],
  ['Scratch', pickScratch],
])(
  'takes the sent text away when a trip to GitHub begins from %s as the task is there',
  async (_, choose) => {
    await sendAnd('after', async () => {
      await choose();
      vi.mocked(githubAccessUrl).mockRejectedValueOnce(new Error('No GitHub'));
      await act(async () => void requestGitHubAccess('manage'));
    });
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('');
  },
);

it('opens the next New task without the choices of the task sent', async () => {
  await sendAnd('before', () => {});
  cleanup();
  render(<TaskComposer />);
  expect(await screen.findByRole('textbox')).toHaveValue('');
  await waitFor(() => expect(project()).toHaveAccessibleName(/Select project/));
});

/** Runs a task whose create the returned function refuses. */
async function sendRefused() {
  const refused = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(refused.promise);
  await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  return () => refused.refuse(new Error('No room'));
}

it.each([
  ['rewritten', 'A second thought', 'repository'],
  ['deleted', '', 'repository'],
  ['kept for another project', 'Ship the release', 'Scratch'],
])(
  'keeps the text %s in New task opened again when the create is refused',
  async (_, written, where) => {
    const refuse = await sendRefused();
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Ship the release');
    write(written);
    if (where === 'Scratch') await pickScratch();
    await refuse();
    expect(box()).toHaveValue(written);
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue(written);
    await waitFor(() => expect(project()).toHaveAccessibleName(new RegExp(where)));
  },
);

it.each(['Ship the release', ''])(
  'keeps what another tab wrote when the create is refused and the box holds “%s”',
  async (left) => {
    const refuse = await sendRefused();
    write(left);
    const key = 'agents.composer.draft.alice:new-task';
    const saved = JSON.parse(localStorage.getItem(key)!);
    const other = { ...JSON.parse(saved.value), task: 'Written in the other tab' };
    localStorage.setItem(
      key,
      JSON.stringify({ ...saved, value: JSON.stringify(other), revision: saved.revision + 1 }),
    );
    await refuse();
    expect(box()).toHaveValue(left);
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Written in the other tab');
  },
);

it('takes the text away when it was refused and goes on the second try', async () => {
  const refuse = await sendRefused();
  await refuse();
  await waitFor(() => expect(run()).toBeEnabled());
  vi.mocked(createAgentJob).mockResolvedValueOnce({ id: 'new-job' } as AgentJobApi);
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  cleanup();
  render(<TaskComposer />);
  expect(await screen.findByRole('textbox')).toHaveValue('');
});

it.each([
  ['stays', () => {}],
  ['left', cleanup],
])('forgets a sent text whose account signs out as the reader %s', async (_, leave) => {
  const refused = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(refused.promise);
  await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  await pickScratch();
  const stored = () => JSON.stringify(localStorage);
  expect(stored()).toContain('Ship the release');
  leave();
  act(() => clearComposerDrafts('alice'));
  await refused.refuse(new Error('No room'));
  expect(stored()).not.toContain('Ship the release');
  cleanup();
  render(<TaskComposer />);
  expect(await screen.findByRole('textbox')).toHaveValue('');
});

/** Storage takes nothing until this is called. */
function storageFull() {
  const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('Full', 'QuotaExceededError');
  });
  onTestFinished(() => write.mockRestore());
  return () => write.mockRestore();
}

it.each(['none of it', 'its beginning', 'not the project picked since'])(
  'saves a refused text when storage had %s',
  async (had) => {
    const refused = held<AgentJobApi>();
    vi.mocked(createAgentJob).mockReturnValueOnce(refused.promise);
    let works = had === 'none of it' ? storageFull() : () => {};
    await open('Ship');
    if (had === 'its beginning') works = storageFull();
    write('Ship the release');
    enter();
    await waitFor(expectHeld);
    if (had.startsWith('not')) works = storageFull();
    await pickScratch();
    works();
    await refused.refuse(new Error('No room'));
    expect(box()).toHaveValue('Ship the release');
    await openAgain();
    expect(box()).toHaveValue('Ship the release');
  },
);

it.each(
  ['went', 'was refused'].flatMap((answer) =>
    ['works', 'was full'].flatMap((storage) =>
      ['Ship the release', 'Typed while it was out'].map((last) => [answer, storage, last]),
    ),
  ),
)(
  'saves no text as its task %s after a sign-out in another tab (storage %s, box: “%s”)',
  async (answer, storage, last) => {
    const created = held<AgentJobApi>();
    vi.mocked(createAgentJob).mockReturnValueOnce(created.promise);
    await open('Ship the release');
    enter();
    await waitFor(expectHeld);
    const works = storage === 'works' ? () => {} : storageFull();
    await pickScratch();
    write(last);
    works();
    localStorage.clear();
    if (answer === 'went') await created.answer({ id: 'new-job' } as AgentJobApi);
    else await created.refuse(new Error('No room'));
    expect(JSON.stringify(localStorage)).not.toMatch(/Ship the release|Typed while/);
  },
);

it.each(moments)('forgets a text deleted %s its task was refused', async (when) => {
  const refused = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(refused.promise);
  await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  await pickScratch();
  if (when === 'before') write('');
  await refused.refuse(new Error('No room'));
  if (when === 'after') write('');
  expect(box()).toHaveValue('');
  cleanup();
  render(<TaskComposer />);
  expect(await screen.findByRole('textbox')).toHaveValue('');
});

it('keeps the sent text over a reload until the task is there, and when it is refused', async () => {
  const created = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(created.promise);
  await open('Ship the release');
  enter();
  await waitFor(expectHeld);
  await pickScratch();
  await openAgain();
  expect(box()).toHaveValue('Ship the release');

  const refused = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(refused.promise);
  await waitFor(() => expect(run()).toBeEnabled());
  enter();
  await waitFor(expectHeld);
  await pick('owner/repository');
  await refused.refuse(new Error('No room'));
  expect(box()).toHaveValue('Ship the release');
  await waitFor(() => expect(run()).toBeEnabled());
  await pickScratch();
  await openAgain();
  expect(box()).toHaveValue('Ship the release');
});

it('empties the box once a goal’s task is there', async () => {
  vi.mocked(createAgentJob).mockResolvedValueOnce({ id: 'new-job' } as AgentJobApi);
  await open('/goal ship the release');
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  expect(box()).toHaveValue('');
});

it('starts anew for a reader who comes back from the task', async () => {
  vi.mocked(createAgentJob).mockResolvedValueOnce({ id: 'new-job' } as AgentJobApi);
  const first = await open('Ship the release');
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  first.unmount();

  vi.mocked(createAgentJob).mockResolvedValueOnce({ id: 'next-job' } as AgentJobApi);
  render(<TaskComposer initialRepo="owner/repository" />);
  expect(await screen.findByRole('textbox', { name: 'What shall we build?' })).toHaveValue('');
  write('Write the notes');
  await waitFor(() => expect(run()).toBeEnabled());
  enter();
  await waitFor(() => expect(navigation.push).toHaveBeenLastCalledWith('/next-job'));
});

it('says why a task was not created until the next try, whatever is typed meanwhile', async () => {
  vi.mocked(createAgentJob).mockRejectedValueOnce(new Error('No room'));
  await open('Ship the release');
  enter();
  expect(await screen.findByRole('alert')).toHaveTextContent('No room');
  expect(run()).toBeEnabled();
  expect(box()).toHaveValue('Ship the release');
  write('Ship the release today');
  expect(screen.getByRole('alert')).toHaveTextContent('No room');

  const again = held<AgentJobApi>();
  vi.mocked(createAgentJob).mockReturnValueOnce(again.promise);
  enter();
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  await again.refuse(new Error('Still no room'));
  expect(screen.getByRole('alert')).toHaveTextContent('Still no room');
});

const DROP_LOST = 'Could not read dropped files';
const FILE_LOST = '1 dropped item was not attached: it could not be read.';

/** Each way the line under the box gets its words, with what two failures of its own say. */
const failures = {
  'a refused task': {
    says: ['No room', 'Still no room'],
    fail: async (why: string) => {
      write('Ship the release');
      vi.mocked(createAgentJob).mockRejectedValueOnce(new Error(why));
      enter();
    },
  },
  'a refused goal': {
    says: ['No goal', 'Still no goal'],
    fail: async (why: string) => {
      write('/goal ship the release');
      vi.mocked(createAgentJob).mockRejectedValueOnce(new Error(why));
      enter();
    },
  },
  'a lost drop': {
    says: [DROP_LOST, FILE_LOST],
    fail: async (why: string) => {
      const webkitGetAsEntry = () => {
        if (why === DROP_LOST) throw new Error('Gone');
        const file = (_found: unknown, lost: (cause: Error) => void) => lost(new Error('Gone'));
        return { isFile: true, isDirectory: false, name: 'a.txt', fullPath: '/a.txt', file };
      };
      await act(async () => {
        fireEvent.drop(box().closest('div')!, {
          dataTransfer: {
            types: ['Files'],
            items: [{ kind: 'file', webkitGetAsEntry }],
            files: [],
          },
        });
      });
    },
  },
  'a trip to GitHub': {
    says: ['No GitHub', 'Still no GitHub'],
    fail: async (why: string) => {
      vi.mocked(githubAccessUrl).mockRejectedValueOnce(new Error(why));
      act(() => requestGitHubAccess('manage'));
    },
  },
};
const kinds = Object.keys(failures) as Array<keyof typeof failures>;

/** Exactly these words: `Error: No room` would hold them too. */
const expectSaid = (words: string) =>
  waitFor(() => expect(screen.getByRole('alert').textContent).toBe(words));

it.each(kinds.flatMap((before) => kinds.map((after) => [before, after] as const)))(
  'shows only the last failure: %s, then %s',
  async (before, after) => {
    const [first] = failures[before].says;
    const [, second] = failures[after].says;
    await open('Ship the release');
    await failures[before].fail(first);
    await expectSaid(first);
    await waitFor(() => expect(run()).toBeEnabled());
    await failures[after].fail(second);
    await expectSaid(second);
  },
);

it('says that a task could not be started when its refusal has no words', async () => {
  await open('Ship the release');
  await failures['a refused task'].fail('');
  await expectSaid('could not start the task');
});

it('takes a failure away as a task or a trip to GitHub starts, and not as a goal does', async () => {
  await open('Ship the release');
  const failed = async () => {
    await failures['a lost drop'].fail(FILE_LOST);
    await expectSaid(FILE_LOST);
  };
  const out = held<AgentJobApi>();

  await failed();
  vi.mocked(githubAccessUrl).mockReturnValueOnce(new Promise(() => {}));
  act(() => requestGitHubAccess('manage'));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();

  await failed();
  write('/goal ship the release');
  vi.mocked(createAgentJob).mockReturnValueOnce(out.promise);
  enter();
  await waitFor(expectHeld);
  expect(screen.getByRole('alert')).toHaveTextContent(FILE_LOST);
  await out.refuse(new Error('No goal'));

  write('Ship the release');
  await waitFor(() => expect(run()).toBeEnabled());
  vi.mocked(createAgentJob).mockReturnValueOnce(new Promise(() => {}));
  enter();
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
});
