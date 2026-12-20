// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// The calls are mocked; the error helpers and the vocabulary are the real ones.
vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  createModelConnection: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  discoverModels: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
}));

const EVERY = ['claude-code', 'codex', 'kilo', 'opencode', 'pi'];
const AGENT_NAMES = 'Claude Code, Codex, Kilo Code, OpenCode, pi';

/** Chat Completions verified for `model`; Codex and Claude Code translated. */
function ready(model: string, runtimes = EVERY): api.ModelStatus {
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes,
    paths: [
      {
        runtime: 'codex',
        mode: 'translated',
        client_protocol: 'responses',
        upstream_protocol: 'chat_completions',
      },
      {
        runtime: 'opencode',
        mode: 'direct',
        client_protocol: 'chat_completions',
        upstream_protocol: 'chat_completions',
      },
    ],
    protocols: {
      chat_completions: {
        status: 'supported',
        category: 'supported',
        message: '',
        http_status: null,
      },
      responses: {
        status: 'unsupported',
        category: 'endpoint_missing',
        message: 'The provider has no such endpoint.',
        http_status: 404,
      },
    },
    checked_at: '2026-10-28T00:00:00Z',
    efforts: {},
    efforts_checked_at: null,
    agent_efforts: offered(runtimes, null),
  };
}

/** What each of `runtimes` is offered: `levels`, else unknown (never read). */
function offered(runtimes: string[], levels: string[] | null): api.ModelStatus['agent_efforts'] {
  const offer = levels
    ? { status: 'supported' as const, levels, reason: '' }
    : { status: 'unknown' as const, levels: [], reason: 'not_read' };
  return Object.fromEntries(runtimes.map((runtime) => [runtime, offer]));
}

function refused(
  model: string,
  message = 'The model did not call the tool.',
  category = 'no_tool_call',
): api.ModelStatus {
  return {
    ...ready(model),
    status: 'unsupported',
    category,
    message,
    runtimes: [],
    paths: [],
    agent_efforts: {},
  };
}

function refusal(...models: api.ModelStatus[]) {
  return new APIError(api.VERIFICATION_FAILED, 'Nothing was saved.', 422, { models });
}

const connection: api.ModelConnection = {
  id: 'mconn_01234567890123456789012345678901',
  name: 'My provider',
  base_url: 'https://api.example.com/custom/v1',
  models: ['shared-model', 'another-model'],
  enabled: true,
  has_api_key: true,
  runtimes: EVERY,
  model_status: [ready('shared-model'), ready('another-model')],
  created_at: '2026-10-27T00:00:00Z',
  updated_at: '2026-10-27T00:00:00Z',
};

function renderSettings(locale: 'en' | 'zh-CN' = 'en') {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  return render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

function region() {
  return screen.getByRole('region', { name: /Personal model connections|个人模型连接/ });
}

/** Opens the card's Details, where its reasoning levels and their refresh are. */
async function details(name: RegExp = /^(Details|详情)$/) {
  const toggle = await within(region()).findByRole('button', { name });
  if (toggle.getAttribute('aria-expanded') !== 'true') fireEvent.click(toggle);
  return within(region()).getByRole('group', { name });
}

/** Refresh reasoning levels, under the card's Details. */
async function refreshButton(name = 'Refresh reasoning levels') {
  return within(await details()).getByRole('button', { name });
}

/** Chooses Delete from the card's More menu, which opens its confirmation. */
function chooseDelete(card: HTMLElement = region()) {
  fireEvent.click(within(card).getByRole('button', { name: /^More actions for / }));
  fireEvent.click(within(card).getByRole('menuitem', { name: 'Delete' }));
}

function fillNew(models: string[]) {
  fireEvent.change(screen.getByLabelText('Connection name'), {
    target: { value: 'Second provider' },
  });
  fireEvent.change(screen.getByLabelText('Base URL'), {
    target: { value: 'https://api.example.com/custom/v1' },
  });
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'private-provider-key' } });
  const input = screen.getByLabelText('Model IDs');
  models.forEach((model, index) => {
    fireEvent.change(input, { target: { value: model } });
    // The last one stays typed: it counts when the form is saved.
    if (index < models.length - 1) fireEvent.keyDown(input, { key: 'Enter' });
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([connection]));
});
afterEach(cleanup);

describe('adding a connection', () => {
  it('asks for a name, Base URL, key and model IDs only, with one primary action', async () => {
    vi.mocked(api.createModelConnection).mockResolvedValue({
      ...connection,
      id: 'new',
      name: 'Second provider',
    });
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    const form = region().querySelector('form')!;
    // No protocol control, radio, checkbox or multi-line box anywhere.
    expect(within(form).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(within(form).queryByRole('radio')).not.toBeInTheDocument();
    expect(form.querySelector('textarea, select, datalist')).toBeNull();
    expect(form).not.toHaveTextContent(/Chat Completions|Responses|Anthropic Messages|Advanced/);
    expect(screen.getByLabelText('API key')).toHaveAttribute('type', 'password');
    // Key visibility precedes the model actions, the one primary action and Cancel.
    expect(
      within(form)
        .getAllByRole('button')
        .filter((button) => button.getAttribute('type') !== null)
        .map((button) => button.getAttribute('aria-label') ?? button.textContent),
    ).toEqual(['Show API key', 'Add', 'Load models from provider', 'Verify and save', 'Cancel']);
    expect(form.querySelectorAll('.ui-button-primary')).toHaveLength(1);
    expect(within(form).getByRole('button', { name: 'Load models from provider' })).toBeDisabled();
    expect(within(form).getByText(/may bill/)).toBeVisible();

    fillNew(['shared-model', 'shared-model', 'another-model']);
    expect(within(form).getByRole('list', { name: 'Models to save' })).toHaveTextContent(
      'shared-model',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
    await waitFor(() =>
      expect(api.createModelConnection).toHaveBeenCalledWith({
        name: 'Second provider',
        base_url: connection.base_url,
        api_key: 'private-provider-key',
        models: ['shared-model', 'another-model'],
      }),
    );
    const card = await screen.findByRole('article', { name: 'Second provider' });
    expect(within(card).getAllByText(`Works with ${AGENT_NAMES}`)).toHaveLength(2);
    expect(screen.queryByLabelText('API key')).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue('private-provider-key')).not.toBeInTheDocument();
  });

  it('keeps every input after a refused verification, marks the model and adds no card', async () => {
    vi.mocked(api.createModelConnection).mockRejectedValue(
      refusal(ready('good-model'), refused('bad-model')),
    );
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    fillNew(['good-model', 'bad-model']);
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/Not saved/);
    expect(screen.getByLabelText('Connection name')).toHaveValue('Second provider');
    expect(screen.getByLabelText('Base URL')).toHaveValue('https://api.example.com/custom/v1');
    expect(screen.getByLabelText('API key')).toHaveValue('private-provider-key');
    const chips = screen.getByRole('list', { name: 'Models to save' });
    expect(chips).toHaveTextContent(
      'Not usable: The model did not call the offered tool exactly once.',
    );
    expect(chips).toHaveTextContent(`Works with ${AGENT_NAMES}`);
    expect(screen.queryByRole('article', { name: 'Second provider' })).not.toBeInTheDocument();

    // Removing the refused model clears the stale results; retrying saves the rest.
    vi.mocked(api.createModelConnection).mockResolvedValue({
      ...connection,
      id: 'new',
      name: 'Second provider',
      models: ['good-model'],
      model_status: [ready('good-model')],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove bad-model' }));
    expect(chips).not.toHaveTextContent('Not usable');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
    await waitFor(() =>
      expect(api.createModelConnection).toHaveBeenLastCalledWith(
        expect.objectContaining({ models: ['good-model'], api_key: 'private-provider-key' }),
      ),
    );
    expect(await screen.findByRole('article', { name: 'Second provider' })).toBeVisible();
  });

  it.each([
    ['model_connection_check_limit', 429, /Too many verifications/],
    ['model_connection_name_taken', 409, /already have a connection/],
  ])('says why %s refused it and keeps the form', async (code, status, message) => {
    vi.mocked(api.createModelConnection).mockRejectedValue(
      new APIError(code, 'upstream echoed private-provider-key', status),
    );
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    fillNew(['m1']);
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByText(/upstream echoed/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('API key')).toHaveValue('private-provider-key');
  });

  it('names the model another of the owner’s connections already lists', async () => {
    vi.mocked(api.createModelConnection).mockRejectedValue(
      new APIError('model_connection_model_taken', 'raw', 409, {
        taken: { model: 'm1', connection: 'Work key' },
      }),
    );
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    fillNew(['m1']);
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'm1 is already on your connection Work key.',
    );
    expect(screen.getByLabelText('API key')).toHaveValue('private-provider-key');
  });

  it('adds model IDs from the keyboard and caps them at the server limit', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([], { max_models: 2 }));
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    const input = screen.getByLabelText('Model IDs');
    const longId = `provider/${'very-long-model-name-'.repeat(8)}v1`;
    fireEvent.change(input, { target: { value: longId } });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.change(input, { target: { value: 'second' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByRole('list', { name: 'Models to save' })).toHaveTextContent(longId);
    expect(input).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: `Remove ${longId}` }));
    expect(input).toBeEnabled();
  });
});

describe('editing a connection', () => {
  it('saves a rename alone without verifying, so the key and processes stay', async () => {
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      name: 'Renamed',
      updated_at: 'later',
    });
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    expect(screen.getByLabelText('API key')).toHaveValue('');
    expect(screen.getByLabelText('API key')).not.toBeRequired();
    fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: 'Renamed' } });
    // The same address typed with a trailing slash is not a change either.
    fireEvent.change(screen.getByLabelText('Base URL'), {
      target: { value: `${connection.base_url}/` },
    });
    expect(screen.getByLabelText('API key')).not.toBeRequired();
    expect(screen.queryByText(/may bill/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, { name: 'Renamed' }),
    );
    expect(await screen.findByRole('article', { name: 'Renamed' })).toBeVisible();
  });

  it('takes focus when the form opens and gives it back to what opened it', async () => {
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      name: 'Renamed',
      updated_at: 'later',
    });
    renderSettings();
    // Add connection goes away while the form is open: focus moves into it,
    // and back to Add connection when it is cancelled.
    fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
    expect(screen.getByLabelText('Connection name')).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Add connection' })).toHaveFocus(),
    );

    // Edit is disabled while the form is open; once the edit is saved, focus
    // is on Edit again, on the card drawn for the saved version.
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    expect(screen.getByLabelText('Connection name')).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: 'Renamed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const card = await screen.findByRole('article', { name: 'Renamed' });
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Edit' })).toHaveFocus());
  });

  it('saves nothing when nothing changed, and removing a model needs no verification', async () => {
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByLabelText('API key')).not.toBeInTheDocument());
    expect(api.updateModelConnection).not.toHaveBeenCalled();

    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      models: ['shared-model'],
      model_status: [ready('shared-model')],
      updated_at: 'later',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Remove another-model' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, {
        models: ['shared-model'],
      }),
    );
  });

  it('verifies a new key before saving it, and a refusal keeps the old card as it was', async () => {
    vi.mocked(api.updateModelConnection).mockRejectedValue(
      refusal(
        refused('shared-model', 'The provider refused the key.', 'auth'),
        ready('another-model'),
      ),
    );
    renderSettings();
    const card = await screen.findByRole('article', { name: connection.name });
    fireEvent.click(within(card).getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'replacement-key' } });
    expect(screen.getByText(/may bill/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));

    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, {
        api_key: 'replacement-key',
      }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent(/Not saved/);
    expect(screen.getByLabelText('API key')).toHaveValue('replacement-key');
    expect(screen.getByRole('list', { name: 'Models to save' })).toHaveTextContent(
      'Not usable: The provider refused the API key (401/403).',
    );
    // The saved connection is untouched until a save succeeds.
    expect(within(card).getAllByText(`Works with ${AGENT_NAMES}`)).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByLabelText('API key')).not.toBeInTheDocument();
    expect(screen.getByRole('article', { name: connection.name })).toBeVisible();
  });

  it('saves a changed Base URL only with a key, which it sends with the new address', async () => {
    const moved = 'https://elsewhere.example/v1';
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      base_url: moved,
      updated_at: 'later',
    });
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    const key = screen.getByLabelText('API key');
    expect(key).toHaveAttribute('placeholder', 'Leave blank to keep the saved key');

    // The saved key is only ever used at the URL it was saved with.
    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: moved } });
    expect(key).toBeRequired();
    expect(key).toHaveAttribute('placeholder', 'Enter the API key for the changed Base URL');
    const save = screen.getByRole('button', { name: 'Verify and save' });
    expect(save).toBeDisabled();
    fireEvent.submit(save.closest('form')!);
    expect(key).toHaveAttribute('aria-invalid', 'true');
    expect(api.updateModelConnection).not.toHaveBeenCalled();

    // Back at the saved address, a blank key keeps the saved one again.
    fireEvent.change(screen.getByLabelText('Base URL'), {
      target: { value: `${connection.base_url}/` },
    });
    expect(key).not.toBeRequired();
    expect(key).toHaveAttribute('placeholder', 'Leave blank to keep the saved key');

    fireEvent.change(screen.getByLabelText('Base URL'), { target: { value: moved } });
    fireEvent.change(key, { target: { value: 'key-for-elsewhere' } });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, {
        base_url: moved,
        api_key: 'key-for-elsewhere',
      }),
    );
    expect(await screen.findByText(moved, { exact: true })).toBeVisible();
  });
});

describe('a saved connection', () => {
  it('shows each model and its agents, with no protocols, diagnostics or tools', async () => {
    renderSettings();
    const card = await screen.findByRole('article', { name: connection.name });
    expect(within(card).getAllByText(`Works with ${AGENT_NAMES}`)).toHaveLength(2);
    expect(within(card).queryByRole('button', { name: /^Verify/ })).not.toBeInTheDocument();
    expect(within(card).queryByText('Technical details')).not.toBeInTheDocument();
    expect(card.querySelector('details, summary')).toBeNull();
    expect(card).not.toHaveTextContent(/Chat Completions|Responses|Anthropic Messages|translated/);
    // Listing model IDs lives in the add and edit forms, not on the card.
    expect(
      within(card).queryByRole('button', { name: /models from provider|Discover/ }),
    ).toBeNull();
    expect(api.discoverModels).not.toHaveBeenCalled();
  });

  it('requires confirmation for disable and delete and does not claim provider revocation', async () => {
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      enabled: false,
      updated_at: 'later',
    });
    vi.mocked(api.deleteModelConnection).mockResolvedValue(undefined);
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Disable' }));
    expect(api.updateModelConnection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, { enabled: false }),
    );
    await screen.findByRole('button', { name: 'Enable' });
    chooseDelete();
    expect(screen.getByText(/does not revoke the key at your provider/)).toBeVisible();
    expect(api.deleteModelConnection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(api.deleteModelConnection).toHaveBeenCalledWith(connection.id));
    expect(await screen.findByText('No personal connections yet.')).toBeVisible();
  });

  it('sets Delete apart in the More menu in the error colour, and only its confirmation is destructive', async () => {
    renderSettings();
    const card = await screen.findByRole('article', { name: connection.name });
    // Edit and Disable stay on the card; Delete is behind More, and
    // Refresh reasoning levels behind Details.
    const more = within(card).getByRole('button', { name: `More actions for ${connection.name}` });
    const others = ['Edit', 'Disable'].map((name) => within(card).getByRole('button', { name }));
    expect(more).toHaveAttribute('aria-haspopup', 'menu');
    expect(more.parentElement).toBe(others[0].parentElement);
    expect(within(card).queryByRole('button', { name: 'Delete' })).toBeNull();
    expect(within(card).queryByRole('button', { name: 'Refresh reasoning levels' })).toBeNull();
    fireEvent.click(more);
    const remove = within(card).getByRole('menuitem', { name: 'Delete' });
    expect(remove).toHaveClass('text-status-error');
    for (const other of others) expect(other).not.toHaveClass('text-status-error');
    fireEvent.keyDown(remove, { key: 'Escape' });
    expect(within(card).queryByRole('menuitem')).toBeNull();

    fireEvent.click(within(card).getByRole('button', { name: 'Disable' }));
    expect(within(card).getByRole('button', { name: 'Confirm' })).not.toHaveClass(
      'ui-button-danger',
    );
    fireEvent.click(within(card).getByRole('button', { name: 'Cancel' }));
    chooseDelete(card);
    expect(within(card).getByRole('group', { name: 'Confirm' })).toHaveClass(
      'border-status-error/40',
    );
    expect(within(card).getByRole('button', { name: 'Confirm' })).toHaveClass('ui-button-danger');
    expect(api.deleteModelConnection).not.toHaveBeenCalled();
  });

  it('adds a suggested ID through a verified save and reports a refused one', async () => {
    vi.mocked(api.discoverModels).mockResolvedValue(['shared-model', 'third-model']);
    vi.mocked(api.updateModelConnection).mockRejectedValue(
      refusal(refused('third-model', 'The provider has no such model.', 'endpoint_missing')),
    );
    renderSettings();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Load models from provider' }));
    // The saved key, at the Base URL it was saved with: the form holds no key.
    expect(api.discoverModels).toHaveBeenCalledWith(
      { base_url: connection.base_url, connection_id: connection.id },
      expect.any(AbortSignal),
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Add third-model' }));
    expect(screen.queryByRole('button', { name: 'Add shared-model' })).not.toBeInTheDocument();
    expect(api.updateModelConnection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
    await waitFor(() =>
      expect(api.updateModelConnection).toHaveBeenCalledWith(connection.id, {
        models: [...connection.models, 'third-model'],
      }),
    );
    expect(
      await screen.findByText(
        'Not usable: The provider has no such endpoint or model (404). Check the Base URL and model ID.',
      ),
    ).toBeVisible();
    // Nothing was saved, and the form still holds the picked ID to fix or remove.
    const card = screen.getByRole('article', { name: connection.name });
    expect(within(card).queryByText('third-model')).not.toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Models to save' })).toHaveTextContent('third-model');
  });

  it('allows cleanup while the deployment gate is off but prevents new use', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, enabled: false }], { enabled: false }),
    );
    renderSettings();
    expect(await screen.findByText(/not available on this deployment/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Add connection' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Enable' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /^More actions for / }));
    expect(screen.getByRole('menuitem', { name: 'Delete' })).toBeEnabled();
  });
});

it('reports malformed URL and model IDs beside the fields without calling the provider', async () => {
  renderSettings();
  fireEvent.click(await screen.findByRole('button', { name: 'Add connection' }));
  fillNew(['model with spaces']);
  fireEvent.change(screen.getByLabelText('Base URL'), {
    target: { value: 'http://provider.example/v1' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));
  expect(screen.getByLabelText('Base URL')).toHaveAttribute('aria-invalid', 'true');
  expect(screen.getByLabelText('Model IDs')).toHaveAttribute('aria-invalid', 'true');
  expect(screen.getByText(/Enter an HTTPS Base URL/)).toBeVisible();
  expect(screen.getByText(/Use the exact model ID/)).toBeVisible();
  expect(api.createModelConnection).not.toHaveBeenCalled();
  expect(screen.getByLabelText('API key')).toHaveValue('private-provider-key');
});

it('reads in Chinese with no API names, and gives a Chinese reason after a mixed verification refusal', async () => {
  vi.mocked(api.createModelConnection).mockRejectedValue(
    refusal(ready('good-model'), refused('bad-model')),
  );
  renderSettings('zh-CN');
  fireEvent.click(await screen.findByRole('button', { name: '添加连接' }));
  const input = screen.getByLabelText('模型 ID');
  expect(input).toBeVisible();
  expect(screen.getByRole('button', { name: '验证并保存' })).toBeVisible();
  expect(screen.getByText(/服务商可能对此计费/)).toBeVisible();
  const form = region().querySelector('form')!;
  expect(form).not.toHaveTextContent(/Chat Completions|Responses|Anthropic Messages/);
  const card = screen.getByRole('article', { name: connection.name });
  expect(within(card).getAllByText(`可用于 ${AGENT_NAMES}`)).toHaveLength(2);

  fireEvent.change(screen.getByLabelText('连接名称'), { target: { value: '我的服务' } });
  fireEvent.change(screen.getByLabelText('Base URL'), {
    target: { value: 'https://provider.example/v1' },
  });
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'fixture-key' } });
  fireEvent.change(input, { target: { value: 'good-model' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  fireEvent.change(input, { target: { value: 'bad-model' } });
  fireEvent.click(screen.getByRole('button', { name: '验证并保存' }));
  expect(await screen.findByText('无法使用：模型未按要求调用工具。')).toBeVisible();
  expect(screen.getByRole('list', { name: '要保存的模型' })).toHaveTextContent(
    'Claude Code, Codex, Kilo Code, OpenCode, pi',
  );
  expect(screen.queryByText('The model did not call the tool.')).not.toBeInTheDocument();
});

describe('reasoning levels', () => {
  const declared: api.ModelStatus = {
    ...ready('shared-model'),
    efforts: {
      chat_completions: { status: 'supported', levels: ['high', 'max'] },
      responses: { status: 'supported', levels: ['high', 'max'] },
      anthropic_messages: { status: 'unknown', levels: [], reason: 'listing_unavailable' },
    },
    agent_efforts: offered(EVERY, ['high', 'max']),
  };
  // The server stamps every refresh it commits, so its answer is a newer
  // version of the connection and the page draws that card anew.
  const refreshedAt = '2026-11-30T00:00:00Z';

  it('refreshes a saved connection and shows the answer', async () => {
    vi.mocked(api.refreshModelConnectionEfforts).mockResolvedValue({
      ...connection,
      model_status: [declared, ready('another-model')],
      updated_at: refreshedAt,
    });
    renderSettings();
    fireEvent.click(await refreshButton());
    expect(await within(region()).findByText('Reasoning levels: Auto, High, Max')).toBeVisible();
    expect(within(region()).getByRole('status')).toHaveTextContent(
      'Reasoning levels updated from the provider.',
    );
    expect(api.refreshModelConnectionEfforts).toHaveBeenCalledWith(connection.id);
    expect(api.updateModelConnection).not.toHaveBeenCalled();
  });

  it('shows each agent the levels its composer offers, not every level any API declares', async () => {
    // Chat Completions declares none, low and high; Messages, which Claude
    // Code speaks, high and max. No agent is offered both none and max.
    const mixed: api.ModelStatus = {
      ...ready('shared-model'),
      efforts: {
        chat_completions: { status: 'supported', levels: ['none', 'low', 'high'] },
        responses: { status: 'supported', levels: ['none', 'low', 'high'] },
        anthropic_messages: { status: 'supported', levels: ['high', 'max'] },
      },
      agent_efforts: {
        ...offered(['codex', 'kilo', 'opencode'], ['none', 'low', 'high']),
        ...offered(['claude-code'], ['high', 'max']),
        ...offered(['pi'], ['low', 'high']),
      },
    };
    const declaresNone: api.ModelStatus = {
      ...ready('another-model'),
      agent_efforts: Object.fromEntries(
        EVERY.map((runtime) => [runtime, { status: 'unsupported' as const, levels: [] }]),
      ),
    };
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [mixed, declaresNone] }]),
    );
    renderSettings();
    const card = await screen.findByRole('article', { name: connection.name });
    // The card lists each model and its agents; the levels are under Details.
    expect([...card.querySelectorAll('li p')].map((line) => line.textContent)).toEqual([
      'shared-model',
      `Works with ${AGENT_NAMES}`,
      'another-model',
      `Works with ${AGENT_NAMES}`,
    ]);
    const lines = [...(await details()).querySelectorAll('li p')].map((line) => line.textContent);
    expect(lines).toEqual([
      'shared-model',
      'Reasoning levels with Claude Code: Auto, High, Max',
      'Reasoning levels with Codex, Kilo Code, OpenCode: Auto, None, Low, High',
      'Reasoning levels with pi: Auto, Low, High',
      'another-model',
      'The provider declares no reasoning levels; tasks run at Auto.',
    ]);
  });

  it('names on one line every agent offered Auto alone, whatever the reason', async () => {
    const declaresNone = { status: 'unsupported' as const, levels: [], reason: 'not_declared' };
    const cannotSend = {
      status: 'unsupported' as const,
      levels: [],
      reason: 'agent_cannot_express',
    };
    const notRead = { status: 'unknown' as const, levels: [], reason: 'not_read' };
    const someLevels: api.ModelStatus = {
      ...ready('shared-model'),
      agent_efforts: {
        ...offered(['claude-code'], ['high', 'max']),
        codex: declaresNone,
        kilo: cannotSend,
        opencode: notRead,
        pi: cannotSend,
      },
    };
    const noLevels: api.ModelStatus = {
      ...ready('another-model'),
      agent_efforts: { ...someLevels.agent_efforts, 'claude-code': declaresNone },
    };
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [someLevels, noLevels] }]),
    );
    renderSettings();
    const lines = [...(await details()).querySelectorAll('li p')].map((line) => line.textContent);
    expect(lines).toEqual([
      'shared-model',
      'Reasoning levels with Claude Code: Auto, High, Max',
      'Reasoning levels with Codex, Kilo Code, OpenCode, pi: Auto only',
      'another-model',
      'Reasoning levels: Auto only',
    ]);
  });

  it('names the levels in Chinese', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [declared] }]),
    );
    renderSettings('zh-CN');
    await details();
    expect(await screen.findByText('推理强度：自动, 高, 最高')).toBeVisible();
  });

  it('says while it refreshes, and when the provider declares the same levels', async () => {
    let answer!: (value: api.ModelConnection) => void;
    vi.mocked(api.refreshModelConnectionEfforts).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    renderSettings();
    fireEvent.click(await refreshButton());
    // Waiting, not disabled: a disabled button would lose focus. A second press reads nothing.
    const refreshing = within(region()).getByRole('button', { name: 'Refreshing…' });
    expect(refreshing).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(refreshing);
    expect(api.refreshModelConnectionEfforts).toHaveBeenCalledTimes(1);
    // Only when the levels were read differs: nothing on the card changes.
    await act(async () =>
      answer({
        ...connection,
        model_status: connection.model_status.map((status) => ({
          ...status,
          efforts_checked_at: refreshedAt,
        })),
        updated_at: refreshedAt,
      }),
    );
    expect(within(region()).getByRole('status')).toHaveTextContent(
      'Checked again: the provider declares the same reasoning levels.',
    );
    expect(
      within(region()).getByRole('button', { name: 'Refresh reasoning levels' }),
    ).toBeEnabled();
  });

  it('keeps the line only while the card shows the answer it describes', async () => {
    vi.mocked(api.refreshModelConnectionEfforts)
      .mockResolvedValueOnce({ ...connection, updated_at: refreshedAt })
      .mockRejectedValueOnce(new Error('limit'))
      .mockResolvedValueOnce({ ...connection, updated_at: 'refreshed again' });
    vi.mocked(api.updateModelConnection).mockResolvedValue({
      ...connection,
      name: 'Renamed',
      updated_at: 'renamed',
    });
    renderSettings();
    const refresh = async () => fireEvent.click(await refreshButton());
    const same = 'Checked again: the provider declares the same reasoning levels.';

    await refresh();
    expect(await within(region()).findByRole('status')).toHaveTextContent(same);
    // The next action starts afresh: a failed refresh says only that it failed.
    await refresh();
    expect(await within(region()).findByRole('alert')).toHaveTextContent(
      'Could not refresh the reasoning levels. Nothing was changed; try again later.',
    );
    expect(within(region()).queryByRole('status')).not.toBeInTheDocument();

    await refresh();
    expect(await within(region()).findByRole('status')).toHaveTextContent(same);
    // An edit is a newer version still, which the line does not describe.
    fireEvent.click(within(region()).getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Connection name'), { target: { value: 'Renamed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('article', { name: 'Renamed' })).toBeVisible();
    expect(within(region()).queryByRole('status')).not.toBeInTheDocument();
  });

  // Every API declared `high, max` at the save. A refresh then read only the
  // OpenAI-style list, which now declares `high`, and kept what the Anthropic
  // one declared: Claude Code, which speaks Messages, keeps max; the others
  // lose it.
  const everyApi = (levels: string[]): api.ModelStatus['efforts'] => ({
    chat_completions: { status: 'supported', levels },
    responses: { status: 'supported', levels },
    anthropic_messages: { status: 'supported', levels },
  });
  const savedHighMax: api.ModelStatus = {
    ...ready('shared-model'),
    efforts: everyApi(['high', 'max']),
    agent_efforts: offered(EVERY, ['high', 'max']),
  };
  const narrowedKept: api.ModelStatus = {
    ...savedHighMax,
    efforts: {
      ...everyApi(['high']),
      anthropic_messages: { status: 'supported', levels: ['high', 'max'] },
    },
    agent_efforts: {
      ...offered(EVERY, ['high']),
      ...offered(['claude-code'], ['high', 'max']),
    },
  };
  const refreshNarrowedKept = () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [savedHighMax] }]),
    );
    vi.mocked(api.refreshModelConnectionEfforts).mockResolvedValue({
      ...connection,
      model_status: [narrowedKept],
      updated_at: refreshedAt,
      kept_previous_efforts: true,
    });
  };

  it('says the levels were updated when a refresh also kept a list it could not read', async () => {
    refreshNarrowedKept();
    renderSettings();
    fireEvent.click(await refreshButton());
    const status = await within(region()).findByRole('status');
    expect(status).toHaveTextContent(
      'Reasoning levels updated from the provider. One of its model lists could not be read; what was last read from it was kept.',
    );
    expect(
      within(region()).getByText('Reasoning levels with Claude Code: Auto, High, Max'),
    ).toBeVisible();
    expect(
      within(region()).getByText(
        'Reasoning levels with Codex, Kilo Code, OpenCode, pi: Auto, High',
      ),
    ).toBeVisible();
  });

  it('says what was kept without claiming levels a list never declared', async () => {
    // At the save, the Anthropic list did not list the model and the
    // OpenAI-style one declared nothing for it: no level was declared.
    const silent: api.ModelStatus = {
      ...ready('shared-model'),
      efforts: {
        chat_completions: { status: 'unknown', levels: [], reason: 'not_declared' },
        responses: { status: 'unknown', levels: [], reason: 'not_declared' },
        anthropic_messages: { status: 'unknown', levels: [], reason: 'not_listed' },
      },
      agent_efforts: Object.fromEntries(
        EVERY.map((runtime) => [
          runtime,
          { status: 'unknown' as const, levels: [], reason: 'not_declared' },
        ]),
      ),
    };
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [silent] }]),
    );
    vi.mocked(api.refreshModelConnectionEfforts).mockResolvedValue({
      ...connection,
      model_status: [silent],
      updated_at: refreshedAt,
      kept_previous_efforts: true,
    });
    renderSettings();
    fireEvent.click(await refreshButton());
    const status = await within(region()).findByRole('status');
    expect(status).toHaveTextContent(
      "One of the provider's model lists could not be read; what was last read from it was kept.",
    );
    expect(status).not.toHaveTextContent('reasoning levels');
    expect(
      within(region()).getByText(
        'The provider does not say which reasoning levels it accepts; tasks run at Auto.',
      ),
    ).toBeVisible();
  });

  // The server refuses a refresh that could read neither listing (a 503, a
  // timeout), and keeps the levels it had; when the provider refused the key,
  // or neither list can be read at this Base URL at all, it says so instead,
  // since trying again later cannot help.
  const unreadable = () =>
    new APIError('model_connection_listing_unavailable', 'Nothing was changed.', 422);
  const keyRefused = () =>
    new APIError('model_connection_key_refused', 'Nothing was changed.', 422);
  const unusable = () =>
    new APIError('model_connection_listing_unusable', 'Nothing was changed.', 422);

  it("says plainly when the provider's model list could not be read", async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([{ ...connection, model_status: [declared, ready('another-model')] }]),
    );
    vi.mocked(api.refreshModelConnectionEfforts).mockRejectedValue(unreadable());
    renderSettings();
    fireEvent.click(await refreshButton());
    expect(await within(region()).findByRole('alert')).toHaveTextContent(
      "Could not read the provider's model list. Nothing was changed; try again later.",
    );
    // Neither "updated" nor "the same": the provider said nothing.
    expect(within(region()).queryByRole('status')).not.toBeInTheDocument();
    expect(within(region()).getByText('Reasoning levels: Auto, High, Max')).toBeVisible();
    // A model verified earlier was never read: unknown, which is not the same as "none".
    expect(
      within(region()).getByText(
        'The provider does not say which reasoning levels it accepts; tasks run at Auto.',
      ),
    ).toBeVisible();
  });

  it('says to update the key when the provider refused it, not to try again later', async () => {
    vi.mocked(api.refreshModelConnectionEfforts).mockRejectedValue(keyRefused());
    renderSettings();
    fireEvent.click(await refreshButton());
    const alert = await within(region()).findByRole('alert');
    expect(alert).toHaveTextContent(
      "The provider refused this connection's key. Nothing was changed; update the key to read the reasoning levels again.",
    );
    expect(alert).not.toHaveTextContent('try again later');
  });

  it('says when trying again cannot help, not to try again later', async () => {
    vi.mocked(api.refreshModelConnectionEfforts).mockRejectedValue(unusable());
    renderSettings();
    fireEvent.click(await refreshButton());
    const alert = await within(region()).findByRole('alert');
    expect(alert).toHaveTextContent(
      "The provider's model list cannot be read at this Base URL. Nothing was changed; trying again will not help.",
    );
    expect(alert).not.toHaveTextContent('try again later');
  });

  describe('in Chinese', () => {
    beforeAll(async () => {
      await loadDictionary('zh-CN');
    });

    it('says the levels were updated and a list it could not read was kept', async () => {
      refreshNarrowedKept();
      renderSettings('zh-CN');
      fireEvent.click(await refreshButton('刷新推理强度'));
      expect(await within(region()).findByRole('status')).toHaveTextContent(
        '已根据服务商更新推理强度。其中一份模型列表无法读取，已保留上次从它读取的结果。',
      );
    });
  });
});

describe('signing in at the deployment provider', () => {
  const offer = { name: 'Example Inference', base_url: 'https://api.provider.example/v1' };

  it('offers it above adding a connection by hand, and steps aside while a form is open', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([], { sign_in: offer }));
    renderSettings();
    const button = await screen.findByRole('button', {
      name: 'Create or link a Example Inference account',
    });
    expect(region()).toHaveTextContent(
      'Sign up at Example Inference, or sign in to the account you have there',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add connection' }));
    expect(button).not.toBeInTheDocument();
  });

  it('offers nothing while connections are switched off', async () => {
    vi.mocked(api.listModelConnections).mockResolvedValue(
      connectionList([connection], { enabled: false, sign_in: offer }),
    );
    renderSettings();
    await screen.findByRole('article', { name: connection.name });
    expect(screen.queryByRole('button', { name: /Create or link/ })).not.toBeInTheDocument();
  });
});
