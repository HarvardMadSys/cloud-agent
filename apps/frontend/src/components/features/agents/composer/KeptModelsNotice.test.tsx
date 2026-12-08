// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfigApi } from '@/lib/api/agents';
import {
  addConnectionModel,
  listKeptModels,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';

import { DISMISSED_KEPT_MODELS, KeptModelsNotice } from './KeptModelsNotice';
import {
  announceModelConnectionsChanged,
  MODEL_CONNECTIONS_CHANGED,
} from './modelConnectionEvents';

vi.mock('@/lib/api/modelConnections', () => ({
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));

const OFFER: KeptModelOffer = {
  connection_id: 'mconn_1',
  connection_name: 'Example Inference',
  models: ['kept-b', 'kept-c'],
  room: 14,
};

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['codex'],
    github_connected: true,
    github_install_url: null,
    model_connections_enabled: true,
    model_connections: [],
    kept_models: true,
    ...overrides,
  });
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([OFFER]);
  vi.mocked(addConnectionModel)
    .mockReset()
    .mockResolvedValue({ id: 'mconn_1' } as ModelConnection);
});

afterEach(cleanup);

describe('KeptModelsNotice', () => {
  it('offers the new models where tasks start', async () => {
    render(<KeptModelsNotice config={config()} />);
    const notice = await screen.findByRole('region', { name: 'New models are available' });
    // Its title says what these are: one connection's models get no title of their own.
    expect(within(notice).getByRole('group', { name: 'Example Inference' })).toHaveTextContent(
      'Your provider keeps these models for this service.',
    );
    expect(notice).not.toHaveTextContent('Also available');
    expect(notice).not.toHaveTextContent('Example Inference');
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
    expect(screen.getByRole('link', { name: 'Open model settings' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
  });

  it('names each connection when it offers models for more than one', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([
      OFFER,
      {
        connection_id: 'mconn_2',
        connection_name: 'Second Inference',
        models: ['kept-b'],
        room: 14,
      },
    ]);
    render(<KeptModelsNotice config={config()} />);

    const second = await screen.findByRole('group', { name: 'Second Inference' });
    expect(second).toHaveTextContent('Second Inference');
    expect(screen.getByRole('group', { name: 'Example Inference' })).toHaveTextContent(
      'Example Inference',
    );
    expect(screen.getByRole('region')).not.toHaveTextContent('Also available');

    fireEvent.click(within(second).getByRole('button', { name: 'Add kept-b' }));
    await waitFor(() => expect(addConnectionModel).toHaveBeenCalledWith('mconn_2', 'kept-b'));
  });

  it('adds one to the connection and tells the composer to read its models again', async () => {
    const changed = vi.fn();
    window.addEventListener(MODEL_CONNECTIONS_CHANGED, changed);
    render(<KeptModelsNotice config={config()} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(addConnectionModel).toHaveBeenCalledWith('mconn_1', 'kept-b'));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    window.removeEventListener(MODEL_CONNECTIONS_CHANGED, changed);
  });

  it('sets the shown models aside in this browser, and still shows a newer one', async () => {
    const { unmount } = render(<KeptModelsNotice config={config()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));

    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(DISMISSED_KEPT_MODELS) ?? '[]')).toEqual([
      'kept-b',
      'kept-c',
    ]);

    unmount();
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-b', 'kept-c', 'kept-d'] },
    ]);
    render(<KeptModelsNotice config={config()} />);
    expect(await screen.findByRole('button', { name: 'Add kept-d' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add kept-b' })).not.toBeInTheDocument();
  });

  it.each([
    ['the deployment has turned connections off', { model_connections_enabled: false }],
    ['no connection of the owner\u2019s could take one', { kept_models: false }],
    ['the server does not say', { kept_models: undefined }],
  ])('reads nothing while %s', (_, overrides) => {
    const { container } = render(<KeptModelsNotice config={config(overrides)} />);
    expect(container).toBeEmptyDOMElement();
    expect(listKeptModels).not.toHaveBeenCalled();
  });

  it('says nothing when there is nothing to offer, or the offer cannot be read', async () => {
    vi.mocked(listKeptModels).mockRejectedValueOnce(new Error('offline'));
    const { container } = render(<KeptModelsNotice config={config()} />);
    await waitFor(() => expect(listKeptModels).toHaveBeenCalledTimes(1));
    expect(container).toBeEmptyDOMElement();

    // A change to the owner's connections reads it again.
    vi.mocked(listKeptModels).mockResolvedValue([]);
    act(() => announceModelConnectionsChanged());
    await waitFor(() => expect(listKeptModels).toHaveBeenCalledTimes(2));
    expect(container).toBeEmptyDOMElement();
  });
});
