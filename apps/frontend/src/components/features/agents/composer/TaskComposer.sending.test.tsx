// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentJobApi } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { environmentList } from '@/test/environments';
import { held } from '@/test/heldRequest';

import { githubAccessUrl } from '../githubAccess';
import { requestGitHubAccess } from '../githubReturn';
import { TaskComposer } from './TaskComposer';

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
vi.mock('@/lib/api/environments', () => ({ listEnvironments: vi.fn() }));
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

async function open(text: string) {
  const view = render(<TaskComposer initialRepo="owner/repository" />);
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
  fireEvent.click(run());
  enter();
  write('Ship the release now');
  enter();
  expectHeld();
  expect(createAgentJob).toHaveBeenCalledTimes(1);
  expect(navigation.push).toHaveBeenCalledTimes(1);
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

const FILE_LOST = 'Could not read dropped files';

/** Each way the line under the box gets its words, with a failure of its own. */
const failures = {
  'a refused task': async () => {
    write('Ship the release');
    vi.mocked(createAgentJob).mockRejectedValueOnce(new Error('No room'));
    enter();
  },
  'a refused goal': async () => {
    write('/goal ship the release');
    vi.mocked(createAgentJob).mockRejectedValueOnce(new Error('No goal'));
    enter();
  },
  'a lost drop': async () => {
    const items = [
      {
        kind: 'file',
        webkitGetAsEntry: () => {
          throw new Error('Gone');
        },
      },
    ];
    await act(async () => {
      fireEvent.drop(box().closest('div')!, {
        dataTransfer: { types: ['Files'], items, files: [] },
      });
    });
  },
  'a trip to GitHub': async () => {
    vi.mocked(githubAccessUrl).mockRejectedValueOnce(new Error('No GitHub'));
    act(() => requestGitHubAccess('manage'));
  },
};
const words = {
  'a refused task': 'No room',
  'a refused goal': 'No goal',
  'a lost drop': FILE_LOST,
  'a trip to GitHub': 'No GitHub',
};
type Failure = keyof typeof failures;
const kinds = Object.keys(failures) as Failure[];

it.each(kinds.flatMap((before) => kinds.map((after) => [before, after] as const)))(
  'shows only the last failure: %s, then %s',
  async (before, after) => {
    await open('Ship the release');
    await failures[before]();
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(words[before]));
    await waitFor(() => expect(run()).toBeEnabled());
    await failures[after]();
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(words[after]));
    if (words[before] !== words[after]) {
      expect(screen.getByRole('alert')).not.toHaveTextContent(words[before]);
    }
  },
);

it('takes a failure away as a task or a trip to GitHub starts, and not as a goal does', async () => {
  await open('Ship the release');
  const failed = async () => {
    await failures['a lost drop']();
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(FILE_LOST));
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
