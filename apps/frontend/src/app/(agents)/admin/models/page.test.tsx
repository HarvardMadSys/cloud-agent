// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as api from '@/lib/api/adminOperatorModels';
import { loadDictionary } from '@/lib/i18n/translate';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { inTimeZone } from '@/test/timeZone';

import { openAbout } from '../aboutTestFixtures';
import AdminModelsPage from './page';
import {
  PRICED,
  PROVIDED_ID,
  priced,
  providedConnection,
  providedList,
  readyModel,
  refusal,
  refusedModel,
} from './modelsTestFixtures';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => ({ revision: 1, definitions: [], values: {} })),
}));
vi.mock('@/lib/api/adminOperatorModels', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminOperatorModels')>()),
  listOperatorModelConnections: vi.fn(),
  createOperatorModelConnection: vi.fn(),
  updateOperatorModelConnection: vi.fn(),
  refreshOperatorModels: vi.fn(),
  deleteOperatorModelConnection: vi.fn(),
  getOperatorModelUsage: vi.fn(),
  setOperatorModelNotes: vi.fn(),
}));

async function connection(name = 'House models') {
  return screen.findByRole('region', { name });
}

/** Opens a connection's menu, and chooses from it. */
async function choose(item: string, name = 'House models') {
  press(await screen.findByRole('button', { name: `Actions for ${name}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

const add = () => screen.getByRole('button', { name: 'Add connection' });

function type(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function fillNew() {
  type('Name', 'House models');
  type('Base URL', 'https://api.example.com/v1');
  type('API key', 'sk-deployment-key');
}

function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.listOperatorModelConnections).mockResolvedValue(providedList());
  vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [], truncated: false });
});
afterEach(cleanup);

describe('the list of connections', () => {
  it('shows each connection with its models, their listed prices and agents, and whether it is on', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList([
        providedConnection({
          enabled: true,
          prices: { 'house-fast': priced({ cache_read_price: 280_000 }) },
        }),
        providedConnection({ id: 'oconn_ffffffffffffffffffffffffffffffff', name: 'Spare' }),
      ]),
    );
    render(<AdminModelsPage />);
    const house = await connection();
    expect(screen.getByRole('heading', { level: 1, name: 'Models' })).toBeInTheDocument();
    expect(screen.queryByText(/No server can run provided models yet/)).not.toBeInTheDocument();
    expect(screen.queryByText(/switched off on this deployment/)).not.toBeInTheDocument();
    expect(house).toHaveTextContent('https://api.example.com/v1');
    expect(within(house).getByText('On')).toBeInTheDocument();
    const table = within(house).getByRole('table', { name: 'Models of House models' });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((header) => header.textContent),
    ).toEqual(['Model', 'Price per million, in / out', 'Agents', 'Recommended']);
    const fast = within(table).getByRole('row', { name: /house-fast/ });
    expect(within(fast).getByText('$2.80 / $11.20')).toBeInTheDocument();
    expect(within(fast).getByText('Claude Code, Codex')).toBeInTheDocument();
    const deep = within(table).getByRole('row', { name: /house-deep/ });
    expect(within(deep).getByText('No listed price')).toBeInTheDocument();
    fireEvent.click(within(fast).getByRole('button', { name: 'About house-fast' }));
    const about = screen.getByRole('dialog', { name: 'About house-fast' });
    expect(about).toHaveTextContent('Works with Claude Code, Codex');
    expect(about).toHaveTextContent(
      'Per million tokens: input $2.80, output $11.20 · cached input $0.28',
    );
    // The models are the key's: nothing here edits them, nor sets a budget or a default.
    expect(within(house).queryByRole('textbox')).toBeNull();
    expect(house).not.toHaveTextContent(/budget|Default for new users|in flight/i);
    expect(within(await connection('Spare')).getByText('Off')).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/sk-/);
  });

  it('says a model no agent can use is offered to nobody', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList([
        providedConnection({
          models: ['house-fast', 'house-embed'],
          model_status: [readyModel('house-fast'), refusedModel('house-embed', 'endpoint_missing')],
        }),
      ]),
    );
    render(<AdminModelsPage />);
    const row = within(await connection()).getByRole('row', { name: /house-embed/ });
    // Under the name for a phone, and in its own column.
    expect(within(row).getAllByText('No agents')).toHaveLength(2);
    expect(openAbout('house-embed')).toHaveTextContent(
      'No agent can use this model, so it is offered to nobody.',
    );
  });

  it('warns that no server can run provided models yet', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList(undefined, { relay_hosts: 0 }),
    );
    render(<AdminModelsPage />);
    await connection();
    expect(screen.getByText(/No server can run provided models yet/)).toHaveAttribute(
      'role',
      'alert',
    );
  });

  it('says when model connections are switched off, and offers nothing the server would refuse', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList([providedConnection(PRICED)], { feature_enabled: false }),
    );
    render(<AdminModelsPage />);
    expect(
      await screen.findByText(
        /Model connections are switched off on this deployment, so nothing here is offered to anyone/,
      ),
    ).toBeInTheDocument();
    expect(add()).toBeDisabled();
    fireEvent.click(await screen.findByRole('button', { name: 'Actions for House models' }));
    expect(screen.getByRole('menuitem', { name: 'Read models again' })).toBeDisabled();
    const turnOn = screen.getByRole('menuitem', { name: 'Turn on' });
    expect(turnOn).toBeDisabled();
    expect(turnOn).toHaveAccessibleDescription(
      'It cannot be turned on while model connections are switched off on this deployment.',
    );
  });

  it('reads the server’s refusal for the feature being off as that, not as lost admin access', async () => {
    // Switched off after this page was read: the server answers 403.
    vi.mocked(api.updateOperatorModelConnection).mockRejectedValue(
      refusal('model_connections_disabled', 'Model connections are switched off.', 403),
    );
    render(<AdminModelsPage />);
    await choose('Turn on');
    expect(await within(await connection()).findByRole('alert')).toHaveTextContent(
      'Model connections are switched off on this deployment. Switch them on before adding, verifying or turning on a connection.',
    );
  });

  describe('in New York', () => {
    inTimeZone('America/New_York');

    it('warns since when the provider has refused the stored key, in local time', async () => {
      const since = '2026-11-11T08:30:00Z';
      vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
        providedList([providedConnection({ key_refused_at: since })]),
      );
      render(<AdminModelsPage />);
      const alert = within(await connection()).getByText(
        'The provider has refused the stored API key since Nov 11, 2026, 3:30:00 AM EST. Requests on this connection fail until a working key is saved.',
      );
      expect(alert).toHaveAttribute('role', 'alert');
      expect(alert).toHaveAttribute(
        'title',
        expect.stringMatching(/\nNov 11, 2026, 8:30:00\sAM UTC$/),
      );
    });
  });

  it('offers a retry when the list cannot be read', async () => {
    vi.mocked(api.listOperatorModelConnections)
      .mockRejectedValueOnce(refusal('SERVER_ERROR', 'HTTP 500', 500))
      .mockResolvedValue(providedList());
    render(<AdminModelsPage />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Server error. Please try again in a moment');
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
    expect(await connection()).toBeInTheDocument();
    expect(screen.queryByText(/Server error/)).not.toBeInTheDocument();
  });

  it('closes the page when the server says admin access has ended', async () => {
    vi.mocked(api.listOperatorModelConnections).mockRejectedValue(
      refusal('forbidden', 'Admin access required.', 403),
    );
    render(<AdminModelsPage />);
    expect(
      await screen.findByRole('heading', { name: 'Admin access required' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add connection' })).toBeNull();
  });
});

describe('adding a connection', () => {
  beforeEach(() => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(providedList([]));
  });

  it('starts from none, asks only for a name, a Base URL and a key, and saves it switched off', async () => {
    const save = pending<api.OperatorModelConnection>();
    vi.mocked(api.createOperatorModelConnection).mockReturnValue(save.promise);
    render(<AdminModelsPage />);
    expect(await screen.findByText('No model connections yet.')).toBeInTheDocument();
    fireEvent.click(add());
    const form = screen.getByRole('dialog', { name: 'Add a model connection' });
    expect(within(form).getByLabelText('API key')).toHaveAttribute('type', 'password');
    expect(within(form).getByRole('button', { name: 'Check and add' })).toBeDisabled();
    expect(within(form).queryByLabelText('Model IDs')).toBeNull();
    expect(within(form).queryByRole('checkbox')).toBeNull();
    expect(within(form).getAllByRole('textbox')).toHaveLength(2);
    expect(form).toHaveTextContent(/may bill\. The connection starts off\./);

    fillNew();
    press(within(form).getByRole('button', { name: 'Check and add' }));

    // The save can take minutes: the form cannot be sent twice or cancelled.
    expect(
      await within(form).findByText(
        'Reading its models and checking each one, which can take up to four minutes. Keep this page open.',
      ),
    ).toBeInTheDocument();
    const busy = within(form).getByRole('button', { name: 'Verifying…' });
    expectWaiting(busy);
    expect(busy).toHaveAttribute('aria-busy', 'true');
    expect(within(form).getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(within(form).getByLabelText('Name')).toBeDisabled();
    expect(api.createOperatorModelConnection).toHaveBeenCalledExactlyOnceWith({
      name: 'House models',
      base_url: 'https://api.example.com/v1',
      api_key: 'sk-deployment-key',
    });

    save.resolve(providedConnection());
    const saved = await connection();
    expect(within(saved).getByText('Off')).toBeInTheDocument();
    expect(within(saved).getByText('house-fast')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(api.updateOperatorModelConnection).not.toHaveBeenCalled();
    expect(document.body).not.toHaveTextContent('sk-deployment-key');
  });

  it('refuses a form it can see is wrong, without calling the server', async () => {
    render(<AdminModelsPage />);
    await screen.findByText('No model connections yet.');
    fireEvent.click(add());
    fillNew();
    type('Base URL', 'http://api.example.com/v1');
    type('API key', 'sk with spaces');
    fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Check the highlighted fields, then try again.',
    );
    expect(screen.getByLabelText('Base URL')).toHaveAccessibleDescription(
      /Enter an HTTPS Base URL/,
    );
    expect(screen.getByLabelText('API key')).toBeInvalid();
    expect(api.createOperatorModelConnection).not.toHaveBeenCalled();
  });

  it('shows each model’s result when no model the key lists could be verified', async () => {
    vi.mocked(api.createOperatorModelConnection).mockRejectedValue(
      refusal('model_connection_verification_failed', 'No model could be verified.', 422, {
        models: [
          refusedModel('house-fast', 'auth'),
          refusedModel('house-deep', 'endpoint_missing'),
        ],
      }),
    );
    render(<AdminModelsPage />);
    await screen.findByText('No model connections yet.');
    fireEvent.click(add());
    fillNew();
    fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Not saved: no model the provider lists for this key could be verified for any agent.',
    );
    const form = screen.getByRole('dialog', { name: 'Add a model connection' });
    expect(within(form).getByText('house-fast')).toBeInTheDocument();
    expect(within(form).getAllByText('No agent could use this model.')).toHaveLength(2);
    expect(screen.getByLabelText('Name')).toHaveValue('House models');
    expect(screen.getByLabelText('API key')).toHaveValue('sk-deployment-key');
    expect(screen.queryByRole('region', { name: 'House models' })).not.toBeInTheDocument();
    type('Name', 'House models 2');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(within(form).queryByText('house-fast')).toBeNull();
  });

  it('marks the fields the server named, and says plainly a taken name, a timeout, or a key’s model list that cannot be read, is empty or is too long', async () => {
    vi.mocked(api.createOperatorModelConnection)
      .mockRejectedValueOnce(
        refusal('invalid_model_connection', 'Check the fields.', 422, {
          fields: ['base_url', 'api_key'],
        }),
      )
      .mockRejectedValueOnce(refusal('operator_model_connection_name_taken', 'Taken.', 409))
      .mockRejectedValueOnce(refusal('TIMEOUT_ERROR', 'HTTP 504', 504))
      .mockRejectedValueOnce(refusal('operator_model_listing_failed', 'Could not read.', 422))
      .mockRejectedValueOnce(refusal('operator_model_listing_empty', 'None.', 422))
      .mockRejectedValueOnce(refusal('operator_model_listing_too_long', 'Too many.', 422));
    render(<AdminModelsPage />);
    await screen.findByText('No model connections yet.');
    fireEvent.click(add());
    fillNew();
    const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));

    submit();
    expect(await screen.findByRole('alert')).toHaveTextContent('Check the highlighted fields');
    expect(screen.getByLabelText('Base URL')).toBeInvalid();
    expect(screen.getByLabelText('API key')).toBeInvalid();
    submit();
    expect(
      await screen.findByText('Another connection already has this name.'),
    ).toBeInTheDocument();
    submit();
    expect(
      await screen.findByText('Verification took too long. Nothing was saved; try again later.'),
    ).toBeInTheDocument();
    submit();
    expect(
      await screen.findByText(/The provider’s model list could not be read with this key/),
    ).toBeInTheDocument();
    submit();
    expect(
      await screen.findByText('The provider lists no model for this key.'),
    ).toBeInTheDocument();
    submit();
    expect(
      await screen.findByText(/Limit the key at the provider to the models this deployment/),
    ).toBeInTheDocument();
    expect(api.createOperatorModelConnection).toHaveBeenCalledTimes(6);
  });
});

describe('editing a connection', () => {
  const saved = providedConnection(PRICED);
  beforeEach(() => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(providedList([saved]));
  });

  async function openEditor() {
    render(<AdminModelsPage />);
    await choose('Edit');
    return screen.getByRole('dialog', { name: 'Edit House models' });
  }

  it('starts from the saved values, never the key, and sends only what changed', async () => {
    vi.mocked(api.updateOperatorModelConnection).mockResolvedValue({ ...saved, name: 'Renamed' });
    const form = await openEditor();
    expect(within(form).getByLabelText('Name')).toHaveValue('House models');
    expect(within(form).getByLabelText('API key')).toHaveValue('');
    expect(within(form).getByLabelText('API key')).toHaveAttribute(
      'placeholder',
      'Leave blank to keep the saved key',
    );
    type('Name', 'Renamed');
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
        name: 'Renamed',
      }),
    );
    expect(await connection('Renamed')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('sends only what was changed here when the list was read again behind the form', async () => {
    render(<AdminModelsPage />);
    await connection();
    cleanup();
    const reading = pending<ReturnType<typeof providedList>>();
    vi.mocked(api.listOperatorModelConnections).mockReturnValueOnce(reading.promise);
    vi.mocked(api.updateOperatorModelConnection).mockResolvedValue({ ...saved, name: 'Mine' });
    const form = await openEditor();
    await act(async () =>
      reading.resolve(
        providedList([providedConnection({ base_url: 'https://moved.example.com/v1' })]),
      ),
    );
    type('Name', 'Mine');
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
        name: 'Mine',
      }),
    );
  });

  it('reads the models again for a new key, and shows what the provider lists now', async () => {
    vi.mocked(api.updateOperatorModelConnection).mockResolvedValue(
      providedConnection({ models: ['house-new'] }),
    );
    const form = await openEditor();
    type('API key', 'sk-rotated');
    fireEvent.click(within(form).getByRole('button', { name: 'Verify and save' }));
    await waitFor(() =>
      expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
        api_key: 'sk-rotated',
      }),
    );
    expect(await within(await connection()).findByText('house-new')).toBeInTheDocument();
  });

  it('asks for the key again before it saves a new Base URL', async () => {
    vi.mocked(api.updateOperatorModelConnection).mockResolvedValue(
      providedConnection({ base_url: 'https://other.example.com/v1' }),
    );
    const form = await openEditor();
    const key = within(form).getByLabelText('API key');
    expect(key).not.toBeRequired();
    type('Base URL', 'https://other.example.com/v1');
    expect(key).toBeRequired();
    expect(key).not.toHaveAttribute('placeholder');
    expect(key).toHaveAccessibleDescription('Enter the API key again for the new Base URL.');
    const save = within(form).getByRole('button', { name: 'Verify and save' });
    expect(save).toBeDisabled();
    type('API key', 'sk-deployment-key');
    expectReady(save);
    fireEvent.click(save);
    await waitFor(() =>
      expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
        base_url: 'https://other.example.com/v1',
        api_key: 'sk-deployment-key',
      }),
    );
  });

  it('marks the key field when the server asks for the key', async () => {
    vi.mocked(api.updateOperatorModelConnection).mockRejectedValue(
      refusal('operator_model_connection_key_required', 'Enter the API key.', 422),
    );
    const form = await openEditor();
    type('Name', 'Renamed');
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /^Enter the API key again to save a changed Base URL/,
    );
    const key = within(form).getByLabelText('API key');
    expect(key).toBeInvalid();
    expect(key).toHaveAccessibleDescription(/Enter the API key again for the new Base URL\./);
  });

  it('sends nothing when it is saved unchanged', async () => {
    const form = await openEditor();
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.updateOperatorModelConnection).not.toHaveBeenCalled();
  });
});

describe('reading the models again', () => {
  it('follows the key’s listing with the stored key, saying it works meanwhile', async () => {
    const change = pending<api.OperatorModelConnection>();
    vi.mocked(api.refreshOperatorModels).mockReturnValue(change.promise);
    render(<AdminModelsPage />);
    await choose('Read models again');
    const house = await connection();
    expect(await within(house).findByText('Reading its models…')).toBeInTheDocument();
    const menu = within(house).getByRole('button', { name: 'Actions for House models' });
    expectWaiting(menu);
    expect(screen.queryByRole('menu')).toBeNull();
    expect(api.refreshOperatorModels).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID);
    change.resolve(
      providedConnection({
        models: ['house-fast', 'house-new'],
        prices: { 'house-new': priced({ input_price: 150_000, output_price: 600_000 }) },
      }),
    );
    expect(await within(house).findByText('house-new')).toBeInTheDocument();
    expect(within(house).getByText('$0.15 / $0.60')).toBeInTheDocument();
    expect(within(house).queryByText('house-deep')).toBeNull();
    expectReady(menu);
  });

  it('keeps the connection as it was, and says why, when the listing cannot be read', async () => {
    vi.mocked(api.refreshOperatorModels).mockRejectedValue(
      refusal('operator_model_listing_empty', 'None.', 422),
    );
    render(<AdminModelsPage />);
    await choose('Read models again');
    const house = await connection();
    expect(await within(house).findByRole('alert')).toHaveTextContent(
      'The provider lists no model for this key.',
    );
    expect(within(house).getByText('house-deep')).toBeInTheDocument();
  });
});

describe('turning on, turning off and deleting', () => {
  it('is turned on at once: nothing has to be chosen first', async () => {
    const change = pending<api.OperatorModelConnection>();
    vi.mocked(api.updateOperatorModelConnection).mockReturnValue(change.promise);
    render(<AdminModelsPage />);
    await choose('Turn on');
    const house = await connection();
    expect(await within(house).findByText('Working…')).toBeInTheDocument();
    expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      enabled: true,
    });
    change.resolve({ ...providedConnection(), enabled: true });
    expect(await within(house).findByText('On')).toBeInTheDocument();
    expect(within(house).queryByText('Working…')).not.toBeInTheDocument();
  });

  it('asks before turning off, because it stops work for every account', async () => {
    const on = providedConnection({ enabled: true, ...PRICED });
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(providedList([on]));
    vi.mocked(api.updateOperatorModelConnection).mockResolvedValue({ ...on, enabled: false });
    render(<AdminModelsPage />);
    await choose('Turn off');
    const confirm = screen.getByRole('dialog', { name: 'Turn off House models?' });
    expect(confirm).toHaveTextContent('Agent processes running on it stop for every account');
    fireEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(api.updateOperatorModelConnection).not.toHaveBeenCalled();

    await choose('Turn off');
    const off = within(screen.getByRole('dialog')).getByRole('button', { name: 'Turn off' });
    expect(off).toHaveClass('ui-button-danger');
    fireEvent.click(off);
    expect(await within(await connection()).findByText('Off')).toBeInTheDocument();
    expect(api.updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      enabled: false,
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('deletes only after confirmation', async () => {
    vi.mocked(api.deleteOperatorModelConnection).mockResolvedValue();
    render(<AdminModelsPage />);
    await choose('Delete');
    const confirm = screen.getByRole('dialog', { name: 'Delete House models?' });
    expect(confirm).toHaveTextContent('This does not revoke the key at the provider.');
    expect(api.deleteOperatorModelConnection).not.toHaveBeenCalled();
    const remove = within(confirm).getByRole('button', { name: 'Delete' });
    expect(remove).toHaveClass('ui-button-danger');
    fireEvent.click(remove);
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'House models' })).not.toBeInTheDocument(),
    );
    expect(api.deleteOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID);
    expect(screen.getByText('No model connections yet.')).toBeInTheDocument();
    // What had the focus went with the connection.
    expect(screen.getByRole('heading', { level: 1, name: 'Models' })).toHaveFocus();
  });

  it('keeps the connection, and says why, when the delete is refused', async () => {
    vi.mocked(api.deleteOperatorModelConnection).mockRejectedValue(
      refusal('operator_model_connection_busy', 'Turns are still running on it.', 409),
    );
    render(<AdminModelsPage />);
    await choose('Delete');
    const confirm = screen.getByRole('dialog');
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
    expect(await within(confirm).findByRole('alert')).toHaveTextContent(
      'Turns are still running on it.',
    );
    expect(await connection()).toBeInTheDocument();
  });
});

describe('through a change of language', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  function renderSwitchable() {
    return render(
      <LocaleProvider>
        <LanguageMenu />
        <AdminModelsPage />
      </LocaleProvider>,
    );
  }

  it('changes language in place, without reading the list again', async () => {
    renderSwitchable();
    const house = await connection();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(api.listOperatorModelConnections).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('heading', { level: 1, name: '模型' })).toBeInTheDocument();
    expect(house).toBeInTheDocument();
  });

  it("keeps the service's words as sent", async () => {
    vi.mocked(api.listOperatorModelConnections).mockRejectedValue(
      refusal('provided_unavailable', 'The relay is down.', 503),
    );
    renderSwitchable();
    expect(await screen.findByRole('alert')).toHaveTextContent('The relay is down.');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(api.listOperatorModelConnections).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent('The relay is down.');
  });
});
