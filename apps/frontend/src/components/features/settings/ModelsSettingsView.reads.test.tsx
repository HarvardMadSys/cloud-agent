// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import {
  addConnectionModel,
  listKeptModels,
  listModelConnections,
  type KeptModelOffer,
  type ModelConnectionList,
} from '@/lib/api/modelConnections';
import { getSubscriptionState } from '@/lib/api/subscriptionLogins';
import { agentConfig } from '@/test/connectionConfig';
import { held } from '@/test/heldRequest';
import { connectionList, modelConnection, readyModel } from '@/test/modelConnections';
import {
  announceModelConnectionsChanged,
  MODEL_CONNECTIONS_CHANGED,
} from '../agents/composer/modelConnectionEvents';
import { ModelsSettingsView } from './ModelsSettingsView';

vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));
vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));
let account: string | undefined = 'owner-1';
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => account,
}));

const config = agentConfig({ model_connections_enabled: true });
const mine = modelConnection({ relayed: true });
const offer: KeptModelOffer = {
  connection_id: mine.id,
  connection_name: mine.name,
  models: ['kept-b'],
  room: 15,
};

const card = (name = mine.name) => screen.queryByRole('article', { name });
const offered = () => screen.queryByRole('button', { name: 'Add kept-b' });

/** Opens the page, waits for everything on it, and leaves. */
async function visit() {
  const page = render(<ModelsSettingsView />);
  await screen.findByRole('button', { name: 'Add kept-b' });
  page.unmount();
}

/** The reads of the next visit, none of them answered. */
function holdReads() {
  const reads = {
    config: held<AgentConfigApi>(),
    connections: held<ModelConnectionList>(),
    kept: held<KeptModelOffer[]>(),
  };
  vi.mocked(getAgentConfig).mockReset().mockReturnValue(reads.config.promise);
  vi.mocked(listModelConnections).mockReset().mockReturnValue(reads.connections.promise);
  vi.mocked(listKeptModels).mockReset().mockReturnValue(reads.kept.promise);
  return reads;
}

beforeEach(() => {
  account = 'owner-1';
  localStorage.clear();
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config);
  vi.mocked(listModelConnections)
    .mockReset()
    .mockResolvedValue(connectionList([mine]));
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([offer]);
  vi.mocked(getSubscriptionState).mockReset().mockResolvedValue({ kept: [], snapshots: [] });
});
afterEach(cleanup);

describe('the first visit', () => {
  it('asks for everything at once, and draws the lists as they land', async () => {
    const reads = holdReads();
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
      snapshots: [],
    });
    render(<ModelsSettingsView />);

    expect(getAgentConfig).toHaveBeenCalledTimes(1);
    expect(listModelConnections).toHaveBeenCalledTimes(1);
    expect(listKeptModels).toHaveBeenCalledTimes(1);

    // In the reverse of the order they used to be asked for in.
    await reads.kept.answer([offer]);
    await reads.connections.answer(connectionList([mine]));
    expect(card()).not.toBeInTheDocument();
    await reads.config.answer(config);
    expect(await screen.findByRole('article', { name: mine.name })).toBeInTheDocument();
    expect(offered()).toBeInTheDocument();
    expect(listModelConnections).toHaveBeenCalledTimes(1);
    expect(listKeptModels).toHaveBeenCalledTimes(1);
  });

  it('says there are no connections only once told so, and draws nothing under the list until then', async () => {
    const reads = holdReads();
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
      snapshots: [],
    });
    render(<ModelsSettingsView />);
    await reads.config.answer(config);

    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    expect(screen.queryByText(/No personal connections yet/)).not.toBeInTheDocument();
    const kept = { name: 'Your subscriptions' };
    expect(screen.queryByRole('region', kept)).not.toBeInTheDocument();

    await reads.connections.answer(connectionList([]));
    expect(screen.getByText(/No personal connections yet/)).toBeInTheDocument();
    expect(screen.getByRole('region', kept)).toBeInTheDocument();
  });
});

it('goes on without offers when the first read of them fails, and has them after the next', async () => {
  const kept = { name: 'Your subscriptions' };
  const reads = holdReads();
  vi.mocked(getSubscriptionState).mockResolvedValue({
    kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
    snapshots: [],
  });
  render(<ModelsSettingsView />);
  await reads.config.answer(config);
  await reads.connections.answer(connectionList([mine]));
  expect(screen.queryByRole('region', kept)).not.toBeInTheDocument();
  await reads.kept.refuse(new Error('offline'));
  expect(screen.getByRole('region', kept)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(offered()).not.toBeInTheDocument();

  const again = holdReads();
  await act(async () => announceModelConnectionsChanged());
  await again.kept.answer([offer]);
  expect(offered()).toBeInTheDocument();
});

describe('a later visit', () => {
  it('shows the last lists at once and reads them again behind', async () => {
    await visit();
    const reads = holdReads();
    render(<ModelsSettingsView />);

    expect(card()).toBeInTheDocument();
    expect(offered()).toBeInTheDocument();
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument();
    expect(listModelConnections).toHaveBeenCalledTimes(1);
    expect(listKeptModels).toHaveBeenCalledTimes(1);

    const renamed = { ...mine, name: 'Renamed elsewhere', updated_at: '2026-10-29T00:00:00Z' };
    await reads.connections.answer(connectionList([renamed]));
    await reads.kept.answer([]);
    expect(card('Renamed elsewhere')).toBeInTheDocument();
    expect(card()).not.toBeInTheDocument();
    expect(offered()).not.toBeInTheDocument();
  });

  it('keeps the last list when it cannot be read again, and says so', async () => {
    await visit();
    const reads = holdReads();
    render(<ModelsSettingsView />);
    await reads.connections.refuse(new Error('offline'));
    expect(card()).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Could not load');
  });

  it('keeps the last offers, without a word, when they cannot be read again', async () => {
    await visit();
    const reads = holdReads();
    render(<ModelsSettingsView />);
    await reads.connections.answer(connectionList([mine]));
    await reads.kept.refuse(new Error('offline'));
    expect(offered()).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('starts from what was saved on the last one', async () => {
    vi.mocked(addConnectionModel).mockResolvedValue({
      ...mine,
      models: ['m1', 'kept-b'],
      model_status: [readyModel('m1'), readyModel('kept-b')],
      updated_at: '2026-10-29T00:00:00Z',
    });
    const page = render(<ModelsSettingsView />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add kept-b' }));
    await waitFor(() => expect(offered()).not.toBeInTheDocument());
    expect(card()).toHaveTextContent('kept-b');
    page.unmount();

    holdReads();
    render(<ModelsSettingsView />);
    expect(card()).toHaveTextContent('kept-b');
    expect(offered()).not.toBeInTheDocument();
  });

  it('shows no answer from before a connection changed', async () => {
    await visit();
    announceModelConnectionsChanged();
    holdReads();
    render(<ModelsSettingsView />);
    expect(card()).not.toBeInTheDocument();
    expect(offered()).not.toBeInTheDocument();
    expect(await screen.findByText('Loading…')).toBeInTheDocument();
  });

  it('shows nothing read for another account', async () => {
    await visit();
    account = 'owner-2';
    const reads = holdReads();
    const page = render(<ModelsSettingsView />);
    expect(card()).not.toBeInTheDocument();
    expect(offered()).not.toBeInTheDocument();

    // Nor does an account that changes while the page is open.
    await reads.config.answer(config);
    await reads.connections.answer(connectionList([mine]));
    expect(await screen.findByRole('article', { name: mine.name })).toBeInTheDocument();
    holdReads();
    account = 'owner-3';
    page.rerender(<ModelsSettingsView />);
    expect(card()).not.toBeInTheDocument();
    expect(listModelConnections).toHaveBeenCalledTimes(1);
  });

  it('shows nothing from before the session changed', async () => {
    await visit();
    clearAccountResources();
    holdReads();
    render(<ModelsSettingsView />);
    expect(card()).not.toBeInTheDocument();
  });
});

it('reads the lists again when a connection changes in another tab, past an answer already on its way', async () => {
  const before = holdReads();
  const page = render(<ModelsSettingsView />);
  await before.config.answer(config);

  const after = { ...holdReads() };
  act(() => {
    window.dispatchEvent(new StorageEvent('storage', { key: MODEL_CONNECTIONS_CHANGED }));
    before.connections.resolve(connectionList([mine]));
  });
  await waitFor(() => expect(listModelConnections).toHaveBeenCalledTimes(1));
  expect(listKeptModels).toHaveBeenCalledTimes(1);
  expect(card()).not.toBeInTheDocument();
  page.unmount();

  // Nor did it stay behind for the next visit.
  render(<ModelsSettingsView />);
  expect(card()).not.toBeInTheDocument();
  await after.connections.answer(connectionList([]));
  expect(await screen.findByText(/No personal connections yet/)).toBeInTheDocument();
});
