// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as api from '@/lib/api/modelConnections';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// A connection card shows Edit and Disable; Delete is in its More menu, and
// its reasoning levels and their refresh are behind Details, closed until
// opened. The calls are mocked; the rest is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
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
    agent_efforts: { codex: { status: 'supported', levels: ['low', 'high'], reason: '' } },
  };
}

function connection(key: string, name: string): api.ModelConnection {
  return {
    id: `mconn_${key.repeat(32)}`,
    name,
    base_url: 'https://provider.example/v1',
    models: [`${key}-model`],
    enabled: true,
    has_api_key: true,
    runtimes: ['codex'],
    model_status: [ready(`${key}-model`)],
    created_at: '2026-10-28T00:00:00Z',
    updated_at: '2026-10-28T00:00:00Z',
  };
}

const first = connection('a', 'First provider');
const second = connection('b', 'Second provider');

function show(...connections: api.ModelConnection[]) {
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList(connections));
  render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

const card = (name: string) => screen.getByRole('article', { name });
const more = (name: string) =>
  within(card(name)).getByRole('button', { name: `More actions for ${name}` });
/** The disclosure of a model's row, which opens what each agent found and its levels. */
const details = (name: string, model: string) =>
  within(card(name)).getByRole('button', { name: `Details for ${model}` });
/** Open a connection's More menu and choose one of its actions. */
function choose(name: string, item: string) {
  fireEvent.click(more(name));
  fireEvent.click(within(card(name)).getByRole('menuitem', { name: item }));
}
const LEVELS = 'Reasoning levels: Auto, Low, High';

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

describe('the More menu', () => {
  it('opens from the keyboard with Delete last, and Escape closes it with focus back on More', async () => {
    show(first);
    await screen.findByRole('article', { name: first.name });
    const button = more(first.name);
    expect(button).toHaveAttribute('aria-haspopup', 'menu');
    expect(button).toHaveAttribute('aria-expanded', 'false');

    act(() => button.focus());
    fireEvent.keyDown(button, { key: 'ArrowDown' });
    const menu = within(card(first.name)).getByRole('menu', {
      name: `More actions for ${first.name}`,
    });
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(button).toHaveAttribute('aria-controls', menu.id);
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual(['Refresh reasoning levels', 'Disable', 'Delete']);
    const refresh = within(menu).getByRole('menuitem', { name: 'Refresh reasoning levels' });
    expect(refresh).toHaveFocus();

    fireEvent.keyDown(refresh, { key: 'Escape' });
    expect(within(card(first.name)).queryByRole('menu')).toBeNull();
    expect(button).toHaveFocus();
    expect(within(card(first.name)).queryByRole('group', { name: 'Confirm' })).toBeNull();
  });

  it('keeps Delete’s confirmation: choosing it sends nothing until Confirm', async () => {
    vi.mocked(api.deleteModelConnection).mockResolvedValue();
    show(first, second);
    await screen.findByRole('article', { name: second.name });

    fireEvent.click(more(first.name));
    fireEvent.click(within(card(first.name)).getByRole('menuitem', { name: 'Delete' }));

    const confirm = within(card(first.name)).getByRole('group', { name: 'Confirm' });
    expect(confirm).toHaveTextContent(/does not revoke the key at your provider/);
    expect(api.deleteModelConnection).not.toHaveBeenCalled();
    // The other card's menu is its own.
    expect(within(card(second.name)).queryByRole('group', { name: 'Confirm' })).toBeNull();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(api.deleteModelConnection).toHaveBeenCalledWith(first.id));
    await waitFor(() => expect(screen.queryByRole('article', { name: first.name })).toBeNull());
  });

  it('waits while another action on the card runs', async () => {
    let answer!: (value: api.ModelConnection) => void;
    vi.mocked(api.updateModelConnection).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    show(first);
    await screen.findByRole('article', { name: first.name });
    choose(first.name, 'Disable');
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(more(first.name)).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(more(first.name));
    expect(within(card(first.name)).queryByRole('menu')).toBeNull();

    await act(async () => answer({ ...first, enabled: false, updated_at: 'disabled' }));
    expect(more(first.name)).toHaveAttribute('aria-disabled', 'false');
  });
});

describe('a model’s row', () => {
  it('is closed at first: it names the model and its agents in a few words, not their levels', async () => {
    show(first);
    await screen.findByRole('article', { name: first.name });

    const toggle = details(first.name, 'a-model');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).not.toHaveAttribute('aria-controls');
    const row = within(card(first.name)).getByText('a-model').closest('li')!;
    // No verification named the agents left out: the row names the ones it knows.
    expect(row).toHaveTextContent('a-modelCodex');
    expect(card(first.name)).not.toHaveTextContent('Reasoning levels');
    expect(card(first.name)).not.toHaveTextContent('Works');

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const region = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    expect(region).toBeVisible();
    expect(within(region).getByText(LEVELS)).toBeVisible();
    // One line for each agent.
    expect(within(region).getByText('Codex')).toBeVisible();
    expect(within(region).getByText('Works')).toBeVisible();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(card(first.name)).not.toHaveTextContent('Reasoning levels');
  });

  it('starts open where some agent cannot use the model, and says why in that agent’s line', async () => {
    const limited: api.ModelStatus = {
      ...ready('a-model'),
      protocols: {
        responses: { status: 'failed', category: 'rate_limited', message: '', http_status: 429 },
      },
      unavailable: { 'claude-code': ['responses'] },
    };
    show({ ...first, model_status: [limited, { ...ready('b-model'), unavailable: {} }] });
    await screen.findByRole('article', { name: first.name });

    const row = within(card(first.name)).getByText('a-model').closest('li')!;
    expect(details(first.name, 'a-model')).toHaveAttribute('aria-expanded', 'true');
    expect(row).toHaveTextContent('Codex only');
    expect(within(row).getByText('Claude Code')).toBeVisible();
    expect(within(row).getByText(/^Responses check: /)).toHaveClass('text-status-warning');
    expect(within(row).getByRole('button', { name: 'Re-check a-model' })).toBeEnabled();
    // The model every agent can use stays closed, and says so.
    expect(within(card(first.name)).getByText('b-model').closest('li')).toHaveTextContent(
      'All agents',
    );
    expect(details(first.name, 'b-model')).toHaveAttribute('aria-expanded', 'false');
  });

  it('stays open on the card drawn for a refresh’s answer, and each card’s is its own', async () => {
    vi.mocked(api.refreshModelConnectionEfforts).mockResolvedValue({
      ...first,
      updated_at: 'refreshed',
    });
    show(first, second);
    await screen.findByRole('article', { name: second.name });

    fireEvent.click(details(first.name, 'a-model'));
    choose(first.name, 'Refresh reasoning levels');

    // The answer draws the card anew.
    await waitFor(() =>
      expect(within(card(first.name)).getByRole('status')).toHaveTextContent(
        'Checked again: the provider declares the same reasoning levels.',
      ),
    );
    expect(details(first.name, 'a-model')).toHaveAttribute('aria-expanded', 'true');
    expect(within(card(first.name)).getByText(LEVELS)).toBeVisible();
    expect(details(second.name, 'b-model')).toHaveAttribute('aria-expanded', 'false');
  });
});
