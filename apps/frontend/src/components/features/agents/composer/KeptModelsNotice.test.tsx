// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfigApi } from '@/lib/api/agents';
import {
  addConnectionModel,
  listKeptModels,
  type KeptModelOffer,
} from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';

import { DISMISSED_KEPT_MODELS } from '@/components/features/settings/newModels';

import { KeptModelsNotice } from './KeptModelsNotice';
import { announceModelConnectionsChanged } from './modelConnectionEvents';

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

/** The line's button, by what it says. */
const review = (count: string) =>
  screen.findByRole('button', { name: new RegExp(`^${count} available\\s+Review$`) });

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([OFFER]);
  vi.mocked(addConnectionModel).mockReset();
});

afterEach(cleanup);

describe('KeptModelsNotice', () => {
  it('counts the new models in one line that opens a list of them', async () => {
    const { container } = render(<KeptModelsNotice config={config()} />);

    const line = await review('2 new models');
    expect(line).toHaveAttribute('aria-haspopup', 'dialog');
    expect(line).toHaveAttribute('aria-expanded', 'false');
    // One line until it is opened: no Add, and what adding costs is said in the list.
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /^Add / })).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent('hourly checks');
    expect(container).not.toHaveTextContent('Example Inference');
    expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument();
    expect(addConnectionModel).not.toHaveBeenCalled();
  });

  it('counts a model offered for two connections once, and says one model in the singular', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-b'] },
      {
        ...OFFER,
        connection_id: 'mconn_2',
        connection_name: 'Second Inference',
        models: ['kept-b'],
      },
    ]);
    render(<KeptModelsNotice config={config()} />);

    expect(await review('1 new model')).toBeInTheDocument();
  });

  it('sets the counted models aside in this browser, and still shows a newer one', async () => {
    const { unmount } = render(<KeptModelsNotice config={config()} />);
    await review('2 new models');
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));

    expect(screen.queryByRole('button', { name: /new models? available/ })).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(DISMISSED_KEPT_MODELS) ?? '[]')).toEqual([
      'kept-b',
      'kept-c',
    ]);

    unmount();
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-b', 'kept-c', 'kept-d'] },
    ]);
    render(<KeptModelsNotice config={config()} />);
    expect(await review('1 new model')).toBeInTheDocument();
  });

  it.each([
    ['the deployment has turned connections off', { model_connections_enabled: false }, false],
    ['no connection of the owner\u2019s could take one', { kept_models: false }, false],
    ['the agent runs on its owner\u2019s own plan', {}, true],
  ])('reads nothing while %s', (_, overrides, hidden) => {
    const { container } = render(<KeptModelsNotice config={config(overrides)} hidden={hidden} />);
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
