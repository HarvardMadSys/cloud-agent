// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { chooseOption } from '@/components/ui/__tests__/select';
import { getMemoryProjects } from '@/lib/api/agentMemory';
import { held, press } from '@/test/heldRequest';
import { ProjectMemorySettings } from './ProjectMemorySettings';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: session.account } } }),
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/agentMemory', () => ({ getMemories: vi.fn(), getMemoryProjects: vi.fn() }));
vi.mock('./MemoryScopePanel', () => ({
  MemoryScopePanel: ({ repo }: { repo: string }) => <p>Memories of {repo}</p>,
}));

/** The next read of the list, to be answered when the test chooses. */
function nextRead() {
  const read = held<string[]>();
  vi.mocked(getMemoryProjects).mockReturnValueOnce(read.promise);
  return read;
}

const LISTED = ['alice/api', 'alice/web'];
async function visited() {
  const read = nextRead();
  const view = render(<ProjectMemorySettings />);
  await read.answer(LISTED);
  return view;
}

const select = () => screen.getByRole('combobox', { name: 'Project' });
const refresh = () => screen.getByRole('button', { name: 'Refresh projects' });
const opened = () => screen.queryByText(/^Memories of/)?.textContent;
const FAILED = 'Could not load projects.';

beforeEach(() => {
  clearAccountResources();
  session.account = 'alice';
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('waits for the first list, and opens its first project', async () => {
  const read = nextRead();
  render(<ProjectMemorySettings />);
  expect(select()).toBeDisabled();
  expect(screen.getByRole('status')).toBeInTheDocument();
  await read.answer(LISTED);
  expect(select()).toBeEnabled();
  expect(screen.queryByRole('status')).toBeNull();
  expect(opened()).toBe('Memories of alice/api');
});

it('opens with the last list, and stays on its project when the next one starts with another', async () => {
  (await visited()).unmount();
  const read = nextRead();
  render(<ProjectMemorySettings />);
  expect(select()).toBeEnabled();
  expect(opened()).toBe('Memories of alice/api');
  await read.answer(['alice/new', ...LISTED]);
  expect(opened()).toBe('Memories of alice/api');
});

it('goes to the first project for good once the one chosen is no longer listed', async () => {
  await visited();
  chooseOption(select(), 'alice/web');
  expect(opened()).toBe('Memories of alice/web');
  for (const list of [['alice/api'], LISTED]) {
    const read = nextRead();
    press(refresh());
    await read.answer(list);
    expect(opened()).toBe('Memories of alice/api');
  }
});

it('keeps the list and says so when a read fails, until Refresh has read it', async () => {
  (await visited()).unmount();
  const first = nextRead();
  render(<ProjectMemorySettings />);
  await first.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toHaveTextContent(FAILED);
  expect(opened()).toBe('Memories of alice/api');

  const second = nextRead();
  press(refresh());
  expect(screen.queryByRole('alert')).toBeNull();
  expect(select()).toBeDisabled();
  await second.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toHaveTextContent(FAILED);
  expect(select()).toBeEnabled();

  const third = nextRead();
  press(refresh());
  await third.answer(['alice/api']);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('says that the first list could not be read, with nothing kept', async () => {
  const read = nextRead();
  render(<ProjectMemorySettings />);
  await read.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toHaveTextContent(FAILED);
  expect(select()).toBeDisabled();
  expect(opened()).toBeUndefined();
});

it('sends a read of its own on Refresh, and shows its list and not that of the read before', async () => {
  (await visited()).unmount();
  const [opening, asked] = [nextRead(), nextRead()];
  render(<ProjectMemorySettings />);
  press(refresh());
  await act(async () => {});
  expect(getMemoryProjects).toHaveBeenCalledTimes(3);
  await asked.answer(['alice/web']);
  await opening.answer(LISTED);
  expect(opened()).toBe('Memories of alice/web');
});

it('shows no project of an account once another has signed in', async () => {
  const view = await visited();
  session.account = 'bob';
  nextRead();
  view.rerender(<ProjectMemorySettings />);
  expect(opened()).toBeUndefined();
  expect(select()).toBeDisabled();
});

it('opens with the list it has after a Refresh that failed', async () => {
  const view = await visited();
  const read = nextRead();
  press(refresh());
  await read.refuse(new Error('offline'));
  view.unmount();
  nextRead();
  render(<ProjectMemorySettings />);
  expect(opened()).toBe('Memories of alice/api');
});
