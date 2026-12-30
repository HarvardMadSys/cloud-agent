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
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  deleteSshServer,
  getSshThreadBindings,
  listSshServers,
  replaceSshThreadBindings,
  type SshBindingApi,
} from '@/lib/api/sshServers';
import { deferred } from '@/test/deferred';
import { sshServer } from '@/test/sshServers';
import { SshServersSection } from './SshServersSection';
import { SshSubmenu } from './SshSubmenu';
import { useComposerSsh, useThreadComposerSsh, type ComposerSsh } from './useComposerSsh';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));
vi.mock('@/lib/api/sshServers', () => ({
  deleteSshServer: vi.fn(),
  getSshThreadBindings: vi.fn(),
  listSshServers: vi.fn(),
  replaceSshThreadBindings: vi.fn(),
}));

type Listed = Awaited<ReturnType<typeof listSshServers>>;
const gpu = sshServer({ id: 'gpu', name: 'gpu', status: 'ready' });
const lab = sshServer({ id: 'lab', name: 'lab', status: 'ready' });
const listed = (...servers: Listed['servers']): Listed => ({ configured: true, servers });
const names = (ssh: ComposerSsh) => ssh.choices.map(({ name }) => name);

/** The servers as Settings left them. */
async function listedInSettings(...servers: Listed['servers']) {
  vi.mocked(listSshServers).mockResolvedValueOnce(listed(...servers));
  const page = render(<SshServersSection />);
  await screen.findByText(servers[0].name);
  return page;
}

const never = new Promise<never>(() => undefined);

/** The menu of New task or of a chat, with its list open. */
function Menu({ use }: { use: () => ComposerSsh }) {
  const { choices, loading, saving, error, reload, toggle } = use();
  return (
    <>
      <button type="button" onClick={reload}>
        SSH
      </button>
      <SshSubmenu
        choices={choices}
        loading={loading}
        saving={saving}
        error={error}
        onToggle={({ id }, on) => toggle(id, on)}
        onRetry={reload}
      />
    </>
  );
}

beforeEach(() => void vi.resetAllMocks());
afterEach(() => {
  cleanup();
  clearAccountResources();
});

it('offers the servers Settings last showed, and drops one that has gone since', async () => {
  (await listedInSettings(gpu, lab)).unmount();
  const behind = deferred<Listed>();
  vi.mocked(listSshServers).mockReturnValueOnce(behind.promise);
  const { result } = renderHook(() => useComposerSsh());
  act(() => result.current.reload());
  expect(result.current.loading).toBe(false);
  expect(names(result.current)).toEqual(['gpu', 'lab']);
  act(() => result.current.toggle('gpu', true));
  expect(result.current.serverIds).toEqual(['gpu']);

  await act(async () => behind.resolve(listed(lab)));
  expect(names(result.current)).toEqual(['lab']);
  expect(result.current.serverIds).toEqual([]);
});

it('does not offer a server that was deleted in Settings', async () => {
  const page = await listedInSettings(gpu, lab);
  vi.mocked(deleteSshServer).mockResolvedValue(undefined);
  fireEvent.click(screen.getByRole('button', { name: 'Manage gpu' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(screen.queryByText('gpu')).not.toBeInTheDocument());
  page.unmount();

  vi.mocked(listSshServers).mockReturnValue(new Promise(() => undefined));
  const { result } = renderHook(() => useComposerSsh());
  act(() => result.current.reload());
  expect(names(result.current)).toEqual(['lab']);
});

it('offers no server when they cannot be read again, says so, and tries again', async () => {
  (await listedInSettings(gpu)).unmount();
  vi.mocked(listSshServers).mockRejectedValueOnce(new Error('The service is away.'));
  render(<Menu use={useComposerSsh} />);
  fireEvent.click(screen.getByRole('button', { name: 'SSH' }));
  expect(screen.getByRole('switch', { name: 'gpu' })).toBeInTheDocument();
  expect(await screen.findByRole('alert')).toHaveTextContent('The service is away.');
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();

  vi.mocked(listSshServers).mockResolvedValueOnce(listed(gpu, lab));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('switch', { name: 'lab' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

const binding = (id: string, enabled = true): SshBindingApi => ({
  server_id: id,
  name: id,
  status: 'ready',
  enabled,
});

it('has no switch in a chat whose servers could not be read again', async () => {
  vi.mocked(listSshServers).mockResolvedValue(listed(gpu, lab));
  vi.mocked(getSshThreadBindings).mockResolvedValueOnce([binding('gpu')]);
  render(<Menu use={() => useThreadComposerSsh('athr_1')} />);
  const open = screen.getByRole('button', { name: 'SSH' });
  fireEvent.click(open);
  expect(await screen.findByRole('switch', { name: 'gpu' })).toBeChecked();

  vi.mocked(getSshThreadBindings).mockRejectedValueOnce(new Error('The service is away.'));
  fireEvent.click(open);
  expect(await screen.findByRole('alert')).toHaveTextContent('The service is away.');
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
});

it.each([
  ['was long ago', null],
  ['failed', () => Promise.reject(new Error('Away.'))],
  ['is under way', () => never],
])('keeps what was turned on elsewhere when the last read %s', async (_name, readAgain) => {
  vi.mocked(listSshServers).mockResolvedValue(listed(gpu, lab));
  vi.mocked(getSshThreadBindings).mockResolvedValueOnce([binding('gpu')]);
  vi.mocked(replaceSshThreadBindings).mockResolvedValue([binding('gpu', false), binding('lab')]);
  const { result } = renderHook(() => useThreadComposerSsh('athr_1'));
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.count).toBe(1));
  if (readAgain) {
    vi.mocked(getSshThreadBindings).mockImplementationOnce(readAgain);
    await act(async () => result.current.reload());
  }

  // The chip of a server stays, and its button turns the server off.
  vi.mocked(getSshThreadBindings).mockResolvedValue([binding('gpu'), binding('lab')]);
  await act(async () => result.current.toggle('gpu', false));
  expect(replaceSshThreadBindings).toHaveBeenCalledExactlyOnceWith('athr_1', ['lab']);
  expect(result.current).toMatchObject({ count: 1, error: null, saving: false });
});

it('shows no switch in a chat before it knows which of them are on', async () => {
  (await listedInSettings(gpu)).unmount();
  vi.mocked(listSshServers).mockResolvedValue(listed(gpu));
  const bindings = deferred<SshBindingApi[]>();
  vi.mocked(getSshThreadBindings).mockReturnValueOnce(bindings.promise);
  const { result } = renderHook(() => useThreadComposerSsh('athr_1'));
  act(() => result.current.reload());
  await act(async () => undefined);
  expect(result.current).toMatchObject({ choices: [], loading: true });

  await act(async () => bindings.resolve([binding('gpu')]));
  expect(result.current).toMatchObject({
    choices: [{ id: 'gpu', selected: true }],
    loading: false,
  });
});
