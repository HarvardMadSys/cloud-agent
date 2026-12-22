// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// Models the sign-in provider keeps for this service, offered on the card of
// the connection that can add them. The calls are mocked; the rest is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
  updateModelConnection: vi.fn(),
}));

function ready(model: string): api.ModelStatus {
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes: ['codex'],
    paths: [],
    protocols: {},
    checked_at: '2026-10-28T00:00:00Z',
    efforts: {},
    efforts_checked_at: null,
  };
}

const connection: api.ModelConnection = {
  id: 'mconn_01234567890123456789012345678901',
  name: 'Example Inference',
  base_url: 'https://models.example/v1',
  models: ['listed-a'],
  enabled: true,
  has_api_key: true,
  runtimes: ['codex'],
  model_status: [ready('listed-a')],
  created_at: '2026-10-27T00:00:00Z',
  updated_at: '2026-10-27T00:00:00Z',
  relayed: true,
};

const offer: api.KeptModelOffer = {
  connection_id: connection.id,
  connection_name: connection.name,
  models: ['kept-b', 'kept-c'],
  room: 15,
};

function renderSettings() {
  return render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

function card() {
  return screen.getByRole('article', { name: connection.name });
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([connection]));
  vi.mocked(api.listKeptModels).mockResolvedValue([offer]);
});
afterEach(cleanup);

describe('models the provider keeps for this service', () => {
  it('are offered on the connection that can add them, one click each', async () => {
    vi.mocked(api.addConnectionModel).mockResolvedValue({
      ...connection,
      models: ['listed-a', 'kept-b'],
      model_status: [ready('listed-a'), ready('kept-b')],
      updated_at: '2026-10-28T00:00:00Z',
    });
    renderSettings();

    const group = await screen.findByRole('group', {
      name: 'Also available on Example Inference',
    });
    // On the card of the connection that can add them.
    expect(card()).toContainElement(group);
    fireEvent.click(within(group).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() =>
      expect(api.addConnectionModel).toHaveBeenCalledWith(connection.id, 'kept-b'),
    );
    // The card is the saved connection's now: it lists the model, and the
    // model is no longer offered, while the other one still is.
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Add kept-b' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('button', { name: 'Add kept-c' })).toBeEnabled();
    expect(within(card()).getByText('kept-b')).toBeInTheDocument();
  });

  it('says why one was not added, and still offers it', async () => {
    vi.mocked(api.addConnectionModel).mockRejectedValue(
      new APIError(api.CHECK_LIMIT, 'Too many checks.', 429),
    );
    renderSettings();

    fireEvent.click(await screen.findByRole('button', { name: 'Add kept-b' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many verifications in the last hour. Nothing was added; try again later.',
    );
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
  });

  it('are not offered again once any connection lists them', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([
        connection,
        {
          ...connection,
          id: 'mconn_other',
          name: 'Elsewhere',
          base_url: 'https://other.example/v1',
          models: ['kept-b'],
          model_status: [ready('kept-b')],
        },
      ]),
    );
    renderSettings();

    expect(await screen.findByRole('button', { name: 'Add kept-c' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add kept-b' })).not.toBeInTheDocument();
  });

  it('are not asked about unless a connection could take one', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, relayed: false }]),
    );
    renderSettings();

    expect(await screen.findByText('Example Inference')).toBeInTheDocument();
    expect(api.listKeptModels).not.toHaveBeenCalled();
    expect(screen.queryByRole('group', { name: /Also available/ })).not.toBeInTheDocument();
  });

  it('are asked about as soon as a save makes a connection eligible', async () => {
    // Disabled, nothing is asked; the answer to Enable says it is relayed.
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, enabled: false }]),
    );
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      updated_at: '2026-10-28T00:00:00Z',
    });
    renderSettings();

    fireEvent.click(await screen.findByRole('button', { name: /^More actions for / }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Enable' }));

    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, { enabled: true }),
    );
    expect(
      await screen.findByRole('group', { name: 'Also available on Example Inference' }),
    ).toBeInTheDocument();
    // The connection list was not read again to learn it.
    expect(api.listModelConnections).toHaveBeenCalledTimes(1);
  });
});
