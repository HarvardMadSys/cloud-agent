// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { listKeptModels, type KeptModelOffer } from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';
import { held } from '@/test/heldRequest';
import { announceModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { useNewModels } from './useNewModels';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/modelConnections', async (original) => ({
  ...(await original<object>()),
  listKeptModels: vi.fn(),
}));

const CONFIG = agentConfig({ model_connections_enabled: true, kept_models: true });
const offer = (...models: string[]): KeptModelOffer[] => [
  { connection_id: 'mconn_1', connection_name: 'Example', models, room: 9 },
];

/** The next read, to be answered when the test chooses. */
function nextRead() {
  const read = held<KeptModelOffer[]>();
  vi.mocked(listKeptModels).mockReturnValueOnce(read.promise);
  return read;
}
function open(hidden = false) {
  const view = renderHook((of: { hidden: boolean }) => useNewModels(CONFIG, of.hidden), {
    initialProps: { hidden },
  });
  return { ...view, models: () => view.result.current.offers.flatMap((item) => item.models) };
}

beforeEach(() => {
  clearAccountResources();
  localStorage.clear();
  session.account = 'alice';
  vi.mocked(listKeptModels).mockReturnValue(new Promise(() => undefined));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('lists what was read, and keeps it when a change elsewhere cannot be read', async () => {
  const first = nextRead();
  const view = open();
  expect(view.models()).toEqual([]);
  await first.answer(offer('a'));
  expect(view.models()).toEqual(['a']);
  const second = nextRead();
  await act(async () => announceModelConnectionsChanged());
  await second.refuse(new Error('offline'));
  expect(view.models()).toEqual(['a']);
});

it('shows the read after a change, not the one that was out', async () => {
  const [before, after] = [nextRead(), nextRead()];
  const view = open();
  await act(async () => announceModelConnectionsChanged());
  expect(listKeptModels).toHaveBeenCalledTimes(2);
  await after.answer(offer('b'));
  await before.answer(offer('a'));
  expect(view.models()).toEqual(['b']);
});

it('reads nothing and lists nothing while hidden', async () => {
  const view = open(true);
  await act(async () => announceModelConnectionsChanged());
  expect(listKeptModels).not.toHaveBeenCalled();
  const read = nextRead();
  view.rerender({ hidden: false });
  await read.answer(offer('a'));
  expect(view.models()).toEqual(['a']);
  view.rerender({ hidden: true });
  expect(view.models()).toEqual([]);
});

it('lists nothing of an account once another has signed in', async () => {
  const read = nextRead();
  const view = open();
  await read.answer(offer('a'));
  session.account = 'bob';
  view.rerender({ hidden: false });
  expect(view.models()).toEqual([]);
});

it('opens with the models as last read, unless a connection has changed since', async () => {
  const read = nextRead();
  const first = open();
  await read.answer(offer('a'));
  first.unmount();
  const second = open();
  expect(second.models()).toEqual(['a']);
  second.unmount();
  act(() => announceModelConnectionsChanged());
  expect(open().models()).toEqual([]);
});
